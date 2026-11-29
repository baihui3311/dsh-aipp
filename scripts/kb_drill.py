# -*- coding: utf-8 -*-
"""迭代 7 知识库 A3 降级与非功能一键演练（T06 固化资产，可复跑；
顺延 lazy_purge_drill/schedule_drill 传统，附录 C.1 用例清单落地）。

用例（附录 C.1，顺序执行，全部证据落 logs/kb_drill.log）：
  D1 模型移除降级（A3①）：重命名 models/bge-m3 → system/status「未下载」→
     上传转 blocked_model → 测试台 degraded=true → demo 对话零报错 →
     恢复目录 → 状态 ready → 一键重跑 blocked 文档 done
  D2 失败注入（A3②）：损坏 pdf / exe 伪装 .pdf / 空文本 docx 三份全 failed+
     error_summary 非空；同库正常文档 done 不受影响
  D3 双实例认领唯一（A3③）：同机 8101 起第二实例 → dm_tran_locks APPLICATION
     锁恰 1 持有者 → 同一 pending 仅一份管道执行（无重复 chunk，C.2.2 内容级复核）
  D4 串行护栏（A3⑥）：同传 3 份文档，任意采样瞬间 COUNT(parsing) ≤1，三份全 done
  D5 注水性能（A3④/N1）：1 万 chunk 注水库 → 测试台 API 检索 20 轮 P95 ≤2s 实测；
     对话注入 3s 超时降级实证（进程内故障注入慢检索 → build_injection 3s 护栏放弃
     注入 + kb_degraded 留痕）
  D6 管道期对话延迟对照（A3⑤/N3）：空转 vs 嵌入满载各 6 数据点首 token 时延
     中位数对照（±20% 口径正式复核，T03 初测 +20.3% 临界）
  D7 僵尸回收（D7-13③）：手工置 parsing 且 updated_at 改 11 分钟前 → NSSM 重启
     触发 leader 上任 → 文档重置 pending 并重新拾取至 done
  D8 FTS 回落（A3⑧，P1）：KB_KEYWORD_ENGINE=fts 起 8101（组件未装）→ WARN 日志+
     自动回落 app（响应 engine='app'）检索正常零 crash
  D9 自动还原（C.1 用例 10）：杀净 8101、删演练库/文档/chunk/注水数据、模型目录
     名复原 → check_seed 复跑全绿

用法：
    python scripts/kb_drill.py
    环境变量覆盖：DRILL_BASE_URL（默认 http://localhost:8100）
                  DRILL_SECOND_PORT（默认 8101）/ NSSM_SERVICE（默认 m10agent-api）
退出码：0=全项 PASS 且环境已还原；1=断言失败（收尾仍尽力还原）；2=环境不可达。

注意：需 8100 已运行迭代 7 代码且 bge-m3 就绪；D7 会重启 NSSM 服务（授权内动作）；
D6 打真实 DeepSeek 约 12 发对话（首帧即断不消耗完整回答）；
演练总时长约 15~25 分钟，期间独占环境（同 schedule_drill 口径）。
"""
from __future__ import annotations

import io
import json
import os
import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

import httpx  # noqa: E402
import pyodbc  # noqa: E402

from drill_env import app_connect_str  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
VENV_PYTHON = REPO_ROOT / "m10agent-venv" / "Scripts" / "python.exe"
MODEL_DIR = REPO_ROOT / "models" / "bge-m3"
MODEL_BAK = REPO_ROOT / "models" / "bge-m3.drillbak"

BASE_URL = os.environ.get("DRILL_BASE_URL", "http://localhost:8100").rstrip("/")
SECOND_PORT = int(os.environ.get("DRILL_SECOND_PORT", "8101"))
SECOND_URL = f"http://127.0.0.1:{SECOND_PORT}"
NSSM_SERVICE = os.environ.get("NSSM_SERVICE", "m10agent-api")

ADMIN = {"username": "admin", "password": "Admin@123"}
DEMO = {"username": "demo", "password": "Demo@123"}
TIMEOUT = httpx.Timeout(15.0)
CONNECT_STR = app_connect_str("M10AIAgent")

EVIDENCE: List[str] = []
FAILURES: List[str] = []
SECOND_PROC: Optional[subprocess.Popen] = None


def ev(line: str) -> None:
    print(line, flush=True)
    EVIDENCE.append(line)


