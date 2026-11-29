# -*- coding: utf-8 -*-
"""迭代 8 / T02 · D8-16 种子直插模板五道关等效预检（留档 logs/precheck_008_templates.log）。

红线背景（D8-16）：sql_text 正常路径经注册五道关后方可入库（template.py 红线），
008 种子直插绕过应用层校验——等效口径：用 template_executor.validate_template_sql
（注册五道关同款函数）对 8 条模板 SQL 离线预检，通过方可入种子。

本脚本双重断言：
  1. diff 逐字一致：规范定义的 sql_text/params_json 以 SQL 字面量形态（' → ''）
     逐字存在于 scripts/seed/008_po_tracking_seed.sql（种子 INSERT 与预检输入一致）；
  2. 五道关预检：validate_template_sql 全量（①文本关 ②标识符白名单 ③占位符双向
     ④params schema ⑤a PARSEONLY ⑤b DM 绑定级反查）逐条通过。

前置：init_db.py 已执行（erp-k3 数据源播种 + 008 种子 5 视图注册 active），
AIS 库五视图已建（T01）。DPAPI CurrentUser 解密须与 init_db/NSSM 同账户。

用法：python scripts/precheck_008_templates.py（全过退出码 0，任一失败退出码 1）
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

LOG = ROOT / "logs" / "precheck_008_templates.log"
SEED_FILE = ROOT / "scripts" / "seed" / "008_po_tracking_seed.sql"

_lines: list[str] = []


def out(msg: str) -> None:
    print(msg)
    _lines.append(msg)


# ---------------------------------------------------------------------------
# 8 模板规范定义（与 008 种子 INSERT 逐字一致的唯一口径源；diff 断言机器保证）
# ---------------------------------------------------------------------------
TEMPLATES = [
    {
        "code": "po-progress-by-no",
        "sql_text": (
            "SELECT * FROM dbo.v_agent_po_progress\n"
            "WHERE [采购订单号] LIKE N'%' + @po_no + N'%'\n"
            "ORDER BY [采购订单号], [行号]"
        ),
        "params_json": (
            '[{"name":"po_no","type":"string","required":true,'
            '"pattern":"^[A-Za-z0-9-]{2,32}$","example":"CGDD000005"}]'
        ),
    },
    {
        "code": "po-progress-by-supplier",
        "sql_text": (
            "SELECT * FROM dbo.v_agent_po_progress\n"
            "WHERE [供应商名称] LIKE N'%' + @supplier + N'%'\n"
            "  AND (@date_from IS NULL OR [订单日期] >= @date_from)\n"
            "  AND (@date_to IS NULL OR [订单日期] <= @date_to)\n"
            "ORDER BY [订单日期], [采购订单号], [行号]"
        ),
        "params_json": (
            '[{"name":"supplier","type":"string","required":true,"example":"金蝶美华"},'
            '{"name":"date_from","type":"date","required":false,"example":"2018-01-01"},'
            '{"name":"date_to","type":"date","required":false,"example":"2018-12-31"}]'
        ),
    },
    {
        "code": "po-progress-open",
        "sql_text": (
            "SELECT * FROM dbo.v_agent_po_progress\n"
            "WHERE ((@overdue_only = 1 AND [逾期标记] = 1)\n"
            "   OR ((@overdue_only IS NULL OR @overdue_only = 0) AND [进度状态] IN (N'进行中', N'未开始')))\n"
            "  AND (@supplier IS NULL OR [供应商名称] LIKE N'%' + @supplier + N'%')\n"
            "  AND (@date_from IS NULL OR [订单日期] >= @date_from)\n"
            "  AND (@date_to IS NULL OR [订单日期] <= @date_to)\n"
            "ORDER BY [交货日期], [采购订单号], [行号]"
        ),
        "params_json": (
            '[{"name":"supplier","type":"string","required":false,"example":"金蝶美华"},'
            '{"name":"date_from","type":"date","required":false,"example":"2018-01-01"},'
            '{"name":"date_to","type":"date","required":false,"example":"2018-12-31"},'
            '{"name":"overdue_only","type":"int","required":false,"example":1}]'
        ),
    },
    {
        "code": "po-payable-due",
        "sql_text": (
            "SELECT * FROM dbo.v_agent_po_payable\n"
            "WHERE (ISNULL(@unwritten_only, 1) = 0 OR [核销状态] <> N'C')\n"
            "  AND (@date_from IS NULL OR [到期日] >= @date_from)\n"
            "  AND (@date_to IS NULL OR [到期日] <= @date_to)\n"
            "ORDER BY [到期日], [应付单号]"
        ),
        "params_json": (
            '[{"name":"date_from","type":"date","required":false,"example":"2018-01-01"},'
            '{"name":"date_to","type":"date","required":false,"example":"2018-12-31"},'
            '{"name":"unwritten_only","type":"int","required":false,"example":1}]'
        ),
    },
    {
        "code": "po-stage-receive",
        "sql_text": (
            "SELECT * FROM dbo.v_agent_po_receive\n"
            "WHERE [订单分录内码] IN (\n"
            "  SELECT [订单分录内码] FROM dbo.v_agent_po_progress\n"
            "  WHERE [采购订单号] LIKE N'%' + @po_no + N'%'\n"
            ")\n"
            "ORDER BY [收料日期], [收料单号]"
        ),
        "params_json": (
            '[{"name":"po_no","type":"string","required":true,'
            '"pattern":"^[A-Za-z0-9-]{2,32}$","example":"CGDD000005"}]'
        ),
    },
    {
        "code": "po-stage-instock",
        "sql_text": (
            "SELECT * FROM dbo.v_agent_po_instock\n"
            "WHERE [采购订单号] LIKE N'%' + @po_no + N'%'\n"
            "ORDER BY [入库日期], [入库单号]"
        ),
        "params_json": (
            '[{"name":"po_no","type":"string","required":true,'
            '"pattern":"^[A-Za-z0-9-]{2,32}$","example":"CGDD000005"}]'
        ),
    },
    {
        "code": "po-stage-payable",
        "sql_text": (
            "SELECT * FROM dbo.v_agent_po_payable\n"
            "WHERE [来源订单号] LIKE N'%' + @po_no + N'%'\n"
            "ORDER BY [业务日期], [应付单号]"
        ),
        "params_json": (
            '[{"name":"po_no","type":"string","required":true,'
            '"pattern":"^[A-Za-z0-9-]{2,32}$","example":"CGDD000005"}]'
        ),
    },
    {
        "code": "po-stage-paybill",
        "sql_text": (
            "SELECT * FROM dbo.v_agent_po_paybill\n"
            "WHERE [供应商名称] LIKE N'%' + @supplier + N'%'\n"
            "  AND (@date_from IS NULL OR [付款日期] >= @date_from)\n"
            "  AND (@date_to IS NULL OR [付款日期] <= @date_to)\n"
            "ORDER BY [付款日期], [付款单号]"
        ),
        "params_json": (
            '[{"name":"supplier","type":"string","required":true,"example":"金蝶美华"},'
            '{"name":"date_from","type":"date","required":false,"example":"2018-01-01"},'
            '{"name":"date_to","type":"date","required":false,"example":"2018-12-31"}]'
        ),
    },
]


def sql_literal(text: str) -> str:
    """Python 字符串 → T-SQL N'...' 字面量形态（' → '' 转义）。"""
    return "N'" + text.replace("'", "''") + "'"


