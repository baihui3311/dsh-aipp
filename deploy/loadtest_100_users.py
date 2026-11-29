"""M10Agent 100 并发压测（2.1.62 全功能面）。

阶段：登录风暴 → 读路径混合 → 聊天 SSE（限流并发）→ 会话软删清理。
用法：python loadtest_100_users.py --vus 100 --rounds 3 --chat-cap 6
"""

import argparse
import asyncio
import json
import os
import random
import statistics
import sys
import time
from dataclasses import dataclass, field

import httpx

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

BASE = "https://localhost"
V1 = BASE + "/api/v1"
AGENT_CODE = "general-agent"
TITLE_PREFIX = "压测探针"
LT_PWD = "Lt@12345678"
LT_USER_FILE = "loadtest_users.json"
PACE = 0.62  # admin 侧写操作的限速（rl:api 120 次/分/用户 ⇒ 约 97 次/分安全位）


def lt_name(i: int) -> str:
    return f"lt-u{i:03d}"


def set_base(base: str) -> None:
    """切换压测目标：经 IIS（https://localhost）或直连 uvicorn（http://127.0.0.1:8100）。

    2.1.63 后登录限流按「归一化 IP」分桶才真正生效：ARR 会把 X-Forwarded-For 改写成
    它自己的对端（[::1]:临时端口 ⇒ ::1），同机发起的 100 个 VU 会全落进同一个
    rl:login:::1 桶（5 次/分）——那是同机测试假象，不是生产问题（生产每个客户端 IP 各异）。
    直连 8100 时 uvicorn 认合成 XFF（对端在 forwarded_allow_ips 内），才是真实的
    100 独立来源口径。
    """
    global BASE, V1
    BASE = base.rstrip("/")
    V1 = BASE + "/api/v1"


def xff(i: int) -> str:
    """每个虚拟用户一个独立来源 IP（真实 100 用户不会共用一个 IP）。"""
    return f"10.77.{i // 256}.{i % 256}"

# (方法, 路径, 标签,  persona)  persona: user / admin / any
READ_MIX = [
    ("GET", "/chat/sessions?page=1&size=20", "会话列表", "user"),
    ("GET", "/experts/options", "专家选项", "user"),
    ("GET", "/model-channels/options", "通道选项", "user"),
    ("GET", "/memory?page=1&size=20", "我的记忆", "user"),
    ("GET", "/chat/local-bridge/status", "桥接状态", "user"),
    ("GET", "/chat/artifacts?page=1&size=20", "工件清单", "user"),
    ("GET", "/i18n/bundle?ns=common", "翻译包(免鉴权)", "any"),
    ("GET", "/kb/bases?page=1&size=20", "知识库列表", "admin"),
    ("GET", "/skills?page=1&size=20", "技能列表", "admin"),
    ("GET", "/agents?page=1&size=20", "智能体列表", "admin"),
    ("GET", "/bizalerts?page=1&size=20", "业务预警列表", "admin"),
    ("GET", "/tasks?page=1&size=20", "定时任务列表", "admin"),
    ("GET", "/audit/logs?page=1&size=20", "审计日志", "admin"),
]


@dataclass
class Stats:
    lat: list = field(default_factory=list)
    ok: int = 0
    http_err: int = 0
    net_err: int = 0
    codes: dict = field(default_factory=dict)

    def add(self, ms, code, good):
        self.lat.append(ms)
        self.codes[code] = self.codes.get(code, 0) + 1
        if good:
            self.ok += 1
        elif code:
            self.http_err += 1
        else:
            self.net_err += 1

    def row(self):
        if not self.lat:
            return dict(n=0)
        s = sorted(self.lat)
        q = lambda p: s[min(len(s) - 1, int(len(s) * p))]
        return dict(
            n=len(s),
            ok=self.ok,
            http_err=self.http_err,
            net_err=self.net_err,
            p50=round(q(0.50), 1),
            p95=round(q(0.95), 1),
            p99=round(q(0.99), 1),
            max=round(s[-1], 1),
        )