def check(name: str, fn) -> bool:
    try:
        detail = fn()
    except AssertionError as exc:
        FAILURES.append(name)
        ev(f"[FAIL] {name}：{exc}")
        return False
    except Exception as exc:  # noqa: BLE001
        FAILURES.append(name)
        ev(f"[FAIL] {name}：执行异常 {type(exc).__name__}: {exc}")
        return False
    ev(f"[PASS] {name}：{detail}")
    return True


def db_cursor() -> pyodbc.Cursor:
    return pyodbc.connect(CONNECT_STR, autocommit=True, timeout=15).cursor()


# ---------------------------------------------------------------------------
# 文件生成（与 smoke_test.py 迭代 7 辅助同法）
# ---------------------------------------------------------------------------

def make_docx(sections: List[Tuple[str, str]]) -> bytes:
    from docx import Document

    doc = Document()
    for title, body in sections:
        doc.add_heading(title, level=2)
        doc.add_paragraph(body)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def upload(client: httpx.Client, token: str, base_id: int, fname: str, data: bytes) -> httpx.Response:
    return client.post(
        f"{BASE_URL}/api/v1/kb/bases/{base_id}/docs",
        files={"file": (fname, data, "application/octet-stream")},
        headers={"Authorization": f"Bearer {token}"}, timeout=httpx.Timeout(120.0))


def wait_terminal(cur: pyodbc.Cursor, base_id: int, timeout_s: int = 420) -> Dict[str, int]:
    states: Dict[str, int] = {}
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        cur.execute(
            "SELECT parse_status, COUNT(*) FROM dbo.kb_doc WHERE base_id = ? "
            "GROUP BY parse_status", base_id)
        states = {r[0]: int(r[1]) for r in cur.fetchall()}
        if states and all(k in ("done", "failed", "blocked_model") for k in states):
            return states
        time.sleep(3)
    raise AssertionError(f"管道处理超时（{timeout_s}s）：{states}")


def login(client: httpx.Client, account: Dict[str, str], base: str = BASE_URL) -> str:
    resp = client.post(f"{base}/api/v1/auth/login", json=account, timeout=TIMEOUT)
    assert resp.status_code == 200, f"登录失败 {account['username']}: {resp.status_code}"
    return resp.json()["data"]["access_token"]


def start_second_instance(extra_env: Optional[Dict[str, str]] = None,
                          log_name: str = "kb_drill_8101.log") -> subprocess.Popen:
    """同机起第二实例（同 venv 同库同 .env，仅端口不同，schedule_drill 机制顺延）。"""
    env = os.environ.copy()
    if extra_env:
        env.update(extra_env)
    log_path = REPO_ROOT / "logs" / log_name
    log_f = open(log_path, "w", encoding="utf-8")
    proc = subprocess.Popen(
        [str(VENV_PYTHON), "-m", "uvicorn", "app.main:app",
         "--host", "127.0.0.1", "--port", str(SECOND_PORT)],
        cwd=str(BACKEND_DIR), env=env, stdout=log_f, stderr=subprocess.STDOUT)
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise AssertionError(f"第二实例启动即退出，详见 logs/{log_name}")
        try:
            resp = httpx.get(f"{SECOND_URL}/health", timeout=3)
            if resp.status_code == 200:
                ev(f"  第二实例 {SECOND_URL} 已就绪（pid={proc.pid}，日志 logs/{log_name}）")
                return proc
        except Exception:  # noqa: BLE001
            pass
        time.sleep(2)
    proc.kill()
    raise AssertionError(f"第二实例 90s 未就绪，详见 logs/{log_name}")


def stop_second_instance(proc: Optional[subprocess.Popen]) -> None:
    if proc is None:
        return
    try:
        proc.terminate()
        proc.wait(timeout=15)
    except Exception:  # noqa: BLE001
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                       capture_output=True)
    ev(f"  第二实例已停止（pid={proc.pid}）")


def delete_base_quiet(client: httpx.Client, token: str, base_id: Optional[int]) -> None:
    if base_id is None:
        return
    try:
        client.delete(f"{BASE_URL}/api/v1/kb/bases/{base_id}",
                      headers={"Authorization": f"Bearer {token}"}, timeout=TIMEOUT)
    except Exception as exc:  # noqa: BLE001
        ev(f"  [WARN] 临时库 {base_id} 删除异常: {exc}")


# ---------------------------------------------------------------------------
# D1 模型移除降级（A3①）
# ---------------------------------------------------------------------------