def main() -> int:
    out("=" * 70)
    out("迭代 8 / T02 · D8-16 种子直插模板五道关等效预检（2026-09-01）")
    out("=" * 70)

    failures: list[str] = []

    # ---------- 1. diff 逐字一致断言（种子 INSERT ↔ 预检输入） ----------
    out("\n===== ① diff 逐字一致断言（008 种子 INSERT ↔ 预检输入） =====")
    seed_text = SEED_FILE.read_text(encoding="utf-8-sig")
    for tpl in TEMPLATES:
        sql_ok = sql_literal(tpl["sql_text"]) in seed_text
        params_ok = sql_literal(tpl["params_json"]) in seed_text
        status = "PASS" if (sql_ok and params_ok) else "FAIL"
        out(f"  [{status}] {tpl['code']}：sql_text 逐字={'一致' if sql_ok else '不一致'} "
            f"params_json 逐字={'一致' if params_ok else '不一致'}")
        if not (sql_ok and params_ok):
            failures.append(f"diff:{tpl['code']}")
    # code 清单双向断言：种子内恰含 8 条模板 INSERT
    missing = [t["code"] for t in TEMPLATES if f"code = N'{t['code']}'" not in seed_text]
    out(f"  [{'PASS' if not missing else 'FAIL'}] 种子内含全部 8 模板 code 守卫"
        + (f"（缺失={missing}）" if missing else ""))
    if missing:
        failures.append("diff:code-guard")

    # ---------- 2. 五道关等效预检（validate_template_sql 同款函数） ----------
    out("\n===== ② 五道关等效预检（validate_template_sql，①~⑤b 全量） =====")
    from app.core.database import SessionLocal
    from app.core.errors import BizError
    from app.models.datasource import Datasource
    from app.services.template_executor import _parse_params_decl, validate_template_sql

    db = SessionLocal()
    try:
        ds = db.query(Datasource).filter(Datasource.code == "erp-k3").first()
        if ds is None:
            out("  [FAIL] erp-k3 数据源不存在——请先执行 init_db.py（ensure_erp_k3_datasource）")
            failures.append("precheck:no-datasource")
            ds_id = -1
        else:
            ds_id = ds.id
            out(f"  erp-k3 数据源 id={ds_id} database={ds.database_name}（DPAPI 通道连接 AIS 预检）")

        for tpl in TEMPLATES:
            if ds_id < 0:
                break
            decls = _parse_params_decl(tpl["params_json"])
            try:
                normalized = validate_template_sql(db, ds_id, tpl["sql_text"], decls)
                # 规范化产出与输入一致性（关①仅剥首尾空白/尾随分号，本文输入本已规范）
                same = normalized == tpl["sql_text"].strip()
                out(f"  [PASS] {tpl['code']}：五道关全过"
                    + ("" if same else "（规范化产出与输入有差异，已记录）"))
                if not same:
                    out(f"    规范化产出：{normalized!r}")
            except BizError as exc:
                out(f"  [FAIL] {tpl['code']}：{exc.code} {exc.message}")
                failures.append(f"precheck:{tpl['code']}:{exc.code}")
            except Exception as exc:  # 连接/DPAPI 等运维异常如实记录
                out(f"  [FAIL] {tpl['code']}：{type(exc).__name__} {exc}")
                failures.append(f"precheck:{tpl['code']}:{type(exc).__name__}")
    finally:
        db.close()

    out("\n" + "=" * 70)
    if failures:
        out(f"预检结果：FAILED（{len(failures)} 项）{failures}")
    else:
        out("预检结果：8 条模板 diff 逐字一致 + 五道关全过（D8-16 等效口径达成）")
    out("=" * 70)
    LOG.write_text("\n".join(_lines) + "\n", encoding="utf-8")
    print(f"留档：{LOG}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