class Runner:
    def __init__(self, vus, rounds, chat_cap, chat_only=False, accounts=None):
        self.vus = vus
        self.rounds = rounds
        self.accounts = accounts
        self.chat_sem = asyncio.Semaphore(chat_cap)
        self.chat_only = chat_only
        self.stats = {}
        self.chat = Stats()
        self.chat_ttft = []
        self.chunks = []
        self.chat_errs = []
        self.uploads = []
        self.lock = asyncio.Lock()
        limits = httpx.Limits(max_connections=vus + 40, max_keepalive_connections=vus + 40)
        self.client = httpx.AsyncClient(
            verify=False, timeout=httpx.Timeout(60.0, connect=10.0), limits=limits
        )

    async def stat(self, label, method, path, headers=None, expect=(200,)):
        h = headers or {}
        t0 = time.perf_counter()
        code = 0
        try:
            r = await self.client.request(method, V1 + path, headers=h)
            code = r.status_code
            good = code in expect
        except Exception:
            good = False
        ms = (time.perf_counter() - t0) * 1000
        async with self.lock:
            self.stats.setdefault(label, Stats()).add(ms, code, good)
        return code

    async def login(self, user, pwd, xforwarded=None):
        t0 = time.perf_counter()
        try:
            r = await self.client.post(
                V1 + "/auth/login",
                json={"username": user, "password": pwd},
                headers={"X-Forwarded-For": xforwarded} if xforwarded else None,
            )
            code = r.status_code
            tok = r.json()["data"]["access_token"] if code == 200 else None
        except Exception:
            code, tok = 0, None
        ms = (time.perf_counter() - t0) * 1000
        async with self.lock:
            self.stats.setdefault("登录", Stats()).add(ms, code, tok is not None)
        return tok

    async def send_chat(self, headers, vu_id, session_id=None):
        body = {
            "agent_code": AGENT_CODE,
            "input": f"{TITLE_PREFIX}#{vu_id} 请用一句话回答：1+1 等于几？",
        }
        if session_id:
            body = {"agent_code": AGENT_CODE, "input": f"{TITLE_PREFIX}#{vu_id} 续聊：再答一次 2+2"}
            body["session_id"] = session_id
        t0 = time.perf_counter()
        first = None
        n = 0
        done = False
        sid = None
        code = 0
        event = ""
        try:
            async with self.client.stream(
                "POST", V1 + "/chat/completions", headers=headers, json=body, timeout=180.0
            ) as r:
                code = r.status_code
                if code != 200:
                    await r.aread()
                    raise RuntimeError(f"http {code}")
                async for line in r.aiter_lines():
                    if line.startswith("event:"):
                        event = line[6:].strip()
                        continue
                    if not line.startswith("data:"):
                        continue
                    n += 1
                    if first is None:
                        first = (time.perf_counter() - t0) * 1000
                    if event == "done":
                        done = True
                        try:
                            sid = (json.loads(line[5:].strip()) or {}).get("session_id") or sid
                        except Exception:
                            pass
                    elif event == "error":
                        raise RuntimeError(f"stream error: {line[5:].strip()[:120]}")
        except Exception as exc:
            async with self.lock:
                self.chat_errs.append(f"vu{vu_id}: {type(exc).__name__}: {exc}")
                self.chat.add((time.perf_counter() - t0) * 1000, code, False)
            return None
        ms = (time.perf_counter() - t0) * 1000
        async with self.lock:
            self.chat.add(ms, code if done else 0, done)
            if first is not None:
                self.chat_ttft.append(first)
            self.chunks.append(n)
        return sid

    async def upload(self, headers, vu_id):
        from urllib.parse import quote

        t0 = time.perf_counter()
        code = 0
        try:
            r = await self.client.post(
                V1 + f"/chat/attachments/upload?filename={quote(f'{TITLE_PREFIX}_{vu_id}.txt')}",
                headers=headers,
                content=(f"{TITLE_PREFIX} 并发验证附件内容。\n" * 40).encode(),
            )
            code = r.status_code
            if code == 200:
                p = (r.json().get("data") or {}).get("path")
                if p:
                    async with self.lock:
                        self.uploads.append(p)
                good = bool(p)
            else:
                good = False
        except Exception:
            good = False
        ms = (time.perf_counter() - t0) * 1000
        async with self.lock:
            self.stats.setdefault("附件实体上传", Stats()).add(ms, code, good)

    async def vu(self, vu_id, user, pwd, is_admin, xforwarded=None):
        tok = await self.login(user, pwd, xforwarded)
        if not tok:
            return
        h = {"Authorization": f"Bearer {tok}"}
        if xforwarded:
            h["X-Forwarded-For"] = xforwarded
        mix = [(m, p, lb) for m, p, lb, who in READ_MIX if who == "any" or (who == "admin") == is_admin]
        if not self.chat_only:
            for rnd in range(self.rounds):
                picked = random.sample(mix, k=min(len(mix), 5))
                for m, p, lb in picked:
                    await self.stat(lb, m, p, h if lb != "翻译包(免鉴权)" else None)
                await asyncio.sleep(random.uniform(0.2, 0.8))
        if vu_id % 20 == 0:
            await self.upload(h, vu_id)
        async with self.chat_sem:
            sid = await self.send_chat(h, vu_id)
        if sid and vu_id % 10 == 0:
            async with self.chat_sem:
                await self.send_chat(h, vu_id, session_id=sid)
        if sid and not self.chat_only:
            await self.stat("会话软删清理", "DELETE", f"/chat/sessions/{sid}", h)

    async def run(self):
        t0 = time.perf_counter()
        tasks = []
        for i in range(self.vus):
            if self.accounts:
                acc = self.accounts[i % len(self.accounts)]
                user, pwd = acc["username"], acc["password"]
                is_admin = bool(acc.get("admin"))
                xh = xff(i)
            else:
                is_admin = i % 10 == 0
                user, pwd = ("admin", "Admin@123") if is_admin else ("demo", "Demo@123")
                xh = None
            tasks.append(asyncio.create_task(self.vu(i, user, pwd, is_admin, xh)))
        # 启动错峰，模拟真实到达（默认 20/s）
        results = await asyncio.gather(*tasks, return_exceptions=True)
        self.wall = time.perf_counter() - t0
        errs = [r for r in results if isinstance(r, Exception)]
        return errs

    def report(self):
        out = {}
        for lb, st in sorted(self.stats.items()):
            out[lb] = st.row()
        out["聊天SSE(general-agent)"] = {
            **self.chat.row(),
            "ttft_p50": round(statistics.median(self.chat_ttft), 0) if self.chat_ttft else None,
            "ttft_p95": (
                round(sorted(self.chat_ttft)[int(len(self.chat_ttft) * 0.95) - 1], 0)
                if self.chat_ttft
                else None
            ),
            "avg_chunks": round(statistics.mean(self.chunks), 1) if self.chunks else None,
        }
        return out


