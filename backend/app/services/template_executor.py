"""SQL 模板注册五道关与执行管线（迭代 4 / T03，D4-9/D4-10，共享约定 24/26；
迭代 4 BugFix D-QA4：tokenizer 三缺陷修补 + 关⑤ DM 绑定级反查升级）。

注册五道关（D4-9，务实解析方案——SQL Server 2016 无 parser 库、零新增依赖铁律下不自造 AST）：
  ① 文本关：去首尾空白；禁含 `--` 与 `/*`（注释可藏匿禁词，一刀切拒绝）；允许至多一个
     尾随 `;`（剥除后内部再含 `;` 即拒，杜绝堆叠语句）；必须以 SELECT/WITH 起始；
     禁词表词边界匹配（INSERT/UPDATE/DELETE/DROP/ALTER/CREATE/TRUNCATE/MERGE/EXEC/
     EXECUTE/GRANT/REVOKE/DENY/BACKUP/RESTORE/OPENROWSET/OPENDATASOURCE/BULK/INTO/
     xp_*/sp_*——INTO 拦 SELECT INTO 写表）
  ② 标识符白名单反查（第一道闸，regex 层）：字面量感知 tokenizer（跳过 '...' 字符串
     含 '' 转义）提取表源标识符——**FROM 后解析完整逗号表源列表**（逐项提取，bracket/
     括号内逗号不误切）、**FROM/JOIN 后零空白容忍**（T-SQL 允许 FROM[dbo].[t]/
     JOIN[dbo].[t]，D-QA4-01 修复）、**CROSS/OUTER APPLY 目标检查**（子查询放行、
     表值函数一律拒绝——含 OPENJSON 等内置行集函数本期不放行，D-QA4-03，如需开口径
     后续迭代单独立项）；WITH name AS ( 的 CTE 名集合豁免；其余逐个反查该数据源
     active 注册视图（view_name 精确比对，大小写不敏感），不在白名单 → 40001
     「模板引用了未注册的视图：{name}」
  ③ 参数占位符双向核验：tokenizer 提取 @name（拒绝 @@ 系统变量）；
     占位符 ⊆ params 声明 且 声明 ⊆ 占位符（未声明/未使用均 40001）
  ④ params schema 关：name/类型枚举/required/pattern 合法正则（仅 string）
     ——schema 层 pydantic 主检，本层复核（纵深双保险）
  ⑤ 库内预检双段（D-QA4 治本升级）：
     ⑤a SET PARSEONLY 语法预检（同连接分三批，实测单批次不生效坑见 _gate_parseonly）
     ⑤b **DM 绑定级反查**：sys.dm_exec_describe_first_result_set(@batch, NULL, 1)
        browse 模式（spike 实证 m10agent_ro 可执行，logs/t06_spike_dm2.log）——
        error 行（语法/对象无效/未闭合引号）→ 40001 内联；source_(schema,table)
        集合逐个比对「允许基对象集」（= 全部 active 注册视图经同一 DM 函数展开
        的基础对象，含嵌套视图递归展开），越集 → 40001。
        关键语义（spike 发现）：DM 将视图透明展开为基础对象，故比对口径是
        「基础对象可达集 ⊆ 允许集」而非「视图名 ∈ 白名单」——regex 关②管
        「引用形态必须是注册视图」（拦直引基础对象绕过，如 FROM sys.sysschobjs），
        DM 关⑤b 管「绑定对象不越注册视图可达范围」（拦 regex 漏抓形态），两层互补。

tokenizer 覆盖形态清单（R2 评审入口，QA 33 变体集固化于 tests/test_template_escape.py）：
  字面量掩码（'...' 含 '' 转义）；FROM/JOIN 后裸名/[bracket]/两段式/中文标识符/
  零空白/换行/制表符/NBSP；FROM 逗号表源列表（老式逗号 JOIN）；子查询嵌套 FROM
  逐层提取；多 CTE（WITH a AS(...), b AS(...)）豁免；CROSS/OUTER APPLY 目标；
  函数名逃逸按「未注册视图」截获；**无 FROM 常量 SELECT / CTE 自引用闭环一律拒绝**
  （fail-closed，架构师 V1.1 §2A 签核定稿——取代早期「放行+warning」过渡口径）。

M4-4 执行期活性复核（D-QA4-04 修复，架构师 V1.1 §2A 定稿）：run_template 执行前
用与注册期同一 tokenizer（_referenced_view_names）重提取表源标识符，逐个复核仍 ∈
该数据源 active 注册视图（应用库一次查询，不打 ERP、不重跑 DM describe）；
任一失效 → 40001「模板引用的视图已被注销」不执行——注册期信任快照不可信，
视图可能在模板注册后被注销，执行期必须独立复核。

别名形式契约澄清（R-QA-01 主理人裁定，设计接受行为）：模板可对已注册视图做任意
SELECT 变换（别名/过滤/排序/列子集/表达式），数据域=视图暴露面；别名形式
（FROM v x WHERE x.col）经 DM 绑定虽显示基表列，但 SQL 语义不可越出视图暴露列——
越界列（视图未暴露）绑定报错被关⑤ 截获（注册期 40001）。返回数据=视图自身
数据域，属模板本意功能，行为由 tests/test_template.py::TestAliasTransformAccepted 锁定。

执行管线（D4-10，红线：任何路径禁值级字符串拼接，含日志/审计不得拼参数值进 SQL 文本）：
  ① tokenizer 将 @name 按出现序重写为 pyodbc `?` 占位（同名参数多次出现按序重复取值）
  ② 参数值按声明类型强校验：int=StrictInt 语义（拒 bool/数字字符串）、decimal=Decimal
     解析、date/datetime=ISO 8601 严格解析、string=≤4000 字符+声明 pattern 全匹配；
     必填缺失/类型不合 → 40001。注入载荷（' OR 1=1--/;DROP/UNION SELECT）经 pyodbc
     参数绑定后天然惰性——值永远是值，到不了解析器
  ③ 行数护栏：cursor.fetchmany(101)，取到第 101 行 → 仅留前 100 行且 truncated=true
     （不拼接 TOP：保持模板作者语义完整，TOP 注入会破 ORDER BY 等合法结构）
  ④ 熔断/会话复用：engine_registry 连接（connect 事件已注入 conn.timeout=15 +
     READ UNCOMMITTED，D3-3/D3-5 顺延），HYT00/HYT01 → 50401，
     attention cancel 杀 ERP 侧查询（R2 spike 已实证）
  ⑤ 结果构造与 query_view 公共核心同形 {columns,rows,row_count,latency_ms,truncated}，
     供 tool_service 双轨（artifact + ≤4000 字符摘要）复用

并发护栏（实现决策，文档未明示）：执行前获取 preview_gate 全局并发闸门（与 preview/
query_view 同一 ERP 压力面，第 4 个 42901 不排队——省略会形成绕过通道）。
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Tuple

import pyodbc
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.dpapi import DpapiError
from app.core.errors import BizCode, BizError
from app.models.datasource import Datasource, DatasourceView
from app.models.template import SqlTemplate
from app.services.datasource_engine import engine_registry
from app.services.preview_executor import (
    _cell,
    _connect_reason,
    _db_reason,
    _echo_stmt,
    preview_gate,
)

logger = logging.getLogger(__name__)

__all__ = ["execute_template", "validate_template_sql"]

# ---------------------------------------------------------------------------
# 字面量感知 tokenizer（D4-9②/③、D4-10① 共用；共享约定 24：必须字面量感知）
# ---------------------------------------------------------------------------

_PARAM_RE = re.compile(r"@([A-Za-z_]\w{0,63})")


def _mask_literals(sql: str) -> str:
    """字面量掩码：'...' 字符串字面量（含 '' 转义）内容替换为等长空白，其余原样。

    返回串与输入等长（逐字符 1:1 替换），位置索引可直接映射回原文——
    D4-10① 重写时据此保留字面量原文（字面量内的 @ 不参与占位）。
    """
    chars = list(sql)
    length = len(chars)
    i = 0
    while i < length:
        if chars[i] == "'":
            j = i + 1
            while j < length:
                if chars[j] == "'":
                    if j + 1 < length and chars[j + 1] == "'":
                        j += 2  # '' 转义，仍在字面量内
                        continue
                    break
                j += 1
            for k in range(i, min(j + 1, length)):
                chars[k] = " "
            i = j + 1
        else:
            i += 1
    return "".join(chars)


# ---------------------------------------------------------------------------
# 注册五道关（D4-9）
# ---------------------------------------------------------------------------

# 禁词表（词边界匹配；INTO 拦 SELECT INTO 写表）
_FORBIDDEN_WORDS = (
    "INSERT", "UPDATE", "DELETE", "DROP", "ALTER", "CREATE", "TRUNCATE",
    "MERGE", "EXEC", "EXECUTE", "GRANT", "REVOKE", "DENY", "BACKUP",
    "RESTORE", "OPENROWSET", "OPENDATASOURCE", "BULK", "INTO",
)
_FORBIDDEN_RE = re.compile(
    r"\b(?:" + "|".join(_FORBIDDEN_WORDS) + r")\b", re.IGNORECASE
)
_SYSTEM_PROC_RE = re.compile(r"\b(?:xp|sp)_\w+", re.IGNORECASE)

# FROM/JOIN 后标识符：裸名 / [bracket] / 两段式（含中文，\w+CJK 区间）
_NAME_PART = r"(?:\[[^\]]+\]|[\w一-鿿]+)"
# CTE 名集合：WITH a AS ( ... ), b AS ( ...（AS 后零空白容忍）
_CTE_RE = re.compile(rf"(?:\bWITH|,)\s*({_NAME_PART})\s*AS\s*\(", re.IGNORECASE)
# CROSS/OUTER APPLY 目标（D-QA4-03）
_APPLY_RE = re.compile(r"\b(?:CROSS|OUTER)\s+APPLY\s*", re.IGNORECASE)
# 表源列表终止子句
_TABLE_SOURCE_END_RE = re.compile(
    r"\b(?:WHERE|GROUP|ORDER|HAVING|UNION|EXCEPT|INTERSECT|OPTION|FOR)\b", re.IGNORECASE
)
_LEADING_IDENT_RE = re.compile(
    rf"^\s*({_NAME_PART}(?:\s*\.\s*{_NAME_PART})?)"
)


def _normalize_identifier(raw: str) -> str:
    """标识符规范化：剥 bracket（含 bracket 内侧空格）、去点两侧空白、小写化。"""
    parts = [part.strip().strip("[]").strip().lower() for part in raw.split(".")]
    return ".".join(parts)


def _split_top_level_commas(text: str) -> List[str]:
    """按顶层逗号切分表源列表（括号深度与 [bracket] 内逗号不误切）。"""
    items: List[str] = []
    depth = 0
    in_bracket = False
    start = 0
    for index, ch in enumerate(text):
        if in_bracket:
            if ch == "]":
                in_bracket = False
        elif ch == "[":
            in_bracket = True
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        elif ch == "," and depth == 0:
            items.append(text[start:index])
            start = index + 1
    items.append(text[start:])
    return items


def _iter_from_lists(masked: str) -> List[str]:
    """每个 FROM 关键字后的表源列表文本（遇终止子句/配对外层闭括号止）。

    FROM 后零空白容忍（D-QA4-01：T-SQL 允许 FROM[dbo].[t]/FROM(子查询)）；
    bracket 内括号不扰动深度计数。
    """
    lists: List[str] = []
    length = len(masked)
    for match in re.finditer(r"\bFROM\b", masked, re.IGNORECASE):
        i = match.end()
        start = i
        depth = 0
        in_bracket = False
        while i < length:
            ch = masked[i]
            if in_bracket:
                if ch == "]":
                    in_bracket = False
            elif ch == "[":
                in_bracket = True
            elif ch == "(":
                depth += 1
            elif ch == ")":
                if depth == 0:
                    break  # 配对外层闭括号（子查询边界）——列表结束
                depth -= 1
            elif depth == 0 and _TABLE_SOURCE_END_RE.match(masked, i):
                break
            i += 1
        lists.append(masked[start:i])
    return lists


def _extract_identifiers(masked: str) -> set:
    """提取全部表源标识符（FROM 逗号列表逐项 + 项内 JOIN 前缀，零空白容忍）。

    D-QA4-01/02 修复：FROM/JOIN 后零空白（FROM[dbo].[t]/JOIN[dbo].[t]）与
    老式逗号 JOIN（FROM a, b 第二项）全部覆盖；子查询项（'(' 起始）跳过——
    其内层 FROM 由 _iter_from_lists 独立提取。
    """
    found: set = set()
    for list_text in _iter_from_lists(masked):
        for item in _split_top_level_commas(list_text):
            stripped = item.strip()
            if not stripped or stripped.startswith("("):
                continue
            leading = _LEADING_IDENT_RE.match(stripped)
            if leading:
                found.add(_normalize_identifier(leading.group(1)))
            for join_match in re.finditer(r"\bJOIN\s*", stripped, re.IGNORECASE):
                rest = stripped[join_match.end():]
                if rest.lstrip().startswith("("):
                    continue
                ident = _LEADING_IDENT_RE.match(rest)
                if ident:
                    found.add(_normalize_identifier(ident.group(1)))
    return found


def _gate_text(sql_raw: str) -> str:
    """关①文本关。通过返回规范化 sql_text（去首尾空白、剥唯一尾随分号）。"""
    sql = sql_raw.strip()
    if not sql:
        raise BizError(BizCode.PARAM_INVALID, "模板 SQL 不能为空", 400)
    if "--" in sql or "/*" in sql:
        raise BizError(BizCode.PARAM_INVALID, "模板 SQL 不允许包含注释（-- 或 /*）", 400)
    if sql.endswith(";"):
        sql = sql[:-1].rstrip()
    if ";" in sql:
        raise BizError(BizCode.PARAM_INVALID, "模板 SQL 只允许单条语句（不允许内部分号堆叠）", 400)
    masked = _mask_literals(sql)
    if not re.match(r"^\s*(?:SELECT|WITH)\b", masked, re.IGNORECASE):
        raise BizError(BizCode.PARAM_INVALID, "模板 SQL 必须以 SELECT 或 WITH 起始", 400)
    hit = _FORBIDDEN_RE.search(masked)
    if hit:
        raise BizError(BizCode.PARAM_INVALID, f"模板 SQL 含禁用关键字：{hit.group(0).upper()}", 400)
    hit = _SYSTEM_PROC_RE.search(masked)
    if hit:
        raise BizError(BizCode.PARAM_INVALID, f"模板 SQL 含禁用系统过程：{hit.group(0)}", 400)
    return sql


def _referenced_view_names(sql: str) -> set:
    """模板 SQL 引用的表源标识符集（掩码 + FROM 列表提取 − CTE 名豁免）。

    注册期（关②）与执行期（M4-4 活性复核）共用同一 tokenizer 结果——
    确定性提取，两期口径零漂移。
    """
    masked = _mask_literals(sql)
    cte_names = {_normalize_identifier(m.group(1)) for m in _CTE_RE.finditer(masked)}
    return _extract_identifiers(masked) - cte_names


def _check_apply_targets(masked: str) -> None:
    """CROSS/OUTER APPLY 目标检查：子查询放行、表值函数一律拒绝（D-QA4-03）。"""
    for apply_match in _APPLY_RE.finditer(masked):
        rest = masked[apply_match.end():].lstrip()
        if rest.startswith("("):
            continue  # 子查询目标：内层 FROM 已被 _extract_identifiers 覆盖
        raise BizError(
            BizCode.PARAM_INVALID,
            "CROSS/OUTER APPLY 的表值函数目标本期不放行（含内置行集函数）", 400,
        )


def _gate_whitelist(db: Session, ds_id: int, sql: str) -> None:
    """关②标识符白名单反查（第一道闸，regex 层；DM 关⑤b 为绑定级兜底）。

    CROSS/OUTER APPLY 目标检查（D-QA4-03）：子查询放行（内层 FROM 已被表源提取
    覆盖）；表值函数目标一律拒绝——含 OPENJSON 等内置行集函数本期不放行
    （如需开口径后续迭代单独立项）。
    fail-closed（架构师 V1.1 §2A 签核定稿）：未提取到任何表源标识符（无 FROM 的
    常量 SELECT / CTE 自引用闭环）一律 40001——模板不挂注册视图无数据语义，
    放行面就是风险面，宁严勿宽。
    """
    masked = _mask_literals(sql)
    _check_apply_targets(masked)
    referenced = _referenced_view_names(sql)
    if not referenced:
        raise BizError(
            BizCode.PARAM_INVALID,
            "模板 SQL 未引用任何已注册视图（fail-closed：无表源模板本期一律拒绝）", 400,
        )
    registered = {
        str(v.view_name).lower()
        for v in db.query(DatasourceView.view_name)
        .filter(DatasourceView.datasource_id == ds_id, DatasourceView.status == "active")
        .all()
    }
    for name in sorted(referenced):
        if name not in registered:
            raise BizError(
                BizCode.PARAM_INVALID, f"模板引用了未注册的视图：{name}", 400
            )


def _extract_placeholders(sql: str) -> List[str]:
    """关③输入：masked 文本提取 @name 占位符（按出现序，去重保序）。"""
    masked = _mask_literals(sql)
    if "@@" in masked:
        raise BizError(BizCode.PARAM_INVALID, "模板 SQL 不允许使用 @@ 系统变量", 400)
    seen: List[str] = []
    for match in _PARAM_RE.finditer(masked):
        name = match.group(1)
        if name not in seen:
            seen.append(name)
    return seen


def _gate_placeholders(sql: str, params: List[Any]) -> None:
    """关③占位符双向核验：占位符 ⊆ 声明 且 声明 ⊆ 占位符。"""
    used = set(_extract_placeholders(sql))
    declared = {p.name for p in params}
    undeclared = sorted(used - declared)
    if undeclared:
        raise BizError(
            BizCode.PARAM_INVALID,
            f"模板参数未声明：{', '.join('@' + n for n in undeclared)}", 400,
        )
    unused = sorted(declared - used)
    if unused:
        raise BizError(
            BizCode.PARAM_INVALID,
            f"声明的参数未在 SQL 中使用：{', '.join('@' + n for n in unused)}", 400,
        )


# 参数声明类型 → PARSEONLY 预检 DECLARE 映射类型
_DECLARE_TYPE_MAP = {
    "string": "NVARCHAR(4000)",
    "int": "INT",
    "decimal": "DECIMAL(38,10)",
    "date": "DATE",
    "datetime": "DATETIME2(3)",
}


def _gate_params_schema(params: List[Any]) -> None:
    """关④params schema 复核（schema 层 pydantic 主检之外的纵深双保险）。"""
    names: set = set()
    for decl in params:
        if not re.match(r"^[A-Za-z_]\w{0,63}$", str(decl.name)):
            raise BizError(BizCode.PARAM_INVALID, f"参数名不合法：{decl.name}", 400)
        if decl.name in names:
            raise BizError(BizCode.PARAM_INVALID, f"参数名重复声明：{decl.name}", 400)
        names.add(decl.name)
        if decl.type not in _DECLARE_TYPE_MAP:
            raise BizError(BizCode.PARAM_INVALID, f"参数类型不合法：{decl.type}", 400)
        if decl.pattern is not None:
            if decl.type != "string":
                raise BizError(BizCode.PARAM_INVALID, "pattern 仅 string 类型参数可声明", 400)
            try:
                re.compile(decl.pattern)
            except re.error as exc:
                raise BizError(BizCode.PARAM_INVALID, f"pattern 不是合法正则：{exc}", 400)


def _gate_parseonly(db: Session, ds_id: int, sql: str, params: List[Any]) -> None:
    """关⑤a 库内语法预检（SET PARSEONLY，纯解析零执行零副作用）。

    实测坑（T03 调试实证）：`SET PARSEONLY ON; <sql>; SET PARSEONLY OFF` 作为**单批次**
    发送时，整批在 SET 生效前已解析，PARSEONLY 对批内后续语句不生效，<sql> 会被
    **真实执行**（实测 WHERE 列与 INT 参数隐式转换在真实行数据上报 245 错误）。
    因此必须**同连接分三批**执行：先 SET PARSEONLY ON（独占一批）→ DECLARE+sql
    （本批在 PARSEONLY 态下解析）→ SET PARSEONLY OFF。
    """
    ds = db.get(Datasource, ds_id)
    if ds is None or ds.tenant_id != 1:
        raise BizError(BizCode.NOT_FOUND, "数据源不存在", 404)
    declares = "; ".join(
        f"DECLARE @{decl.name} {_DECLARE_TYPE_MAP[decl.type]}" for decl in params
    )
    batch = f"{declares}; {sql}" if declares else sql
    engine = engine_registry.get_engine(ds)  # DpapiError 透传（调用方转 50000 运维文案）
    try:
        connection = engine.raw_connection()
    except (DBAPIError, pyodbc.Error) as exc:
        logger.warning("模板注册预检目标库连接失败：ds=%s %s", ds.code, exc)
        raise BizError(
            BizCode.DS_UNREACHABLE, "数据源连接失败，请先在数据源页测试连通性", 504
        ) from exc
    try:
        cursor = connection.cursor()
        try:
            cursor.execute("SET PARSEONLY ON")
            try:
                cursor.execute(batch)
            finally:
                cursor.execute("SET PARSEONLY OFF")
        except pyodbc.Error as exc:
            # 语法错误 → 40001 内联明细（admin 注册体验；截断防长文，管理接口专有口径）
            detail = str(exc).splitlines()[0][:200] if str(exc) else type(exc).__name__
            raise BizError(
                BizCode.PARAM_INVALID, f"模板 SQL 语法预检失败：{detail}", 400
            ) from exc
    finally:
        connection.close()


def _allowed_base_objects(cursor: Any, db: Session, ds_id: int) -> set:
    """允许基对象集：全部 active 注册视图经 DM 函数展开的基础对象（含嵌套视图递归）。

    展开失败的注册视图（可能已被 DBA 删除）记 warning 且不贡献允许项（收窄不放宽）。
    """
    allowed: set = set()
    views = (
        db.query(DatasourceView)
        .filter(DatasourceView.datasource_id == ds_id, DatasourceView.status == "active")
        .all()
    )
    for view in views:
        quoted = ".".join(f"[{part}]" for part in view.view_name.split("."))
        try:
            rows = cursor.execute(
                "SELECT DISTINCT source_schema, source_table "
                "FROM sys.dm_exec_describe_first_result_set(?, NULL, 1)",
                f"SELECT * FROM {quoted}",
            ).fetchall()
        except pyodbc.Error as exc:
            logger.warning(
                "注册视图 %s DM 展开失败（视图可能已失效），其基础对象不计入允许集：%s",
                view.view_name, exc,
            )
            continue
        for row in rows:
            if row[1]:
                allowed.add((str(row[0]).lower(), str(row[1]).lower()))
    return allowed


def _gate_binding_check(db: Session, ds_id: int, sql: str, params: List[Any]) -> None:
    """关⑤b DM 绑定级反查（D-QA4 治本；spike 实证 m10agent_ro 可执行 DM 函数）。

    sys.dm_exec_describe_first_result_set(@batch, NULL, 1) browse 模式：
    - error 行（语法错误/对象无效/未闭合引号）→ 40001 内联（与 ⑤a 双保险）
    - source_(schema,table) ⊆ 允许基对象集（全部 active 注册视图的 DM 展开并集），
      越集 → 40001「模板引用了未注册视图可达范围之外的对象」
    关键语义：DM 将视图透明展开为基础对象，比对口径为「基础对象可达集」——
    regex 关②拦「直引基础对象绕过视图」形态，本关拦「regex 漏抓」形态，两层互补。
    """
    ds = db.get(Datasource, ds_id)
    if ds is None or ds.tenant_id != 1:
        raise BizError(BizCode.NOT_FOUND, "数据源不存在", 404)
    declares = "; ".join(
        f"DECLARE @{decl.name} {_DECLARE_TYPE_MAP[decl.type]}" for decl in params
    )
    batch = f"{declares}; {sql}" if declares else sql
    engine = engine_registry.get_engine(ds)  # DpapiError 透传（调用方转 50000 运维文案）
    try:
        connection = engine.raw_connection()
    except (DBAPIError, pyodbc.Error) as exc:
        logger.warning("模板注册绑定反查目标库连接失败：ds=%s %s", ds.code, exc)
        raise BizError(
            BizCode.DS_UNREACHABLE, "数据源连接失败，请先在数据源页测试连通性", 504
        ) from exc
    try:
        cursor = connection.cursor()
        rows = cursor.execute(
            "SELECT source_schema, source_table, error_type, error_message "
            "FROM sys.dm_exec_describe_first_result_set(?, NULL, 1)",
            batch,
        ).fetchall()
        # error 行（error_type 非空）：语法/对象绑定错误 → 40001 内联
        errors = [row for row in rows if row[2] is not None]
        if errors:
            detail = str(errors[-1][3] or errors[-1][2])[:200]
            raise BizError(
                BizCode.PARAM_INVALID, f"模板 SQL 语法预检失败：{detail}", 400
            )
        sources = {
            (str(row[0]).lower(), str(row[1]).lower()) for row in rows if row[1]
        }
        if not sources:
            return  # 无源对象（如 SELECT 常量）：关② 已按过渡口径放行，绑定层一致
        allowed = _allowed_base_objects(cursor, db, ds_id)
        for schema, table in sorted(sources - allowed):
            raise BizError(
                BizCode.PARAM_INVALID,
                f"模板引用了未注册视图可达范围之外的对象：{schema}.{table}", 400,
            )
    finally:
        connection.close()


def validate_template_sql(db: Session, ds_id: int, sql_text: str, params: List[Any]) -> str:
    """注册五道关（D4-9 全量，注册事务内完成，不触碰执行管线）。

    全部通过返回规范化 sql_text（关①产出）；任一失败抛 BizError(40001, 内联明细)。
    """
    sql = _gate_text(sql_text)
    _gate_whitelist(db, ds_id, sql)
    _gate_placeholders(sql, params)
    _gate_params_schema(params)
    _gate_parseonly(db, ds_id, sql, params)
    _gate_binding_check(db, ds_id, sql, params)
    return sql


# ---------------------------------------------------------------------------
# 执行管线（D4-10）
# ---------------------------------------------------------------------------


def _rewrite_placeholders(sql: str) -> Tuple[str, List[str]]:
    """@name → pyodbc `?` 按出现序重写（同名多次出现按序重复取值）。

    掩码定位、原文回填（字面量内的 @ 被掩码隐藏，原样保留不参与占位）。
    返回 (重写后 SQL, 参数名出现序列表)。
    """
    masked = _mask_literals(sql)
    out: List[str] = []
    order: List[str] = []
    i = 0
    while i < len(sql):
        if masked[i] == "@":
            match = _PARAM_RE.match(masked, i)
            order.append(match.group(1))
            out.append("?")
            i = match.end()
        else:
            out.append(sql[i])
            i += 1
    return "".join(out), order


def _coerce_params(params: List[Any], values: Dict[str, Any], order: List[str]) -> List[Any]:
    """参数值按声明类型强校验（D4-10②）并按出现序展开为绑定值列表。

    int=StrictInt 语义（拒 bool/数字字符串强转）；decimal=Decimal 解析；
    date/datetime=ISO 8601 严格解析；string=≤4000 字符 + pattern 全匹配。
    """
    decl_map = {decl.name: decl for decl in params}
    bound: Dict[str, Any] = {}
    for decl in params:
        raw = values.get(decl.name)
        if raw is None:
            if decl.required:
                raise BizError(
                    BizCode.PARAM_INVALID, f"缺少必填参数：@{decl.name}", 400
                )
            bound[decl.name] = None
            continue
        if decl.type == "int":
            if isinstance(raw, bool) or not isinstance(raw, int):
                raise BizError(
                    BizCode.PARAM_INVALID, f"参数 @{decl.name} 类型不合：必须为整数", 400
                )
            bound[decl.name] = raw
        elif decl.type == "decimal":
            try:
                bound[decl.name] = Decimal(str(raw))
            except InvalidOperation:
                raise BizError(
                    BizCode.PARAM_INVALID, f"参数 @{decl.name} 类型不合：必须为数值", 400
                )
        elif decl.type == "date":
            try:
                parsed = date.fromisoformat(str(raw).strip())
            except ValueError:
                raise BizError(
                    BizCode.PARAM_INVALID,
                    f"参数 @{decl.name} 类型不合：必须为 ISO 日期（YYYY-MM-DD）", 400,
                )
            bound[decl.name] = parsed
        elif decl.type == "datetime":
            try:
                parsed_dt = datetime.fromisoformat(str(raw).strip().replace("Z", "+00:00"))
            except ValueError:
                raise BizError(
                    BizCode.PARAM_INVALID,
                    f"参数 @{decl.name} 类型不合：必须为 ISO 日期时间", 400,
                )
            bound[decl.name] = parsed_dt.replace(tzinfo=None)
        else:  # string
            text = str(raw)
            if len(text) > 4000:
                raise BizError(
                    BizCode.PARAM_INVALID, f"参数 @{decl.name} 长度超限（≤4000 字符）", 400
                )
            if decl.pattern is not None and not re.fullmatch(decl.pattern, text):
                raise BizError(
                    BizCode.PARAM_INVALID, f"参数 @{decl.name} 不符合格式要求", 400
                )
            bound[decl.name] = text
    return [bound[name] for name in order]


def _parse_params_decl(params_json: str) -> List[Any]:
    """params_json → 声明对象列表（SimpleNamespace 鸭子类型，与 schemas.ParamsDecl 同形）。"""
    try:
        raw_list = json.loads(params_json)
    except (json.JSONDecodeError, TypeError):
        raw_list = []
    if not isinstance(raw_list, list):
        raw_list = []
    decls: List[Any] = []
    for item in raw_list:
        if not isinstance(item, dict):
            continue
        decls.append(SimpleNamespace(
            name=item.get("name"),
            type=item.get("type"),
            required=bool(item.get("required", True)),
            pattern=item.get("pattern"),
        ))
    return decls


def _run_template_query(
    ds: Datasource, sql_text: str, bound_values: List[Any], target: str = ""
) -> Dict[str, Any]:
    """目标库执行模板查询（同步，线程内）。

    参数绑定 pyodbc `?` 占位（禁任何形式字符串拼接）→ fetchmany(101) 行数护栏
    → HYT00/HYT01 → _TemplateTimeoutError（attention cancel 杀 ERP 侧查询）。

    失败信息口径（GLM 大屏批次）：连接失败/驱动报错必须指名对象并给出驱动单行原因
    与失败语句（`?` 占位文本，零参数值），随 BizError.data 结构化回传——
    「模板查询失败，请稍后重试」这类无信息文案在企业场景不可接受。
    """
    engine = engine_registry.get_engine(ds)  # DpapiError 透传（调用方转 50000 运维文案）
    name = target or f"{ds.code} · SQL 模板"
    statement = _echo_stmt(sql_text)
    try:
        connection = engine.raw_connection()
    except (DBAPIError, pyodbc.Error) as exc:
        logger.warning("模板执行目标库连接失败：ds=%s %s", ds.code, exc)
        raise BizError(
            BizCode.DS_UNREACHABLE,
            f"数据源 {ds.code} 连接失败：{_connect_reason(exc)}",
            504,
            data={"target": name, "statement": statement},
        ) from exc
    started = time.monotonic()
    try:
        cursor = connection.cursor()
        try:
            cursor.execute(sql_text, *bound_values)
            column_names = [str(col[0]) for col in cursor.description]
            column_types = [getattr(col[1], "__name__", str(col[1])) for col in cursor.description]
            fetched = cursor.fetchmany(101)
        except pyodbc.Error as exc:
            state = str(exc.args[0]) if exc.args else ""
            if state.startswith("HYT0"):
                # HYT00/HYT01：pyodbc 已向服务端发 attention cancel（R2 spike 实证 kill 生效）
                raise _TemplateTimeoutError() from exc
            # 堆栈不透出（共享约定 5），但驱动单行原因是用户可执行的信息，必须回传
            logger.warning("模板执行查询失败：ds=%s %s", ds.code, exc)
            raise BizError(
                BizCode.INTERNAL_ERROR,
                f"{name} 查询失败：{_db_reason(exc)}",
                500,
                data={"target": name, "statement": statement},
            ) from exc
    finally:
        connection.close()
    latency_ms = int((time.monotonic() - started) * 1000)

    truncated = len(fetched) > 100
    kept = fetched[:100]
    columns = [
        {"name": name, "data_type": column_types[index]}
        for index, name in enumerate(column_names)
    ]
    rows = [[_cell(value) for value in tuple(row)] for row in kept]
    return {
        "columns": columns,
        "rows": rows,
        "row_count": len(rows),
        "truncated": truncated,
        "latency_ms": latency_ms,
    }


class _TemplateTimeoutError(Exception):
    """内部信号：pyodbc HYT00/HYT01 语句超时（→ 50401）。"""


async def execute_template(
    db: Session, ds_id: int, template_id: int, params: Dict[str, Any],
    scope_ctx: Optional[Dict[str, Any]] = None,
    scope_sink: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """模板执行公共核心（D4-10 全量 + M4-4 执行期活性复核，**不含审计**）。

    消费方：tool_service.run_template（自行落 tool.invoke 审计）、
    template_service.test_template（自行落 template.test 审计）。
    错误以 BizError 抛出（40401/42901/40001/50401/50402/50000），由调用方按场景映射。
    返回与 query_view 公共核心同形 {columns,rows,row_count,latency_ms,truncated}。

    M4-4 执行期活性复核（架构师 V1.1 §2A 定稿）：执行前用与注册期**同一 tokenizer**
    重提取模板 SQL 的表源标识符（确定性结果），逐个复核仍 ∈ 该数据源 active 注册
    视图（应用库一次查询，**不打 ERP、不重跑 DM describe**）；任一失效（视图已被
    注销/删除）→ 40001「模板引用的视图已被注销」**不执行**（零执行旁证可复验）。

    行级过滤注入（迭代 10 / T15，R10-22，§8 全平台唯一注入点）：M4-4 复核之后、
    _rewrite_placeholders 之前，scope_ctx 非 None（用户在该数据源有绑定）时——
    取 referenced 视图 ∩ 登记映射（一次查询）→ 调 row_filter.build_scoped_sql 改写
    执行期内存副本（落库 sql_text 永不被改写）→ 合成 decls 并入 _coerce_params 输入
    → 后续管线零变化（行数护栏/熔断/审计照旧）。scope_ctx=None 等价未绑定，
    向后兼容签名，既有调用方零改动；未登记视图零改写（行为回归不变）。
    """
    template = db.get(SqlTemplate, template_id)
    if template is None or template.datasource_id != ds_id:
        raise BizError(
            BizCode.NOT_FOUND,
            f"SQL 模板 id={template_id} 不存在（数据源 id={ds_id} 下未注册该模板）",
            404,
            data={"target": f"datasource_id={ds_id} · template_id={template_id}"},
        )
    ds = db.get(Datasource, ds_id)
    if ds is None or ds.tenant_id != 1:
        raise BizError(
            BizCode.NOT_FOUND,
            f"数据源 id={ds_id} 不存在",
            404,
            data={"target": f"datasource_id={ds_id}"},
        )
    target = f"{ds.code} · 模板 {template.code}"

    # M4-4 执行期活性复核：注册期信任快照不可信——视图可能在注册后被注销
    referenced = _referenced_view_names(template.sql_text)
    if referenced:
        active = {
            str(v.view_name).lower()
            for v in db.query(DatasourceView.view_name)
            .filter(DatasourceView.datasource_id == ds_id, DatasourceView.status == "active")
            .all()
        }
        stale = sorted(referenced - active)
        if stale:
            logger.warning(
                "M4-4 执行期拦截：模板 %s 引用的视图已注销 %s（ds=%s，未执行）",
                template.code, stale, ds.code,
            )
            raise BizError(
                BizCode.PARAM_INVALID,
                f"{target} 引用的视图已被注销，未执行："
                f"{stale[0]}（共 {len(stale)} 个失效视图，请重新注册视图或修订模板）",
                400,
                data={"target": target, "statement": _echo_stmt(template.sql_text)},
            )

    # 行级过滤注入（§8：M4-4 活性复核后、_rewrite_placeholders 前，全平台唯一注入点）
    sql_text = template.sql_text
    decls = _parse_params_decl(template.params_json)
    exec_params = params
    if scope_ctx is not None and referenced:
        from app.services import data_scope_service, row_filter

        mappings = data_scope_service.registered_scope_mappings(db, ds_id)
        hit_mappings = {name: mappings[name] for name in referenced if name in mappings}
        if hit_mappings:
            scoped = row_filter.build_scoped_sql(sql_text, hit_mappings, scope_ctx)
            if scoped.views:
                if scope_sink is not None:
                    scope_sink.extend(scoped.views)
                sql_text = scoped.sql
                decls = decls + [
                    SimpleNamespace(
                        name=d["name"], type=d["type"], required=d["required"], pattern=None
                    )
                    for d in scoped.decls
                ]
                exec_params = {**params, **scoped.values}

    # 参数强校验 + @name→? 绑定重写（禁字符串拼接，红线）
    rewritten_sql, order = _rewrite_placeholders(sql_text)
    bound_values = _coerce_params(decls, exec_params, order)

    if not preview_gate.try_acquire():
        # 与 preview/query_view 同一 ERP 压力闸门（非阻塞，第 4 个直接拒）
        raise BizError(BizCode.RATE_LIMITED, "查询太频繁了，休息一下再试", 429)
    try:
        try:
            return await asyncio.to_thread(
                _run_template_query, ds, rewritten_sql, bound_values, target
            )
        except _TemplateTimeoutError:
            raise BizError(
                BizCode.PREVIEW_TIMEOUT,
                f"{target} 查询超过 {settings.ds_preview_timeout_seconds} 秒已自动中止，"
                "请缩小查询条件或改用更窄的视图后重试",
                504,
                data={"target": target, "statement": _echo_stmt(rewritten_sql)},
            ) from None
        except DpapiError as exc:
            logger.error("数据源 %s 凭据解密失败（须以 NSSM 服务同账户重置凭据）：%s", ds.code, exc)
            raise BizError(
                BizCode.INTERNAL_ERROR,
                f"数据源 {ds.code} 凭据解密失败，请联系管理员重置凭据",
                500,
                data={"target": target},
            ) from exc
    finally:
        preview_gate.release()