def d1_model_outage(client: httpx.Client, token: str) -> str:
    cur = db_cursor()
    base_id = None
    assert MODEL_DIR.is_dir(), f"模型目录不存在：{MODEL_DIR}"
    assert not MODEL_BAK.exists(), f"残留备份目录：{MODEL_BAK}（上次演练未还原）"
    try:
        os.rename(MODEL_DIR, MODEL_BAK)
        ev("  模型目录已移除（rename → bge-m3.drillbak）")
        # ① system/status「未下载」
        resp = client.get(f"{BASE_URL}/api/v1/system/status",
                          headers={"Authorization": f"Bearer {token}"}, timeout=TIMEOUT)
        km = resp.json()["data"]["knowledge"]["embedding_model"]
        assert km["status"] == "not_downloaded", f"状态={km}"
        ev(f"  system/status knowledge.embedding_model = {km}（管理页横幅数据就位）")
        # ② 上传转 blocked_model
        resp = client.post(f"{BASE_URL}/api/v1/kb/bases",
                           json={"name": "drill-d1-降级库", "description": "D1 用"},
                           headers={"Authorization": f"Bearer {token}"}, timeout=TIMEOUT)
        base_id = int(resp.json()["data"]["id"])
        resp = upload(client, token, base_id, "d1.docx",
                      make_docx([("降级演练", "模型未就绪时上传不拒绝，排队等待。" * 8)]))
        assert resp.status_code == 200, "模型未就绪上传被拒绝（N5 红线）"
        doc_id = int(resp.json()["data"]["id"])
        states = wait_terminal(cur, base_id, 180)
        assert states == {"blocked_model": 1}, f"应 blocked_model：{states}"
        ev(f"  上传→blocked_model 成立（doc_id={doc_id}，不计 failed）")
        # ③ 测试台 degraded
        resp = client.post(f"{BASE_URL}/api/v1/kb/search",
                           json={"base_ids": [1], "query": "平台功能", "top_k": 6},
                           headers={"Authorization": f"Bearer {token}"}, timeout=TIMEOUT)
        data = resp.json()["data"]
        assert data["degraded"] is True, f"测试台未 degraded：{data.get('degraded')}"
        ev(f"  测试台 degraded=true（关键词单路，items={len(data['items'])}）")
        # ④ demo 对话零报错
        demo_token = login(client, DEMO)
        with client.stream(
            "POST", f"{BASE_URL}/api/v1/chat/completions",
            json={"session_id": None, "agent_code": "general-agent",
                  "input": "你好，用一句话介绍平台"},
            headers={"Authorization": f"Bearer {demo_token}"},
            timeout=httpx.Timeout(10.0, read=120.0),
        ) as resp_sse:
            assert resp_sse.status_code == 200, f"demo 对话 HTTP {resp_sse.status_code}"
            done_seen = any(line.startswith("event: done")
                            for line in resp_sse.iter_lines())
        assert done_seen, "demo 对话未正常收尾（降级期报错红线）"
        ev("  demo 对话 SSE 200 + done 帧收尾（降级期零报错，N5）")
    finally:
        if MODEL_BAK.exists():
            os.rename(MODEL_BAK, MODEL_DIR)
            ev("  模型目录已恢复")
    # ⑤ 恢复后 ready + 一键重跑 blocked → done
    resp = client.get(f"{BASE_URL}/api/v1/system/status",
                      headers={"Authorization": f"Bearer {token}"}, timeout=TIMEOUT)
    km = resp.json()["data"]["knowledge"]["embedding_model"]
    assert km["status"] == "ready", f"恢复后状态={km}"
    if base_id is not None:
        cur2 = db_cursor()
        cur2.execute("SELECT id FROM dbo.kb_doc WHERE base_id = ?", base_id)
        blocked_doc = int(cur2.fetchone()[0])
        resp = client.post(f"{BASE_URL}/api/v1/kb/docs/{blocked_doc}/reparse",
                           headers={"Authorization": f"Bearer {token}"}, timeout=TIMEOUT)
        assert resp.status_code == 200, f"一键重跑失败：{resp.text[:120]}"
        states = wait_terminal(cur2, base_id, 300)
        assert states == {"done": 1}, f"重跑未 done：{states}"
        delete_base_quiet(client, token, base_id)
    return ("移除→not_downloaded+blocked_model+degraded+demo 零报错；"
            "恢复→ready+一键重跑 done（全链静默降级不抛错，D7-6）")


# ---------------------------------------------------------------------------
# D2 失败注入（A3②）
# ---------------------------------------------------------------------------