async def admin_token(c):
    r = await c.post(
        V1 + "/auth/login",
        json={"username": "admin", "password": "Admin@123"},
        headers={"X-Forwarded-For": "10.77.255.254"},
    )
    r.raise_for_status()
    return {"Authorization": "Bearer " + r.json()["data"]["access_token"]}


async def provision(vus):
    """建 vus 个独立压测账号：自注册 → admin 审批 → 分配角色（每 10 个给 1 个 r_admin）。"""
    async with httpx.AsyncClient(verify=False, timeout=60) as c:
        ah = await admin_token(c)
        rs = await c.get(V1 + "/roles", headers=ah)
        roles = {r["code"]: r["id"] for r in rs.json()["data"]["items"]}
        rid_user, rid_admin = roles.get("r_user"), roles.get("r_admin")
        out = []
        for i in range(vus):
            reg = await c.post(
                V1 + "/auth/register",
                json={"username": lt_name(i), "name": f"压测账号{i}", "password": LT_PWD},
                headers={"X-Forwarded-For": xff(i)},
            )
            if reg.status_code != 200:
                print(f"{lt_name(i)} 注册失败 {reg.status_code} {reg.text[:120]}")
                continue
            uid = reg.json()["data"]["id"]
            ap_ = await c.post(f"{V1}/users/{uid}/approve", headers=ah)
            rl_ = await c.put(
                f"{V1}/users/{uid}/roles",
                json={"role_ids": [rid_admin if i % 10 == 0 else rid_user]},
                headers=ah,
            )
            if ap_.status_code != 200 or rl_.status_code != 200:
                print(f"{lt_name(i)} 审批/角色异常 {ap_.status_code}/{rl_.status_code}")
            out.append(
                {"id": uid, "username": lt_name(i), "password": LT_PWD, "admin": i % 10 == 0}
            )
            if i % 20 == 19:
                print(f"已建 {len(out)}/{vus}")
        with open(LT_USER_FILE, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=1)
        print(f"provision 完成：{len(out)} 个账号（r_admin {sum(1 for u in out if u['admin'])}）→ {LT_USER_FILE}")


