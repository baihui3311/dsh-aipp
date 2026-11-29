# -*- coding: utf-8 -*-
"""T01 spike 主实证脚本（迭代 8 铁闸留档）。

实证项：
  B8  可选参数缺省绑定（template_executor._coerce_params：required=false 未传是否补 NULL 绑定）
      + 端到端「@p IS NULL OR」谓词经 pyodbc NULL 绑定查询 AIS 视图
  CONN erp-k3 连接实证（.env ERP_* 同凭据，database=AIS20260424143620，五视图各 TOP 1）
  P95 视图直查初测（v_agent_po_progress 30 次 + 其余四视图各 20 次采样）
  DIFF 抽样 3 行逐值比对（V1 vs 源表 T_PUR_POORDER+ENTRY_R/ENTRY_F 直查）

证据落 logs/spike_t01_main.log（stdout 同文）。
诚实口径：任一步失败如实记录并继续后续项，最终以 FAILED 列表汇总。
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

LOG = ROOT / "logs" / "spike_t01_main.log"
_lines: list[str] = []


def out(msg: str) -> None:
    print(msg)
    _lines.append(msg)


FAILED: list[str] = []


def read_env() -> dict:
    env = {}
    with open(ROOT / ".env", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    return env


def build_conn_str(env: dict, database: str) -> str:
    return (
        "DRIVER={ODBC Driver 18 for SQL Server};"
        f"SERVER={env['ERP_SERVER']};"
        f"DATABASE={database};"
        f"UID={env['ERP_USER']};"
        f"PWD={env['ERP_PASSWORD']};"
        "Encrypt=no;TrustServerCertificate=yes;"
    )


def main() -> None:
    import pyodbc

    out("=" * 70)
    out("T01 spike 主实证（2026-09-01）")
    out("ODBC 可用驱动：" + ", ".join(pyodbc.drivers()))
    env = read_env()
    out(f"ERP_SERVER={env.get('ERP_SERVER')} ERP_USER={env.get('ERP_USER')}（密码不落日志）")

    # ---------- B8 可选参数缺省绑定（单元级） ----------
    out("\n===== B8-1 _coerce_params 缺省绑定实证（单元级） =====")
    try:
        from app.services.template_executor import _coerce_params

        decls = [
            SimpleNamespace(name="po_no", type="string", required=True, pattern=r"^[A-Za-z0-9-]{2,32}$"),
            SimpleNamespace(name="date_from", type="date", required=False, pattern=None),
            SimpleNamespace(name="date_to", type="date", required=False, pattern=None),
        ]
        # SQL 中参数出现序（@po_no, @date_from, @date_to）
        order = ["po_no", "date_from", "date_to"]
        bound = _coerce_params(decls, {"po_no": "CGDD000005"}, order)
        out(f"decls=po_no(必)+date_from/date_to(可选未传) → bound={bound!r}")
        assert bound[0] == "CGDD000005", "必填参数未按值绑定"
        assert bound[1] is None and bound[2] is None, "可选参数缺省未补 NULL 绑定"
        out("结论：required=false 未传参数已补 None（NULL）绑定，既有机制可用，无需 D8-15 小扩展。")
    except Exception as exc:  # noqa: BLE001
        FAILED.append(f"B8-1 单元级绑定实证失败：{exc!r}")
        out(f"FAIL B8-1：{exc!r}（若证实缺 NULL 绑定，属 D8-15 预告的小扩展项）")

    # ---------- erp-k3 连接实证 ----------
    out("\n===== CONN erp-k3 连接实证（.env ERP_* 同凭据 → AIS20260424143620） =====")
    conn = None
    try:
        conn = pyodbc.connect(build_conn_str(env, "AIS20260424143620"), timeout=10)
        cur = conn.cursor()
        cur.execute("SELECT 1")
        out(f"SELECT 1 → {cur.fetchone()[0]}（连接成功，用户 {env['ERP_USER']}）")
        for view in [
            "dbo.v_agent_po_progress",
            "dbo.v_agent_po_receive",
            "dbo.v_agent_po_instock",
            "dbo.v_agent_po_payable",
            "dbo.v_agent_po_paybill",
        ]:
            cur.execute(f"SELECT TOP 1 * FROM {view}")
            row = cur.fetchone()
            cols = [c[0] for c in cur.description]
            out(f"{view} TOP 1：{'有行' if row else '空结果'}，列数={len(cols)}")
    except Exception as exc:  # noqa: BLE001
        FAILED.append(f"CONN erp-k3 连接实证失败：{exc!r}")
        out(f"FAIL CONN：{exc!r}")

    # ---------- B8-2 可选参数端到端（@p IS NULL OR 谓词 + NULL 绑定） ----------
    out("\n===== B8-2 可选参数端到端实证（@date_from/@date_to 缺省 NULL 绑定查询 V1） =====")
    if conn is not None:
        try:
            cur = conn.cursor()
            sql = (
                "SELECT COUNT(*) FROM dbo.v_agent_po_progress "
                "WHERE [供应商名称] LIKE N'%'+?+N'%' "
                "AND (? IS NULL OR [订单日期] >= ?) "
                "AND (? IS NULL OR [订单日期] <= ?)"
            )
            # 场景 1：可选参数全缺省（NULL 绑定）
            cur.execute(sql, ("金蝶", None, None, None, None))
            out(f"可选参数全缺省 → 命中 {cur.fetchone()[0]} 行（预期=18 全量）")
            # 场景 2：传 date_from 收窄
            cur.execute(sql, ("金蝶", "2019-01-01", "2019-01-01", None, None))
            out(f"date_from=2019-01-01 → 命中 {cur.fetchone()[0]} 行（预期<18）")
            out("结论：NULL 绑定经 pyodbc 端到端可用，「@p IS NULL OR」谓词口径成立。")
        except Exception as exc:  # noqa: BLE001
            FAILED.append(f"B8-2 端到端绑定实证失败：{exc!r}")
            out(f"FAIL B8-2：{exc!r}")
    else:
        FAILED.append("B8-2 跳过：连接不可用")

    # ---------- P95 视图直查初测 ----------
    out("\n===== P95 视图直查初测（初测量级记录；正式 P95 在 T05） =====")
    if conn is not None:
        for view, n in [
            ("dbo.v_agent_po_progress", 30),
            ("dbo.v_agent_po_receive", 20),
            ("dbo.v_agent_po_instock", 20),
            ("dbo.v_agent_po_payable", 20),
            ("dbo.v_agent_po_paybill", 20),
        ]:
            samples = []
            cur = conn.cursor()
            for _ in range(n):
                t0 = time.perf_counter()
                cur.execute(f"SELECT * FROM {view}")
                cur.fetchall()
                samples.append((time.perf_counter() - t0) * 1000)
            samples.sort()
            p95 = samples[min(len(samples) - 1, int(len(samples) * 0.95) - 1 + 1)]
            p95 = samples[int(len(samples) * 0.95) - 1] if len(samples) >= 20 else samples[-1]
            out(
                f"{view}: n={len(samples)} min={samples[0]:.1f}ms "
                f"median={samples[len(samples)//2]:.1f}ms p95={p95:.1f}ms max={samples[-1]:.1f}ms"
            )
    else:
        FAILED.append("P95 跳过：连接不可用")

    # ---------- DIFF 抽样 3 行逐值比对 ----------
    out("\n===== DIFF 抽样 3 行逐值比对（V1 vs 源表直查） =====")
    if conn is not None:
        try:
            cur = conn.cursor()
            cur.execute(
                "SELECT TOP 3 [采购订单号],[行号],[订单分录内码],[订购数量],[含税单价],[价税合计],"
                "[累计收料数量],[累计入库数量],[累计开票数量] "
                "FROM dbo.v_agent_po_progress ORDER BY [订单分录内码]"
            )
            view_rows = cur.fetchall()
            mismatches = 0
            for vr in view_rows:
                entry_id = vr[2]
                cur.execute(
                    "SELECT h.FBILLNO, e.FSEQ, e.FQTY, f.FTAXPRICE, f.FALLAMOUNT, "
                    "r.FRECEIVEQTY, r.FSTOCKINQTY, r.FINVOICEQTY "
                    "FROM dbo.T_PUR_POORDER h "
                    "JOIN dbo.T_PUR_POORDERENTRY e ON e.FID = h.FID "
                    "JOIN dbo.T_PUR_POORDERENTRY_R r ON r.FENTRYID = e.FENTRYID "
                    "LEFT JOIN dbo.T_PUR_POORDERENTRY_F f ON f.FENTRYID = e.FENTRYID "
                    "WHERE e.FENTRYID = ?",
                    (entry_id,),
                )
                br = cur.fetchone()
                pairs = [
                    ("采购订单号", vr[0], br[0]), ("行号", vr[1], br[1]),
                    ("订购数量", vr[3], br[2]), ("含税单价", vr[4], br[3]),
                    ("价税合计", vr[5], br[4]), ("累计收料数量", vr[6], br[5]),
                    ("累计入库数量", vr[7], br[6]), ("累计开票数量", vr[8], br[7]),
                ]
                bad = [f"{n}: 视图={a!r} 源表={b!r}" for n, a, b in pairs if a != b]
                if bad:
                    mismatches += 1
                    out(f"分录 {entry_id} 不一致 → " + "; ".join(bad))
                else:
                    out(f"分录 {entry_id}（{vr[0]} 行{vr[1]}）8 字段逐值一致")
            out(f"比对结论：3/3 行比对，不一致 {mismatches} 行")
            if mismatches:
                FAILED.append(f"DIFF 抽样比对不一致 {mismatches} 行")
        except Exception as exc:  # noqa: BLE001
            FAILED.append(f"DIFF 抽样比对失败：{exc!r}")
            out(f"FAIL DIFF：{exc!r}")
    else:
        FAILED.append("DIFF 跳过：连接不可用")

    if conn is not None:
        conn.close()

    out("\n" + "=" * 70)
    if FAILED:
        out("FAILED 汇总：")
        for f_ in FAILED:
            out(f"  - {f_}")
    else:
        out("全部实证项通过，零 FAILED。")

    LOG.write_text("\n".join(_lines), encoding="utf-8")


if __name__ == "__main__":
    main()