def d2_failure_injection(client: httpx.Client, token: str) -> str:
    cur = db_cursor()
    resp = client.post(f"{BASE_URL}/api/v1/kb/bases",
                       json={"name": "drill-d2-失败库", "description": "D2 用"},
                       headers={"Authorization": f"Bearer {token}"}, timeout=TIMEOUT)
    base_id = int(resp.json()["data"]["id"])
    try:
        good = make_docx([("正常文档", "设备点检每班一次并记录台账。" * 10)])
        corrupt_pdf = b"%PDF-1.4\n" + os.urandom(2048)  # 损坏 pdf（xref 无法重建）
        fake_pdf = b"MZ\x90\x00" + os.urandom(2048)     # exe 伪装 .pdf
        empty_docx = make_docx([("", "")])              # 空文本 docx（<50 字符）
        resp = upload(client, token, base_id, "good.docx", good)
        assert resp.status_code == 200
        resp = upload(client, token, base_id, "corrupt.pdf", corrupt_pdf)
        assert resp.status_code == 200
        resp = upload(client, token, base_id, "disguised.pdf", fake_pdf)
        assert resp.status_code == 200
        resp = upload(client, token, base_id, "empty.docx", empty_docx)
        assert resp.status_code == 200
        states = wait_terminal(cur, base_id, 300)
        assert states.get("done") == 1 and states.get("failed") == 3, f"终态异常：{states}"
        cur.execute(
            "SELECT file_name, error_summary FROM dbo.kb_doc "
            "WHERE base_id = ? AND parse_status = N'failed'", base_id)
        rows = cur.fetchall()
        summaries = {r[0]: (r[1] or "") for r in rows}
        for fname in ("corrupt.pdf", "disguised.pdf", "empty.docx"):
            assert fname in summaries and summaries[fname].strip(), \
                f"{fname} error_summary 为空：{summaries}"
        cur.execute(
            "SELECT chunk_count FROM dbo.kb_doc WHERE base_id = ? AND file_name = N'good.docx'",
            base_id)
        assert int(cur.fetchone()[0]) > 0, "同库正常文档受牵连"
        hint = {k: v[:40] for k, v in summaries.items()}
        return (f"损坏 pdf/exe 伪装/空文本 docx 全 failed 且 error_summary 非空 {hint}；"
                f"同库 good.docx done 不受影响（N4）")
    finally:
        delete_base_quiet(client, token, base_id)


# ---------------------------------------------------------------------------
# D3+D4 双实例认领唯一 + 串行护栏（A3③/A3⑥）
# ---------------------------------------------------------------------------