async def approve(vus: int):
    """补审批通道：注册成功但审批/角色是同一个 admin 令牌在打，受 rl:api 120 次/分/用户约束，
    故按 PACE 限速逐个走（2 次/账号 ⇒ 100 账号约 2 分钟）。"""
    async with httpx.AsyncClient(verify=False, timeout=60) as c:
        ah = await admin_token(c)
        rs = await c.get(V1 + "/roles", headers=ah)
        roles = {r["code"]: r["id"] for r in rs.json()["data"]["items"]}
        rid_user, rid_admin = roles.get("r_user"), roles.get("r_admin")
        targets, page = {}, 1
        while True:
            us = await c.get(
                V1 + "/users",
                headers=ah,
                params={"page": page, "size": 100, "keyword": "lt-u"},
            )
            items = us.json()["data"]["items"]
            for it in items:
                if it["username"].startswith("lt-u"):
                    targets[it["username"]] = it
            if len(items) < 100:
                break
            page += 1
        out = []
        for i in range(vus):
            name = lt_name(i)
            row = targets.get(name)
            if row is None:
                print(f"{name} 不存在（注册未成功）")
                continue
            uid = row["id"]
            is_admin = i % 10 == 0
            if row["status"] == "pending":
                ap_ = await c.post(f"{V1}/users/{uid}/approve", headers=ah)
                await asyncio.sleep(PACE)
                if ap_.status_code != 200:
                    print(f"{name} 审批异常 {ap_.status_code}")
            rl_ = await c.put(
                f"{V1}/users/{uid}/roles",
                json={"role_ids": [rid_admin if is_admin else rid_user]},
                headers=ah,
            )
            await asyncio.sleep(PACE)
            if rl_.status_code != 200:
                print(f"{name} 角色异常 {rl_.status_code}")
            out.append({"id": uid, "username": name, "password": LT_PWD, "admin": is_admin})
            if len(out) % 25 == 0:
                print(f"已处理 {len(out)}/{len(targets)}")
        with open(LT_USER_FILE, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=1)
        print(f"approve 完成：{len(out)} 个可登录账号 → {LT_USER_FILE}")


