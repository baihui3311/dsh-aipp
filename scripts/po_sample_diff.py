#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""迭代 8 抽样比对脚本（R8-08 / A1③，T04 固化，可复跑）。

抽样 10 张采购订单分录（覆盖四态：进行中/未开始/已完成/异常 + 逾期样本），
机器比对「视图直查值」vs「ERP 源表直查值」（绕视图直查 T_PUR_POORDER /
T_PUR_POORDERENTRY / _R / _D / _F / 供应商 / 物料多语言表）逐值比对：
  ① V1 全 23 列逐值一致（含 decimal/date/str，NULL 敏感）；
  ② [进度状态]/[逾期标记] 两计算列按状态机口径从源表值独立重算一致（D8-4/D8-13）；
  ③ 视图行数对账（V1~V5 执行日实测复核值留痕，不断言硬编码值，R8-01 口径）。

样本选取：从 v_agent_po_progress 动态取样（不硬编码单号，R8-01 风险缓解口径）——
按 [进度状态] 分组取 已完成×3 / 进行中×3 / 未开始×2 / 异常×2 = 10 行，
并强制覆盖 [逾期标记]=1 样本（若分组样本未覆盖则置换）。

输出：logs/po_sample_diff_report_YYYYMMDD_HHMMSS.txt（核对报告，10/10 一致为目标）；
任一不一致以非零码退出（诚实上报，禁止美化）。

运行：cd backend && CODEBUDDY_SAFE_DELETE_ENABLED=0 PYTHONPATH= \
  ../m10agent-venv/Scripts/python.exe ../scripts/po_sample_diff.py
"""
from __future__ import annotations

import os
import sys
import time
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pyodbc

from drill_env import admin_connect_str

REPO_ROOT = Path(__file__).resolve().parent.parent
LOGS_DIR = REPO_ROOT / "logs"

AIS_DB = os.environ.get("ERP_K3_DATABASE", "AIS20260424143620")
CONNECT_STR = admin_connect_str(AIS_DB)

REPORT: list[str] = []
MISMATCHES: list[str] = []

# 每态抽样数（合计 10）：覆盖四态
QUOTA = {"已完成": 3, "进行中": 3, "未开始": 2, "异常": 2}

COMPARE_COLS = [
    "采购订单号", "行号", "订单分录内码", "供应商编码", "供应商名称", "物料编码",
    "物料名称", "规格型号", "订单日期", "交货日期", "订购数量", "含税单价", "价税合计",
    "累计收料数量", "累计入库数量", "累计开票数量", "剩余收料数量", "剩余入库数量",
    "单据状态", "关闭状态", "审核日期", "进度状态", "逾期标记",
]

# 源表直查（绕视图，同一 JOIN 链路直接打基底表；列顺序与 COMPARE_COLS 对齐）
SOURCE_SQL = """
SELECT
  h.FBILLNO, e.FSEQ, e.FENTRYID,
  sup.FNUMBER, sl.FNAME, mat.FNUMBER, ml.FNAME, ml.FSPECIFICATION,
  h.FDATE, d.FDELIVERYDATE, e.FQTY, f.FTAXPRICE, f.FALLAMOUNT,
  r.FRECEIVEQTY, r.FSTOCKINQTY, r.FINVOICEQTY, r.FREMAINRECEIVEQTY, r.FREMAINSTOCKINQTY,
  h.FDOCUMENTSTATUS, h.FCLOSESTATUS, h.FAPPROVEDATE