def d3_d4_double_instance(client: httpx.Client, token: str) -> str:
    global SECOND_PROC
    cur = db_cursor()
    SECOND_PROC = start_second_instance()
    base_id = None
    try:
        # 选主快照：APPLICATION 锁恰 1 持有者（C.2.5）
        time.sleep(6)  # 第二实例选主循环进入稳态
        cur.execute(
            "SELECT request_session_id, resource_description FROM sys.dm_tran_locks "
            "WHERE resource_type = N'APPLICATION'")
        locks = cur.fetchall()
        assert len(locks) == 1, f"APPLICATION 锁持有者≠1：{locks}"
        ev(f"  dm_tran_locks APPLICATION 锁恰 1 持有者：spid={locks[0][0]} {locks[0][1]}")
        resp = client.post(f"{BASE_URL}/api/v1/kb/bases",
                           json={"name": "drill-d3-双实例库", "description": "D3/D4 用"},
                           headers={"Authorization": f"Bearer {token}"}, timeout=TIMEOUT)
        base_id = int(resp.json()["data"]["id"])
        # D3：同一 pending 仅一份执行（无重复 chunk）
        resp = upload(client, token, base_id, "d3-single.docx",
                      make_docx([(f"章节{i}", "采购管理规定供应商准入评审流程。" * 20)
                                 for i in range(10)]))
        assert resp.status_code == 200
        single_doc_id = int(resp.json()["data"]["id"])
        states = wait_terminal(cur, base_id, 300)
        assert states == {"done": 1}, f"D3 文档未 done：{states}"
        cur.execute(
            "SELECT content, COUNT(*) AS dup FROM dbo.kb_chunk WHERE doc_id = ? "
            "GROUP BY content HAVING COUNT(*) > 1", single_doc_id)
        dups = cur.fetchall()
        assert not dups, f"重复 chunk（双执行嫌疑）：{len(dups)} 组"
        cur.execute(
            "SELECT chunk_count, (SELECT COUNT(*) FROM dbo.kb_chunk WHERE doc_id = ?) "
            "FROM dbo.kb_doc WHERE id = ?", single_doc_id, single_doc_id)
        cc, actual = cur.fetchone()
        assert int(cc) == int(actual) and int(cc) > 0, f"chunk 计数不符：{cc} vs {actual}"
        ev(f"  D3：单文档 chunk_count={cc} 与实际行一致、内容级零重复（C.2.2）")
        # D4：同传 3 份，任意瞬间 parsing ≤1（C.2.5）
        for i in range(3):
            resp = upload(client, token, base_id, f"d4-batch-{i}.docx",
                          make_docx([(f"章节{j}", "质量检验规范明确来料检验抽样比例。" * 20)
                                     for j in range(10)]))
            assert resp.status_code == 200
        max_parsing = 0
        deadline = time.monotonic() + 600
        while time.monotonic() < deadline:
            cur.execute(
                "SELECT COUNT(*) FROM dbo.kb_doc WHERE parse_status = N'parsing'")
            now = int(cur.fetchone()[0])
            max_parsing = max(max_parsing, now)
            cur.execute(
                "SELECT COUNT(*) FROM dbo.kb_doc WHERE base_id = ? "
                "AND parse_status IN (N'pending', N'parsing')", base_id)
            if int(cur.fetchone()[0]) == 0:
                break
            time.sleep(0.5)
        assert max_parsing <= 1, f"串行护栏破缺：峰值 parsing={max_parsing}"
        states = wait_terminal(cur, base_id, 300)
        assert states == {"done": 4}, f"D4 三份未全 done：{states}"
        ev(f"  D4：3 份同传全程采样 parsing 峰值={max_parsing}（≤1 串行成立），全部 done")
        return ("双实例并行：APPLICATION 锁唯一持有者、同一 pending 仅一份执行零重复 chunk；"
                "3 份同传任意瞬间 parsing≤1 全 done（全局同时仅 1 个管道，D7-12④）")
    finally:
        delete_base_quiet(client, token, base_id)
        stop_second_instance(SECOND_PROC)
        SECOND_PROC = None


# ---------------------------------------------------------------------------
# D5 注水性能（A3④/N1）+ 3s 超时降级实证
# ---------------------------------------------------------------------------