async def cleanup(vus):
    """停用压测账号 + 软删其「压测探针」会话。"""
    async with httpx.AsyncClient(verify=False, timeout=60) as c:
        ah = await admin_token(c)
        accounts = []
        if os.path.exists(LT_USER_FILE):
            accounts = json.load(open(LT_USER_FILE, encoding="utf-8"))
        disabled = sessions = 0
        for idx, acc in enumerate(accounts):
            r = await c.post(
                V1 + "/auth/login",
                json={"username": acc["username"], "password": acc["password"]},
                headers={"X-Forwarded-For": xff(idx)},
            )
            if r.status_code == 200:
                h = {"Authorization": "Bearer " + r.json()["data"]["access_token"]}
                lst = await c.get(V1 + "/chat/sessions", headers=h, params={"page": 1, "size": 100})
                for s in lst.json()["data"]["items"]:
                    if str(s.get("title", "")).startswith(TITLE_PREFIX):
                        dr = await c.delete(f"{V1}/chat/sessions/{s['id']}", headers=h)
                        sessions += dr.status_code == 200
            await c.put(f"{V1}/users/{acc['id']}", json={"status": "disabled"}, headers=ah)
            disabled += 1
        print(f"cleanup：停用账号 {disabled}，软删压测会话 {sessions}")


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", default="run", choices=["run", "provision", "approve", "cleanup"])
    ap.add_argument("--base", default="https://localhost",
                    help="压测目标：https://localhost（经 IIS）或 http://127.0.0.1:8100（直连）")
    ap.add_argument("--vus", type=int, default=100)
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--chat-cap", type=int, default=6)
    ap.add_argument("--chat-only", action="store_true")
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    set_base(a.base)
    print(f"目标={BASE}  mode={a.mode}  vus={a.vus}")
    if a.mode == "provision":
        await provision(a.vus)
        return
    if a.mode == "approve":
        await approve(a.vus)
        return
    if a.mode == "cleanup":
        await cleanup(a.vus)
        return
    accounts = None
    if os.path.exists(LT_USER_FILE):
        accounts = json.load(open(LT_USER_FILE, encoding="utf-8"))
        print(f"已加载 {len(accounts)} 个独立压测账号（{LT_USER_FILE}）")
    else:
        print(f"警告：{LT_USER_FILE} 不存在，将回退为 demo/admin 共用账号（会命中 120 次/分/用户限流）")
    r = Runner(a.vus, a.rounds, a.chat_cap, a.chat_only, accounts)
    errs = await r.run()
    rep = r.report()
    total_n = sum(v.get("n", 0) for v in rep.values())
    total_err = sum(v.get("http_err", 0) + v.get("net_err", 0) for v in rep.values())
    print(f"\nVUs={a.vus} rounds={a.rounds} chat_cap={a.chat_cap} 用时={r.wall:.1f}s")
    print(f"请求总数={total_n}  失败={total_err}  成功率={100*(1-total_err/max(total_n,1)):.2f}%")
    print(f"吞吐≈{total_n/r.wall:.1f} req/s   协程异常={len(errs)}")
    print(f"{'场景':<24}{'n':>6}{'ok':>6}{'err':>6}{'P50':>8}{'P95':>9}{'P99':>9}{'max':>9}")
    for lb, v in rep.items():
        if not v.get("n"):
            continue
        print(
            f"{lb:<24}{v['n']:>6}{v['ok']:>6}{v['http_err'] + v['net_err']:>6}"
            f"{v.get('p50','-'):>8}{v.get('p95','-'):>9}{v.get('p99','-'):>9}{v.get('max','-'):>9}"
        )
    codes = {lb: st.codes for lb, st in r.stats.items() if any(c not in (200,) for c in st.codes)}
    if codes:
        print("\n非 200 明细:", json.dumps(codes, ensure_ascii=False))
    if r.chat_errs:
        print("\n聊天失败样例:", json.dumps(r.chat_errs[:6], ensure_ascii=False))
    if r.uploads:
        print(f"\n落盘附件 {len(r.uploads)} 个:")
        for p in r.uploads:
            print("  ", p)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(
                {"wall": r.wall, "report": rep, "codes": codes,
                 "chat_errs": r.chat_errs, "uploads": r.uploads},
                f, ensure_ascii=False, indent=2,
            )


asyncio.run(main())
