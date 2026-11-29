"""行级过滤注入改写器（纯函数，迭代 10 / T15，R10-22，D10-14/D10-15，§8.3 契约基准）。

定位：执行期内存副本改写，落库 sql_text 永不被改写；全平台唯一消费方=
template_executor.execute_template（N8 单点收口，行级过滤四铁律①）。

改写规则：
- FROM 项首标识符（含逗号表源列表逐项、项内 JOIN/APPLY 目标）命中登记视图 →
  原位替换为 ``(SELECT * FROM dbo.v_x WHERE [列] IN (@__rls_{i}_0,…)) AS [别名]``，
  别名沿用原文（无别名则沿用视图末段名）；条件注入在视图引用级（聚合之前，
  明细与聚合同效，铁律②）；WHERE/GROUP/ORDER/HAVING 原文零触碰
- 嵌套子查询每层独立扫描（内层 FROM 逐层命中）；子查询项括号与外层别名原文保留；
  CTE 名集合豁免
- 未登记视图零改写（行为回归不变）；未绑定类型零改写（向后兼容）

fail-closed 三分支（D10-14，铁律③，永不放全量）：
1. 登记视图被三段式列引用（``dbo.v_x.`` 出现在模板掩码文本任意位置）→ BizError 40001
   （登记期 view_service 已拦存量模板，本分支为执行期兜底双保险）
2. 绑定类型在登记映射中无对应列（范围列 ∉ 视图 columns_json 的事后状态）→ BizError 40001
3. 绑定值集为空 → 注入 ``WHERE 1=0`` 零行（不放全量）

tokenizer 复用 template_executor 既有实现（import 复用不复制，两期口径零漂移）；
字面量掩码等长映射，替换区间以掩码文本定位、原文文本回填——字面量内形似
``FROM dbo.v_x`` 的文本不参与定位，零误伤（§8.3 验收断言基准第 12 用例）。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from app.core.errors import BizCode, BizError
from app.services.template_executor import (
    _CTE_RE,
    _NAME_PART,
    _iter_from_lists,
    _mask_literals,
    _normalize_identifier,
    _split_top_level_commas,
)

__all__ = ["ScopedSqlResult", "build_scoped_sql"]

# 表源列表终止子句（与 template_executor._TABLE_SOURCE_END_RE 同口径）
_END_KEYWORD_RE = re.compile(
    r"\b(?:WHERE|GROUP|ORDER|HAVING|UNION|EXCEPT|INTERSECT|OPTION|FOR)\b", re.IGNORECASE
)
_FROM_RE = re.compile(r"\bFROM\b", re.IGNORECASE)
_JOIN_RE = re.compile(r"\bJOIN\s*", re.IGNORECASE)
_APPLY_TARGET_RE = re.compile(r"\b(?:CROSS|OUTER)\s+APPLY\s*", re.IGNORECASE)
_LEADING_IDENT_RE = re.compile(rf"^\s*({_NAME_PART}(?:\s*\.\s*{_NAME_PART})?)")
# 别名提取：AS 显式 / 隐式（下一词非保留关键字）
_ALIAS_AS_RE = re.compile(rf"^\s*AS\s+({_NAME_PART})", re.IGNORECASE)
_ALIAS_BARE_RE = re.compile(rf"^\s+({_NAME_PART})")
# 隐式别名排除词（这些词出现后标识符无别名）
_ALIAS_STOP_WORDS = {
    "on", "where", "group", "order", "having", "union", "except", "intersect",
    "join", "inner", "left", "right", "full", "cross", "outer", "apply",
    "option", "for", "as",
}


@dataclass
class ScopedSqlResult:
    """build_scoped_sql 返回：改写后 SQL + 合成参数声明 + 合成参数值 + 实际注入视图。"""

    sql: str
    decls: List[Dict[str, Any]] = field(default_factory=list)
    values: Dict[str, Any] = field(default_factory=dict)
    views: List[str] = field(default_factory=list)


def _find_from_list_end(masked: str, start: int) -> int:
    """FROM 关键字之后表源列表的终点（掩码文本扫描；遇顶层终止子句/配对外层闭括号止）。

    掩码等长映射：字面量已被抹为空白，其中括号/逗号/关键字不扰动定位；
    bracket 内括号不扰动深度计数（与 template_executor._iter_from_lists 同口径）。
    """
    i = start
    depth = 0
    in_bracket = False
    length = len(masked)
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
        elif depth == 0 and _END_KEYWORD_RE.match(masked, i):
            break
        i += 1
    return i


def _split_item_spans(list_text: str, base: int) -> List[Tuple[int, int]]:
    """顶层逗号切分（复用 _split_top_level_commas 判定口径）并给出原文绝对区间。"""
    spans: List[Tuple[int, int]] = []
    cursor = 0
    for piece in _split_top_level_commas(list_text):
        start = cursor
        end = cursor + len(piece)
        # 剥离首尾空白，区间为内容区间
        stripped = piece.strip()
        if stripped:
            lead = len(piece) - len(piece.lstrip())
            spans.append((base + start + lead, base + start + lead + len(stripped)))
        cursor = end + 1  # +1 跳过逗号
    return spans


def _parse_alias(rest: str) -> Optional[Tuple[str, int]]:
    """从标识符后的剩余文本提取别名。返回 (别名原文, 消耗字符数) 或 None。

    AS 显式 / 隐式（下一词非保留关键字）；消耗长度含前导空白与 AS 关键字，
    供替换区间一并覆盖（防原别名残留导致重复）。
    """
    match = _ALIAS_AS_RE.match(rest)
    if match:
        return match.group(1), match.end()
    match = _ALIAS_BARE_RE.match(rest)
    if match:
        word = match.group(1).strip("[]").lower()
        if word not in _ALIAS_STOP_WORDS:
            return match.group(1), match.end()
    return None


class _Rewriter:
    """单次 build_scoped_sql 调用的改写状态（区间替换 + 合成参数收集）。"""

    def __init__(self, view_mappings: Dict[str, Dict[str, str]], scope: Dict[str, Any]):
        self.mappings = view_mappings
        self.scope = scope
        self.replacements: List[Tuple[int, int, str]] = []
        self.decls: List[Dict[str, Any]] = []
        self.values: Dict[str, Any] = {}
        self.views: List[str] = []
        self._counter = 0

    def rewrite_view_reference(
        self, name_raw: str, normalized: str, alias: Optional[str]
    ) -> str:
        """构造登记视图引用的替换文本（含 fail-closed 第 2/3 分支）。"""
        mapping = self.mappings[normalized]
        conditions: List[str] = []
        for scope_type in ("stock", "dept"):
            values = self.scope.get(scope_type)
            if values is None:
                continue  # 该类型未绑定 → 零改写维度
            column = mapping.get(scope_type)
            if column is None:
                # fail-closed ②：绑定类型在登记映射中无对应列
                raise BizError(
                    BizCode.PARAM_INVALID,
                    f"视图 {normalized} 未登记 {scope_type} 范围列，无法应用数据范围过滤", 400,
                )
            if not values:
                # fail-closed ③：空值集 → 1=0 零行（不放全量）
                conditions.append("1=0")
                continue
            placeholders: List[str] = []
            for value in values:
                param_name = f"__rls_{self._counter}_{len(placeholders)}"
                placeholders.append(f"@{param_name}")
                self.decls.append({"name": param_name, "type": "string", "required": True})
                self.values[param_name] = str(value)
            self._counter += 1
            conditions.append(f"[{column}] IN ({','.join(placeholders)})")
        if not conditions:
            return name_raw  # 绑定维度均未命中（防御：正常路径不达）
        if normalized not in self.views:
            self.views.append(normalized)
        where_text = " AND ".join(conditions)
        if alias:
            alias_text = alias
        else:  # 无别名沿用视图末段名（bracket 包裹，中文/保留字安全）
            alias_text = f"[{name_raw.split('.')[-1].strip().strip('[]')}]"
        return f"(SELECT * FROM {name_raw} WHERE {where_text}) AS {alias_text}"

    def collect_from_item(self, masked: str, item_start: int, item_end: int) -> None:
        """单个表源项：首标识符 / 项内 JOIN·APPLY 目标定位改写。

        全部定位在掩码文本上进行（字面量内 JOIN/标识符字样零误伤）；
        标识符非字面量字符，掩码文本与原文逐字一致，可直接用于替换文本构造。
        子查询项（'(' 起始）跳过——其内层 FROM 由全文本独立扫描覆盖（嵌套逐层生效），
        区间互不重叠（替换倒序回填的前提）。
        """
        item = masked[item_start:item_end]
        if item.startswith("("):
            return  # 子查询项：内层 FROM 独立扫描覆盖
        # 首标识符形态
        leading = _LEADING_IDENT_RE.match(item)
        if leading:
            name_raw = leading.group(1)
            normalized = _normalize_identifier(name_raw)
            if normalized in self.mappings:
                ident_end = leading.end(1)
                parsed_alias = _parse_alias(item[ident_end:])
                alias = parsed_alias[0] if parsed_alias else None
                span_end = ident_end + (parsed_alias[1] if parsed_alias else 0)
                new_ref = self.rewrite_view_reference(name_raw, normalized, alias)
                self.replacements.append((item_start, item_start + span_end, new_ref))
        # 项内 JOIN / APPLY 目标（JOIN 混合场景按视图粒度生效，§8.3-5；
        # APPLY 子查询形态其内层 FROM 由独立扫描覆盖，此处管直接标识符形态）
        for target_match in list(_JOIN_RE.finditer(item)) + list(
            _APPLY_TARGET_RE.finditer(item)
        ):
            rest_start = target_match.end()
            rest = item[rest_start:]
            if rest.lstrip().startswith("("):
                continue  # 子查询目标：内层 FROM 独立扫描覆盖
            ident = _LEADING_IDENT_RE.match(rest)
            if not ident:
                continue
            name_raw = ident.group(1)
            normalized = _normalize_identifier(name_raw)
            if normalized not in self.mappings:
                continue
            ident_end = ident.end(1)
            parsed_alias = _parse_alias(rest[ident_end:])
            alias = parsed_alias[0] if parsed_alias else None
            span_len = (ident_end - ident.start(1)) + (parsed_alias[1] if parsed_alias else 0)
            new_ref = self.rewrite_view_reference(name_raw, normalized, alias)
            abs_start = item_start + rest_start + ident.start(1)
            self.replacements.append((abs_start, abs_start + span_len, new_ref))


def build_scoped_sql(
    sql_text: str,
    view_mappings: Dict[str, Dict[str, str]],
    scope: Optional[Dict[str, Any]],
) -> ScopedSqlResult:
    """行级过滤注入改写（纯函数，零数据库依赖）。

    参数：
        sql_text: 模板原文（执行期内存副本，落库文本不触碰）
        view_mappings: 登记映射 {规范化视图名: {"stock": 列名, "dept": 列名}}（键已小写规范化）
        scope: 用户范围 {"stock": [...], "dept": [...]}；None=未绑定（零改写零开销）

    返回 ScopedSqlResult（改写后 SQL + 合成参数声明 + 合成参数值 + 实际注入视图列表）。
    fail-closed 第①分支（三段式引用登记视图）抛 BizError 40001。
    """
    if scope is None or not view_mappings:
        return ScopedSqlResult(sql=sql_text)

    masked = _mask_literals(sql_text)
    cte_names = {_normalize_identifier(m.group(1)) for m in _CTE_RE.finditer(masked)}
    # 生效映射：仅「模板实际引用的登记视图」参与（剔除 CTE 名遮蔽）
    active_mappings = {
        name: mapping
        for name, mapping in view_mappings.items()
        if name not in cte_names
    }
    if not active_mappings:
        return ScopedSqlResult(sql=sql_text)

    # fail-closed ①：登记视图被三段式列引用（dbo.v_x.）→ 拒绝执行
    for name in sorted(active_mappings):
        if re.search(re.escape(name.lower()) + r"\s*\.", masked.lower()):
            raise BizError(
                BizCode.PARAM_INVALID,
                f"模板以三段式列引用登记视图 {name}，与数据范围过滤冲突", 400,
            )

    rewriter = _Rewriter(active_mappings, scope)
    for from_match in _FROM_RE.finditer(masked):
        list_start = from_match.end()
        list_end = _find_from_list_end(masked, list_start)
        if list_end <= list_start:
            continue
        list_text = masked[list_start:list_end]
        for item_start, item_end in _split_item_spans(list_text, list_start):
            rewriter.collect_from_item(masked, item_start, item_end)

    if not rewriter.replacements:
        return ScopedSqlResult(sql=sql_text)

    # 区间替换（倒序回填，区间互不重叠——每项/每 JOIN 目标至多一处）
    out = sql_text
    for start, end, text in sorted(rewriter.replacements, key=lambda r: r[0], reverse=True):
        out = out[:start] + text + out[end:]
    return ScopedSqlResult(
        sql=out,
        decls=rewriter.decls,
        values=rewriter.values,
        views=rewriter.views,
    )