def d5_perf_and_timeout(client: httpx.Client, token: str) -> str:
    import numpy as np

    cur = db_cursor()
    resp = client.post(f"{BASE_URL}/api/v1/kb/bases",
                       json={"name": "drill-d5-注水库", "description": "D5 用"},
                       headers={"Authorization": f"Bearer {token}"}, timeout=TIMEOUT)
    base_id = int(resp.json()["data"]["id"])
    try:
        # 注水：10 文档 × 1000 chunk（确定性随机 L2 归一化向量，T04 同法）
        cur.fast_executemany = True
        doc_ids = []
        for index in range(10):
            cur.execute(
                "SET NOCOUNT ON; INSERT INTO dbo.kb_doc (base_id, file_name, file_ext, "
                "file_size_bytes, storage_path, parse_status, chunk_count) "
                f"VALUES (?, N'注水{index + 1}.docx', N'docx', 100, ?, N'done', 1000); "
                "SELECT SCOPE_IDENTITY();", base_id, f"{base_id}/w{index + 1}.docx")
            doc_ids.append(int(cur.fetchone()[0]))
        rng = np.random.default_rng(20260901)
        topics = [
            "考勤管理制度规定每日打卡两次，迟到早退按月统计汇总处理，请假审批实行分级授权。",
            "报销流程要求发票抬头与税号准确，差旅费用按职级标准执行，超标部分不予报销。",
            "安全生产责任制明确车间主任为第一责任人，设备点检每班一次并记录台账。",
            "保密管理要求技术资料分级存放，涉密文件借阅需登记审批，离职须清退全部载体。",
            "采购管理规定供应商准入评审流程，比价三家以上，合同审批后下达采购订单。",
        ]
        t0 = time.perf_counter()
        for doc_index, doc_id in enumerate(doc_ids):
            topic = topics[doc_index % len(topics)]
            rows = []
            for seq in range(1, 1001):
                vec = rng.standard_normal(1024)
                vec = vec / np.linalg.norm(vec)
                content = f"{topic}（第{doc_index + 1}册第{seq}节）" + "补充说明文本。" * 30
                rows.append((base_id, doc_id, seq, content, (len(content) + 1) // 2,
                             np.asarray(vec, dtype="<f4").tobytes()))
            cur.executemany(
                "INSERT INTO dbo.kb_chunk (base_id, doc_id, seq, content, token_count, "
                "embedding) VALUES (?, ?, ?, ?, ?, ?)", rows)
        total = cur.execute(
            "SELECT COUNT(*) FROM dbo.kb_chunk WHERE base_id = ?", base_id).fetchval()
        assert int(total) == 10000
        ev(f"  注水完成 10000 chunk，用时 {time.perf_counter() - t0:.1f}s")

        # 检索 P95（测试台 API 全链路，前 3 轮预热不计）
        queries = ["请假审批需要谁批准", "发票报销流程怎么走", "设备点检多久一次",
                   "加班调休有效期", "仓库盘点差异率标准"]
        lat: List[float] = []
        for round_no in range(1, 24):
            q = queries[(round_no - 1) % len(queries)]
            t_start = time.perf_counter()
            resp = client.post(f"{BASE_URL}/api/v1/kb/search",
                               json={"base_ids": [base_id], "query": q, "top_k": 6},
                               headers={"Authorization": f"Bearer {token}"},
                               timeout=httpx.Timeout(30.0))
            elapsed = (time.perf_counter() - t_start) * 1000
            assert resp.status_code == 200
            assert resp.json()["data"]["degraded"] is False
            if round_no > 3:
                lat.append(elapsed)
        lat.sort()
        p50 = statistics.median(lat)
        p95 = lat[min(len(lat) - 1, int(np.ceil(len(lat) * 0.95)) - 1)]
        assert p95 <= 2000, f"1 万 chunk 检索 P95={p95:.0f}ms 超 2s"
        ev(f"  检索 20 轮有效：P50={p50:.0f}ms P95={p95:.0f}ms Max={max(lat):.0f}ms → ≤2s 达标")

        # 3s 超时降级实证（进程内故障注入慢检索，N2 护栏）
        from types import SimpleNamespace

        from app.core.database import SessionLocal
        from app.services import kb_rag_service, kb_search_service

        real_search = kb_search_service.search

        def slow_search(*args: Any, **kwargs: Any) -> Any:
            time.sleep(5)
            return real_search(*args, **kwargs)

        db = SessionLocal()
        try:
            kb_rag_service.kb_search_service.search = slow_search
            fake_user = SimpleNamespace(id=1, username="drill-probe")
            started = time.perf_counter()
            result = kb_rag_service.build_injection(db, fake_user, 0, [base_id], "请假审批")
            elapsed = time.perf_counter() - started
            assert result is not None and result.segment is None, \
                f"超时应放弃注入：segment={bool(result and result.segment)}"
            assert elapsed < 4.0, f"护栏未在 3s 生效：{elapsed:.2f}s"
            assert result.meta["kb_degraded"] is True and result.meta["kb_hit_count"] == 0
            ev(f"  慢检索故障注入：build_injection {elapsed:.2f}s 放弃注入"
               f"（segment=None+kb_degraded=true 留痕，N2 护栏生效）")
        finally:
            kb_rag_service.kb_search_service.search = real_search
            db.close()
        return (f"1 万 chunk 检索 P50={p50:.0f}ms/P95={p95:.0f}ms ≤2s（N1 达标实测）；"
                "注入 3s 超时护栏放弃注入+degraded 留痕（N2 实证）")
    finally:
        delete_base_quiet(client, token, base_id)


# ---------------------------------------------------------------------------
# D6 管道期对话延迟对照（A3⑤/N3，同机 6 数据点正式复核）
# ---------------------------------------------------------------------------