FROM dbo.T_PUR_POORDER h
JOIN dbo.T_PUR_POORDERENTRY e   ON e.FID = h.FID
JOIN dbo.T_PUR_POORDERENTRY_R r ON r.FENTRYID = e.FENTRYID
LEFT JOIN dbo.T_PUR_POORDERENTRY_D d ON d.FENTRYID = e.FENTRYID
LEFT JOIN dbo.T_PUR_POORDERENTRY_F f ON f.FENTRYID = e.FENTRYID
LEFT JOIN dbo.T_BD_SUPPLIER sup ON sup.FSUPPLIERID = h.FSUPPLIERID
LEFT JOIN dbo.T_BD_SUPPLIER_L sl ON sl.FSUPPLIERID = h.FSUPPLIERID AND sl.FLOCALEID = 2052
LEFT JOIN dbo.T_BD_MATERIAL mat ON mat.FMATERIALID = e.FMATERIALID
LEFT JOIN dbo.T_BD_MATERIAL_L ml ON ml.FMATERIALID = e.FMATERIALID AND ml.FLOCALEID = 2052
WHERE e.FENTRYID = ?
"""


def rep(line: str) -> None:
    print(line, flush=True)
    REPORT.append(line)


def norm(v):
    """值归一化：decimal 去尾零、date/datetime 归一到 date 比较、str 去首尾空格。"""
    if v is None:
        return None
    if isinstance(v, Decimal):
        return v.normalize()
    if isinstance(v, float):
        return Decimal(str(v)).normalize()
    if isinstance(v, datetime):
        return v.date() if (v.hour, v.minute, v.second, v.microsecond) == (0, 0, 0, 0) else v
    if isinstance(v, date):
        return v
    if isinstance(v, str):
        return v.strip()
    return v


def state_machine(close_status: str, qty, stockin, invoice, receive, delivery) -> tuple[str, int]:
    """按 D8-4/D8-13 口径从源表值独立重算 [进度状态]/[逾期标记]。"""
    qty = qty or Decimal(0)
    stockin = stockin or Decimal(0)
    invoice = invoice or Decimal(0)
    receive = receive or Decimal(0)
    if isinstance(delivery, datetime):
        delivery = delivery.date()
    if (close_status or "").strip() == "B" and stockin < qty:
        status = "异常"
    elif stockin >= qty and invoice >= qty:
        status = "已完成"
    elif receive > 0 or stockin > 0 or invoice > 0:
        status = "进行中"
    else:
        status = "未开始"
    overdue = 1 if (delivery is not None and delivery < date.today() and stockin < qty) else 0
    return status, overdue


def main() -> int:
    rep("=" * 72)
    rep(f"迭代 8 抽样比对（R8-08/A1③）库={AIS_DB} 时间={time.strftime('%Y-%m-%d %H:%M:%S')}")
    rep("=" * 72)

    conn = pyodbc.connect(CONNECT_STR, autocommit=True, timeout=15)
    cur = conn.cursor()

    # ---- 视图行数对账留痕（执行日实测复核值，不硬断言）----
    counts = {}
    for v in ("v_agent_po_progress", "v_agent_po_receive", "v_agent_po_instock",
              "v_agent_po_payable", "v_agent_po_paybill"):
        counts[v] = cur.execute(f"SELECT COUNT(*) FROM dbo.{v}").fetchval()
    rep(f"[0] 五视图行数实测：{counts}（T01 复核基线 V1=18/V2=14/V3=17/V4=55/V5=4）")

    # ---- 动态取样：四态配额 + 强制覆盖逾期 ----
    sample: list[dict] = []
    for status, n in QUOTA.items():
        rows = cur.execute(
            f"SELECT TOP {n} * FROM dbo.v_agent_po_progress WHERE [进度状态] = ? "
            "ORDER BY [采购订单号], [行号]", status).fetchall()
        cols = [c[0] for c in cur.description]
        sample.extend(dict(zip(cols, r)) for r in rows)
    if not any(s["逾期标记"] == 1 for s in sample):
        od = cur.execute(
            "SELECT TOP 1 * FROM dbo.v_agent_po_progress WHERE [逾期标记] = 1 "
            "ORDER BY [采购订单号], [行号]").fetchall()
        if od:
            cols = [c[0] for c in cur.description]
            sample[-1] = dict(zip(cols, od[0]))
    states = {}
    for s in sample:
        states[s["进度状态"]] = states.get(s["进度状态"], 0) + 1
    rep(f"[1] 取样 {len(sample)} 行：状态分布={states} "
        f"逾期样本={sum(1 for s in sample if s['逾期标记'] == 1)} 行")
    assert len(sample) == 10, f"取样不足 10 行（实际 {len(sample)}）——四态样本缺失，如实上报"

    # ---- 逐行逐值比对 ----
    pass_count = 0
    for idx, vrow in enumerate(sample, 1):
        entry_id = vrow["订单分录内码"]
        po_no = vrow["采购订单号"]
        tag = f"样本{idx:02d} {po_no}#行{vrow['行号']}[{vrow['进度状态']}{'/逾期' if vrow['逾期标记'] else ''}]"

        src = cur.execute(SOURCE_SQL, entry_id).fetchall()
        if len(src) != 1:
            MISMATCHES.append(tag)
            rep(f"[FAIL] {tag}：源表直查返回 {len(src)} 行（期望 1）")
            continue
        srow = src[0]

        diffs = []
        # 21 个直映射列按位置对齐（SOURCE_SQL 列序 = COMPARE_COLS 前 21 列；
        # 进度状态/逾期标记两计算列下方独立重算比对）
        for i, col in enumerate(COMPARE_COLS[:-2]):
            v_val = norm(vrow[col])
            s_val = norm(srow[i])
            if v_val != s_val:
                diffs.append(f"{col}: 视图={v_val!r} vs 源表={s_val!r}")

        # 计算列独立重算
        # 计算列独立重算（srow 位置：10=订购 13=收料 14=入库 15=开票 19=关闭 9=交期）
        exp_status, exp_overdue = state_machine(
            srow[19], srow[10], srow[14], srow[15], srow[13],
            srow[9])
        if vrow["进度状态"] != exp_status:
            diffs.append(f"进度状态: 视图={vrow['进度状态']!r} vs 重算={exp_status!r}")
        if int(vrow["逾期标记"]) != exp_overdue:
            diffs.append(f"逾期标记: 视图={vrow['逾期标记']!r} vs 重算={exp_overdue!r}")

        if diffs:
            MISMATCHES.append(tag)
            rep(f"[FAIL] {tag}：{len(diffs)} 处不一致")
            for d in diffs:
                rep(f"        - {d}")
        else:
            pass_count += 1
            rep(f"[PASS] {tag}：23 列逐值一致（含状态机重算 "
                f"{exp_status}{'+逾期' if exp_overdue else ''}）")

    # ---- 汇总 ----
    rep("=" * 72)
    rep(f"抽样比对结果：{pass_count}/{len(sample)} 一致")
    ts = time.strftime("%Y%m%d_%H%M%S")
    report_path = LOGS_DIR / f"po_sample_diff_report_{ts}.txt"
    report_path.write_text("\n".join(REPORT) + "\n", encoding="utf-8")
    rep(f"核对报告已落盘：{report_path}")
    conn.close()
    if MISMATCHES:
        rep(f"不一致样本：{MISMATCHES}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
