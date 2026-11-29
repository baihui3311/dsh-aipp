# -*- coding: utf-8 -*-
"""迭代 8 / T05 · A1 全链路对账证据脚本（可复跑，证据落 logs/qa_iter8_a1_recon.log）。

覆盖 A1①③⑤⑥ 机器可对账部分（对话三入口与卡片由 qa_iter8_po_golden.py 覆盖）：
  1. 五视图注册预览行数（admin API preview，四道防线全链）vs AIS 库 COUNT 实测对账
     （基线 18/14/17/55/4，以执行日实测复核值为准）；
  2. 注册视图 columns_json 列数 vs 视图实际列数对账（元数据快照一致性）；
  3. demo 面板可见（app-catalog 含 po-tracking-agent）+ admin 管理面可见；
  4. meta_json 工具留痕 DB 核验（C.2.3：最近 assistant 行 tool_hits tpl_code/row_count 非空）；
  5. erp-main 零变更回归（C.2.5：datasource_view id=1317 active 不动）。

用法：python scripts/qa_iter8_a1_recon.py（全过退出码 0，任一失败退出码 1）
环境变量覆盖：QA_BASE_URL（默认 http://localhost:8100）
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

import httpx  # noqa: E402
import pyodbc  # noqa: E402

from drill_env import admin_connect_str, app_connect_str  # noqa: E402

BASE_URL = os.environ.get("QA_BASE_URL", "http://localhost:8100").rstrip("/")
API = BASE_URL + "/api/v1"
TIMEOUT = httpx.Timeout(connect=10.0, read=120.0, write=10.0, pool=10.0)

PLATFORM_DSN = app_connect_str("M10AIAgent")
AIS_DB = os.environ.get("ERP_K3_DATABASE", "AIS20260424143620")
AIS_DSN = admin_connect_str(AIS_DB)

EXPECTED_VIEWS = {
    "dbo.v_agent_po_progress": "采购订单全链路进度",
    "dbo.v_agent_po_receive": "收料环节明细",
    "dbo.v_agent_po_instock": "入库环节明细",
    "dbo.v_agent_po_payable": "开票应付环节明细",
    "dbo.v_agent_po_paybill": "付款环节明细",
}

EVIDENCE: list[str] = []
FAILURES: list[str] = []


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


def main() -> int:
    ev("=" * 72)
    ev(f"迭代 8 / T05 A1 全链路对账 目标={BASE_URL} 时间={time.strftime('%Y-%m-%d %H:%M:%S')}")
    ev("=" * 72)

    pconn = pyodbc.connect(PLATFORM_DSN, autocommit=True, timeout=15)
    pcur = pconn.cursor()
    aconn = pyodbc.connect(AIS_DSN, autocommit=True, timeout=15)
    acur = aconn.cursor()

    with httpx.Client(timeout=TIMEOUT) as client:
        tok = client.post(f"{API}/auth/login",
                          json={"username": "admin", "password": "Admin@123"})
        assert tok.status_code == 200, f"admin 登录失败 {tok.status_code}"
        admin_h = {"Authorization": f"Bearer {tok.json()['data']['access_token']}"}
        tok = client.post(f"{API}/auth/login",
                          json={"username": "demo", "password": "Demo@123"})
        assert tok.status_code == 200, f"demo 登录失败 {tok.status_code}"
        demo_h = {"Authorization": f"Bearer {tok.json()['data']['access_token']}"}
        ev("[0] admin/demo 登录成功")

        # ---- 1. 五视图注册预览行数 vs AIS COUNT 对账 ----
        def _preview_recon() -> str:
            ds_id = pcur.execute(
                "SELECT id FROM dbo.datasource WHERE code=N'erp-k3'").fetchval()
            assert ds_id, "erp-k3 数据源不存在"
            rows = pcur.execute(
                "SELECT id, view_name, status, columns_json FROM dbo.datasource_view "
                "WHERE datasource_id=? AND status=N'active'", ds_id).fetchall()
            assert len(rows) == 5, f"erp-k3 active 视图注册数={len(rows)}≠5"
            details = []
            for vid, view_name, status, columns_json in rows:
                assert view_name in EXPECTED_VIEWS, f"未登记视图：{view_name}"
                # 平台预览（四道防线全链，TOP 100 上限内行数=全量）
                resp = client.post(f"{API}/datasources/{ds_id}/views/{vid}/preview",
                                   json={"limit": 100}, headers=admin_h)
                assert resp.status_code == 200, \
                    f"{view_name} 预览 HTTP {resp.status_code}: {resp.text[:120]}"
                pdata = resp.json()["data"]
                preview_rows = len(pdata["rows"])
                db_count = acur.execute(
                    f"SELECT COUNT(*) FROM {view_name}").fetchval()
                assert preview_rows == db_count, \
                    f"{view_name} 预览行数={preview_rows} ≠ COUNT={db_count}"
                # columns_json 列数 vs 视图实际列数
                reg_cols = len(json.loads(columns_json))
                acur.execute(
                    "SELECT COUNT(*) FROM sys.columns WHERE object_id = OBJECT_ID(?)",
                    view_name)
                actual_cols = acur.fetchval()
                assert reg_cols == actual_cols, \
                    f"{view_name} 注册列数={reg_cols} ≠ 实际列数={actual_cols}"
                details.append(f"{view_name.split('.')[-1]}={db_count}行/{actual_cols}列")
            return "预览=COUNT 且注册列数=实际列数：" + "；".join(details)
        check("A1① 五视图注册预览行数对账（preview vs COUNT + 列元数据）", _preview_recon)

        # ---- 2. demo 面板可见 + admin 管理面可见 ----
        def _panel_visible() -> str:
            cat = client.get(f"{API}/app-catalog", headers=demo_h)
            assert cat.status_code == 200, f"demo catalog HTTP {cat.status_code}"
            assert "po-tracking-agent" in cat.text, "demo 面板不见 po-tracking-agent"
            assert "采购订单进度跟踪" in cat.text, "demo 面板缺智能体中文名"
            adm = client.get(f"{API}/apps", headers=admin_h)
            assert adm.status_code == 200, f"admin apps HTTP {adm.status_code}"
            assert "po-tracking-agent" in adm.text, "admin 管理面不见 po-tracking-agent"
            return "demo app-catalog 含 po-tracking-agent「采购订单进度跟踪」；admin /apps 同在"
        check("A1② demo 面板可见 + admin 管理面可见", _panel_visible)

        # ---- 3. meta_json 工具留痕 DB 核验（C.2.3）----
        def _meta_recon() -> str:
            rows = pcur.execute(
                "SELECT TOP 5 m.id, m.meta_json FROM dbo.chat_message m "
                "WHERE m.role=N'assistant' AND ISJSON(m.meta_json)=1 "
                "AND m.meta_json LIKE N'%tool_hits%' ORDER BY m.id DESC").fetchall()
            assert rows, "无 tool_hits 留痕的 assistant 消息（golden 未跑？）"
            details = []
            for mid, meta_raw in rows:
                hits = json.loads(meta_raw).get("tool_hits", [])
                assert isinstance(hits, list), f"message {mid} tool_hits 非数组"
                for h in hits:
                    assert h.get("tpl_code") and isinstance(h.get("row_count"), int), \
                        f"message {mid} 留痕缺 tpl_code/row_count：{h}"
                details.append(f"msg{mid}:{len(hits)}hits")
            sample = json.loads(rows[0][1])["tool_hits"][0]
            return (f"最近 5 轮 assistant 留痕核验通过（{'/'.join(details)}）；"
                    f"样本 tpl={sample['tpl_code']} rows={sample['row_count']} "
                    f"outcome={sample['outcome']}")
        check("A1⑤ meta_json 工具留痕 DB 核验（C.2.3）", _meta_recon)

        # ---- 4. erp-main 零变更回归（C.2.5）----
        def _erp_main_regression() -> str:
            row = pcur.execute(
                "SELECT id, view_name, status FROM dbo.datasource_view WHERE id=1317").fetchone()
            assert row, "datasource_view id=1317 不存在"
            assert row[1] in ("v_agent_receive_tracking", "dbo.v_agent_receive_tracking") \
                and row[2] == "active", f"1317 状态异动：{row}"
            ds = pcur.execute(
                "SELECT code, readonly, status FROM dbo.datasource WHERE code=N'erp-main'"
            ).fetchone()
            assert ds and ds[1] == 1, f"erp-main 行异动：{ds}"
            return f"id=1317 {row[1]} status={row[2]} 不动；erp-main readonly={ds[1]}"
        check("A1① erp-main 零变更回归（C.2.5）", _erp_main_regression)

    pconn.close()
    aconn.close()
    ev("=" * 72)
    log = ROOT / "logs" / "qa_iter8_a1_recon.log"
    if FAILURES:
        ev(f"A1 对账结果：{len(FAILURES)} 项 FAIL → {FAILURES}")
        log.write_text("\n".join(EVIDENCE) + "\n", encoding="utf-8")
        return 1
    ev("A1 对账全绿：4 项全 PASS")
    log.write_text("\n".join(EVIDENCE) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