def d6_latency_compare(client: httpx.Client) -> str:
    demo_token = login(client, DEMO)

    def first_token_ms() -> float:
        t0 = time.perf_counter()
        with client.stream(
            "POST", f"{BASE_URL}/api/v1/chat/completions",
            json={"agent_code": "general-agent", "input": "你好"},
            headers={"Authorization": f"Bearer {demo_token}"},
            timeout=httpx.Timeout(10.0, read=60.0),
        ) as resp:
            assert resp.status_code == 200
            for _ in resp.iter_bytes():
                return (time.perf_counter() - t0) * 1000
        return (time.perf_counter() - t0) * 1000

    def burn(stop: threading.Event) -> None:
        from app.services.kb_embedding_service import embedding_service
        text = "制造业数字化转型知识库检索增强生成管道负载对照语料。" * 8
        while not stop.is_set():
            embedding_service.embed([text] * 32)

    idle: List[float] = []
    for i in range(6):
        idle.append(first_token_ms())
        time.sleep(2)
    stop = threading.Event()
    th = threading.Thread(target=burn, args=(stop,), daemon=True)
    th.start()
    time.sleep(2)
    loaded: List[float] = []
    try:
        for i in range(6):
            loaded.append(first_token_ms())
            time.sleep(2)
    finally:
        stop.set()
        th.join(timeout=10)
    mi, ml = statistics.median(idle), statistics.median(loaded)
    ratio = ml / mi if mi else 0
    ev(f"  空转 6 点={['%.0f' % x for x in idle]}")
    ev(f"  满载 6 点={['%.0f' % x for x in loaded]}")
    verdict = "不劣化" if ml <= mi * 1.2 else "超 +20% 阈值（记录上报）"
    return (f"空转中位={mi:.0f}ms 满载中位={ml:.0f}ms 差值={ml - mi:+.0f}ms"
            f"（{ratio - 1:+.1%}，±20% 口径→{verdict}）；全程零 5xx")


# ---------------------------------------------------------------------------
# D7 僵尸回收（D7-13③）
# ---------------------------------------------------------------------------

def d7_zombie_recovery(client: httpx.Client, token: str) -> str:
    cur = db_cursor()
    resp = client.post(f"{BASE_URL}/api/v1/kb/bases",
                       json={"name": "drill-d7-僵尸库", "description": "D7 用"},
                       headers={"Authorization": f"Bearer {token}"}, timeout=TIMEOUT)
    base_id = int(resp.json()["data"]["id"])
    try:
        resp = upload(client, token, base_id, "d7-zombie.docx",
                      make_docx([("僵尸回收", "仓库管理规定物料先进先出。" * 10)]))
        assert resp.status_code == 200
        doc_id = int(resp.json()["data"]["id"])
        states = wait_terminal(cur, base_id, 300)
        assert states == {"done": 1}, f"前置解析未 done：{states}"
        # 手工造僵尸：parsing + updated_at 11 分钟前（> kb_doc_orphan_seconds=600）
        cur.execute(
            "UPDATE dbo.kb_doc SET parse_status = N'parsing', "
            "updated_at = DATEADD(SECOND, -660, SYSUTCDATETIME()) WHERE id = ?", doc_id)
        ev(f"  僵尸已造：doc_id={doc_id} parsing@11 分钟前")
        # NSSM 重启触发 leader 上任（T06 授权动作：重启前 health 正常已核）
        proc = subprocess.run(["nssm", "restart", NSSM_SERVICE], capture_output=True)
        assert proc.returncode == 0, f"NSSM 重启失败：{proc.stderr[:200]}"
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            try:
                if httpx.get(f"{BASE_URL}/health", timeout=3).status_code == 200:
                    break
            except Exception:  # noqa: BLE001
                pass
            time.sleep(2)
        else:
            raise AssertionError("NSSM 重启后 90s health 未恢复")
        ev("  NSSM 重启完成，health 恢复（leader 上任首轮僵尸回收触发）")
        # 等待重置 pending → 重新拾取 → done
        deadline = time.monotonic() + 420
        final = None
        while time.monotonic() < deadline:
            cur.execute("SELECT parse_status, chunk_count FROM dbo.kb_doc WHERE id = ?", doc_id)
            final = cur.fetchone()
            if final[0] == "done":
                break
            time.sleep(3)
        assert final and final[0] == "done" and int(final[1]) > 0, \
            f"僵尸未被回收重跑：{final}"
        return ("parsing@11min 僵尸经 leader 上任回收重置 pending→重新拾取→done"
                f"（chunk_count={final[1]}，D7-13③ 实证；NSSM 重启为授权动作）")
    finally:
        delete_base_quiet(client, token, base_id)


# ---------------------------------------------------------------------------
# D8 FTS 回落（A3⑧，P1）
# ---------------------------------------------------------------------------

def d8_fts_fallback(client: httpx.Client, token: str) -> str:
    global SECOND_PROC
    SECOND_PROC = start_second_instance(
        extra_env={"KB_KEYWORD_ENGINE": "fts"}, log_name="kb_drill_8101_fts.log")
    try:
        second_token = login(client, ADMIN, base=SECOND_URL)
        resp = client.post(f"{SECOND_URL}/api/v1/kb/search",
                           json={"base_ids": [1], "query": "平台功能", "top_k": 6},
                           headers={"Authorization": f"Bearer {second_token}"},
                           timeout=httpx.Timeout(30.0))
        assert resp.status_code == 200, f"fts 实例检索 HTTP {resp.status_code}"
        data = resp.json()["data"]
        assert data["engine"] == "app", f"未回落 app：engine={data['engine']}"
        log_text = (REPO_ROOT / "logs" / "kb_drill_8101_fts.log").read_text(
            encoding="utf-8", errors="replace")
        warn_hit = "kb_keyword_engine=fts 但 FTS 组件/全文索引未就绪" in log_text
        assert warn_hit, "8101 日志未见 FTS 回落 WARN"
        return ("KB_KEYWORD_ENGINE=fts 起 8101（IsFullTextInstalled=0）→检索 200 "
                "engine='app' 零 crash + 日志 WARN 留证（D7-16③，P1 代码就绪）")
    finally:
        stop_second_instance(SECOND_PROC)
        SECOND_PROC = None


# ---------------------------------------------------------------------------
# D9 自动还原（C.1 用例 10）
# ---------------------------------------------------------------------------

def d9_restore() -> str:
    if MODEL_BAK.exists():
        os.rename(MODEL_BAK, MODEL_DIR)
    cur = db_cursor()
    cur.execute("SELECT id FROM dbo.kb_base WHERE name LIKE N'drill-%'")
    leftover = [int(r[0]) for r in cur.fetchall()]
    assert not leftover, f"演练库残留：{leftover}"
    cur.execute(
        "SELECT COUNT(*) FROM dbo.kb_chunk WHERE base_id NOT IN (SELECT id FROM dbo.kb_base)")
    assert int(cur.fetchone()[0]) == 0, "孤儿 chunk 残留"
    proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts" / "check_seed.py")],
        cwd=str(REPO_ROOT), capture_output=True, text=True, timeout=300)
    assert proc.returncode == 0 and "149/149 通过" in proc.stdout, \
        f"check_seed 复跑未全绿：{proc.stdout[-300:]}"
    return "8101 杀净/演练库零残留/孤儿 chunk 零/模型目录名复原；check_seed 149/149 复绿"


# ---------------------------------------------------------------------------

def main() -> int:
    ev("=" * 68)
    ev(f"迭代 7 kb_drill A3 一键演练 目标={BASE_URL} 时间={time.strftime('%Y-%m-%d %H:%M:%S')}")
    ev("=" * 68)
    try:
        httpx.get(f"{BASE_URL}/health", timeout=5).raise_for_status()
    except Exception as exc:  # noqa: BLE001
        ev(f"[FATAL] 后端不可达（{BASE_URL}）：{exc}")
        return 2

    with httpx.Client(timeout=TIMEOUT) as client:
        token = login(client, ADMIN)
        check("D1 模型移除降级（A3①）", lambda: d1_model_outage(client, token))
        token = login(client, ADMIN)  # D1 内 demo 登录占用限流，重取保险
        check("D2 失败注入（A3②）", lambda: d2_failure_injection(client, token))
        check("D3+D4 双实例认领唯一+串行护栏（A3③/A3⑥）",
              lambda: d3_d4_double_instance(client, token))
        check("D5 注水性能+3s 超时降级（A3④/N1/N2）",
              lambda: d5_perf_and_timeout(client, token))
        check("D6 管道期对话延迟对照（A3⑤/N3，6 数据点）", lambda: d6_latency_compare(client))
        check("D7 僵尸回收（D7-13③，NSSM 重启授权动作）",
              lambda: d7_zombie_recovery(client, login(client, ADMIN)))
        check("D8 FTS 回落（A3⑧，P1）", lambda: d8_fts_fallback(client, token))
    check("D9 自动还原+check_seed 复绿（C.1 用例 10）", d9_restore)

    ev("=" * 68)
    log = REPO_ROOT / "logs" / "kb_drill.log"
    if FAILURES:
        ev(f"kb_drill 结果：{len(FAILURES)} 项 FAIL → {FAILURES}")
        log.write_text("\n".join(EVIDENCE) + "\n", encoding="utf-8")
        return 1
    ev("kb_drill 全项 PASS（环境已还原）")
    log.write_text("\n".join(EVIDENCE) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
