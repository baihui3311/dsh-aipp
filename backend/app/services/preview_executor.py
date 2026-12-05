"""数据预览执行器（迭代 3 / D3-5 四道防线 + D3-6 护栏；迭代 4 / D4-4 公共核心抽取）。

执行管线（契约 §7.3 preview）：
  全局并发闸门非阻塞获取（满 → 42901 不排队）
  → asyncio.to_thread 卸载（pyodbc 同步调用不阻塞事件循环）
  → ① 注册表白名单：view 必须存在于 datasource_view 且 status='active'（40401）
  → ② 库内核验：OBJECTPROPERTY(OBJECT_ID(?), 'IsView')=1（防 DBA 删视图重建同名表，40401）
  → ③ 行数强制：SELECT TOP (?) * FROM [schema].[view]，n=min(limit,100)，
       limit>100 按 100 执行且 truncated=true（非报错）
  → ④ 15s 熔断：pyodbc conn.timeout=15（engine connect 事件注入，D3-3），
       超时 HYT00/HYT01 → 50401；pyodbc 超时即发 attention cancel，
       ERP 侧查询被真实 kill（R2 spike 实证：logs/t03_spike3.log，dm_exec_requests 0 残留）

迭代 4 / D4-4 重构：``execute_view_query`` 为**公共核心**（四道防线全量，不含审计），
query_view 工具（tool_service）直接消费并自行落 tool.invoke 审计（R4-10）；
既有 ``preview()`` = 公共核心 + datasource.preview 审计薄壳，行为零变化
（审计口径原样：ok/timeout 两分支落行，其余失败分支不落——迭代 3 语义保持）。

只读会话：engine connect 事件已注入 READ UNCOMMITTED（D3-5，与 ERP 报表 NOLOCK 惯例一致）。
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from datetime import date, datetime
from datetime import time as dtime
from decimal import Decimal
from typing import Any, Dict, List, Optional

import pyodbc
from sqlalchemy import select
from sqlalchemy import text as sa_text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.dpapi import DpapiError
from app.core.errors import BizCode, BizError
from app.models.datasource import Datasource, DatasourceView
from app.schemas.common import iso_z
from app.schemas.datasource import API_PATH_PATTERN
from app.services.audit_service import write_audit
from app.services.datasource_engine import engine_registry
from app.services.redact import redact_secrets
from app.services.view_service import _parse_columns

logger = logging.getLogger(__name__)


class _PreviewTimeoutError(Exception):
    """内部信号：pyodbc HYT00/HYT01 语句超时（→ 50401）。"""


class _GlobalPreviewGate:
    """预览全局并发闸门（D3-6：Semaphore(3) 非阻塞获取语义，第 4 个直接 42901 不排队）。

    asyncio.Semaphore 没有非阻塞 acquire；而 try_acquire/release 内部无 await，
    在单事件循环（NSSM 单 worker）内天然原子，计数器实现与 Semaphore 非阻塞语义等价。
    抉择依据：排队会占住 HTTP 连接与线程且放大 ERP 压力峰，拒绝重试语义更清晰。
    """

    def __init__(self, limit: int) -> None:
        self._limit = limit
        self._inflight = 0

    def try_acquire(self) -> bool:
        if self._inflight >= self._limit:
            return False
        self._inflight += 1
        return True

    def release(self) -> None:
        self._inflight = max(0, self._inflight - 1)


# 模块级单例（进程内真值源；阈值 settings.ds_preview_global_concurrency=3）
preview_gate = _GlobalPreviewGate(settings.ds_preview_global_concurrency)


# ---------------------------------------------------------------------------
# 结果序列化（datetime ISO 8601 UTC；NULL 原样；契约 §7.3）
# ---------------------------------------------------------------------------


def _cell(value: Any) -> Any:
    """单值序列化：None 原样；datetime→ISO Z；date/time→ISO；Decimal→float；bytes→hex；其余 str。"""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, datetime):
        return iso_z(value)
    if isinstance(value, (date, dtime)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (bytes, bytearray)):
        return "0x" + bytes(value).hex()
    return str(value)


# ---------------------------------------------------------------------------
# 同步执行段（to_thread 卸载目标）
# ---------------------------------------------------------------------------


def _run_preview(
    ds: Datasource, view: DatasourceView, top_n: int, detect_overflow: bool = False,
    offset: int = 0,
) -> Dict[str, Any]:
    """在目标库执行预览查询（同步，线程内）。

    防线②库内 IsView 复核 → 防线③ TOP (?) 强制行数；超时抛 _PreviewTimeoutError。

    detect_overflow=True（工具路径 D-BE-01）：按 TOP (n+1) 取数做**数据驱动溢出
    检测**——取到第 n+1 行说明结果集超过返回行数，裁剪回 n 行并置 overflow=True；
    False（preview 路径）：TOP (n) 原样，truncated 语义维持迭代 3 请求驱动口径
    （limit>100 → true），行为零变化。

    offset>0（2026-09-11 数据自愈翻页）：改走 OFFSET/FETCH 续查（SQL Server
    2012+，2016 实测通过）；ORDER BY (SELECT NULL) 为无序翻页，用于「数据不全面
    时继续查询」场景补齐查看，不保证跨页全局序。溢出检测语义不变。

    多类型（2026-09-23）：api → _run_api_query（httpx 拉数）；mysql/postgresql →
    _run_sql_query（LIMIT/OFFSET 通用方言）；mssql 保持本函数原管线零变化。
    """
    if ds.type == "api":
        return _run_api_query(ds, view.view_name, top_n, detect_overflow, offset)
    if ds.type in ("mysql", "postgresql"):
        return _run_sql_query(ds, view.view_name, top_n, detect_overflow, offset, kind="view")
    engine = engine_registry.get_engine(ds)  # DpapiError 透传（调用方转 50000 运维文案）
    # 标识符已过两段式正则白名单（注册时），方括号引用双保险（共享约定 21）
    quoted = _quoted_ident(view.view_name, ds.type)
    target = f"{ds.code} · {view.view_name}"
    try:
        connection = engine.connect()
    except (DBAPIError, pyodbc.Error) as exc:
        # 连接类失败（错密码/错端口/库不可达）→ 50402（D-QA-01 同口径；原始错误仅进日志）
        orig = getattr(exc, "orig", exc)
        state = str(orig.args[0]) if getattr(orig, "args", None) else ""
        logger.warning("预览目标库连接失败：ds=%s state=%s %s", ds.code, state, exc)
        raise BizError(
            BizCode.DS_UNREACHABLE,
            f"数据源 {ds.code} 连接失败：{_connect_reason(exc)}",
            504,
            data={"target": target, "statement": _select_stmt(view.view_name, top_n, offset)},
        ) from exc
    started = time.monotonic()
    with connection as conn:
        is_view = conn.execute(
            sa_text("SELECT OBJECTPROPERTY(OBJECT_ID(:vn), 'IsView')"), {"vn": view.view_name}
        ).scalar()
        if is_view != 1:
            raise BizError(
                BizCode.NOT_FOUND,
                f"视图 {target} 在目标库中不存在或已不是视图（可能被重命名/删除，"
                "或当前登录账号无权限可见）",
                404,
                data={"target": target, "statement": _select_stmt(view.view_name, top_n, offset)},
            )
        # 工具路径溢出检测：TOP (n+1)（多取 1 行判定「还有更多」）；preview 路径 TOP (n) 原样
        fetch_n = top_n + 1 if detect_overflow else top_n
        try:
            if offset > 0:
                result = conn.execute(
                    sa_text(
                        f"SELECT * FROM {quoted} ORDER BY (SELECT NULL) "
                        "OFFSET :off ROWS FETCH NEXT :n ROWS ONLY"
                    ),
                    {"off": offset, "n": fetch_n},
                )
            else:
                result = conn.execute(sa_text(f"SELECT TOP (:n) * FROM {quoted}"), {"n": fetch_n})
            column_names = [str(name) for name in result.keys()]
            raw_rows = result.fetchall()
        except DBAPIError as exc:
            # SQLAlchemy 将 pyodbc 异常包装为 DBAPIError，SQLSTATE 在 orig.args[0]
            orig = getattr(exc, "orig", None)
            state = str(orig.args[0]) if orig is not None and getattr(orig, "args", None) else ""
            if state.startswith("HYT0"):
                # HYT00/HYT01：pyodbc 已向服务端发 attention cancel（R2 spike 实证 kill 生效）
                raise _PreviewTimeoutError() from exc
            # 堆栈不外透，但驱动单行原因必须外透（企业场景「预览查询失败，请稍后重试」不可接受）
            logger.warning("预览查询失败：ds=%s view=%s %s", ds.code, view.view_name, exc)
            raise BizError(
                BizCode.INTERNAL_ERROR,
                f"视图 {target} 查询失败：{_db_reason(exc)}",
                500,
                data={"target": target, "statement": _select_stmt(view.view_name, fetch_n, offset)},
            ) from exc
        except pyodbc.Error as exc:  # 兜底：未经 SQLAlchemy 包装的直连异常
            state = str(exc.args[0]) if exc.args else ""
            if state.startswith("HYT0"):
                raise _PreviewTimeoutError() from exc
            logger.warning("预览查询失败：ds=%s view=%s %s", ds.code, view.view_name, exc)
            raise BizError(
                BizCode.INTERNAL_ERROR,
                f"视图 {target} 查询失败：{_db_reason(exc)}",
                500,
                data={"target": target, "statement": _select_stmt(view.view_name, fetch_n, offset)},
            ) from exc
    latency_ms = int((time.monotonic() - started) * 1000)

    # 数据驱动溢出判定（D-BE-01）：取到第 n+1 行 → 裁剪回 n 行且 overflow=True
    overflow = detect_overflow and len(raw_rows) > top_n
    if overflow:
        raw_rows = raw_rows[:top_n]

    # data_type 取自注册快照（name 匹配，无快照/新列降级 unknown，不额外打库）
    snapshot = {c.get("name"): c.get("data_type", "unknown") for c in (_parse_columns(view.columns_json) or [])}
    columns = [
        {"name": name, "data_type": str(snapshot.get(name) or "unknown")}
        for name in column_names
    ]
    rows: List[List[Any]] = [[_cell(value) for value in tuple(row)] for row in raw_rows]
    return {
        "columns": columns,
        "rows": rows,
        "row_count": len(rows),
        "latency_ms": latency_ms,
        "overflow": overflow,
    }


# ---------------------------------------------------------------------------
# 审计（七要素，不含凭据不含行内容）
# ---------------------------------------------------------------------------


def _audit_preview(
    db: Session,
    *,
    ds: Datasource,
    view_name: str,
    limit: int,
    row_count: int,
    truncated: bool,
    latency_ms: int,
    result: str,
    operator_id: int,
    operator: str,
    ip: str,
) -> None:
    write_audit(
        db,
        action="datasource.preview",
        user_id=operator_id,
        target=f"datasource:{ds.code}",
        detail={
            "ds_id": ds.id,
            "view_name": view_name,
            "limit": limit,
            "row_count": row_count,
            "truncated": truncated,
            "latency_ms": latency_ms,
            "result": result,
            "operator": operator,
        },
        ip=ip,
    )


# ---------------------------------------------------------------------------
# 入口（async）：execute_view_query 公共核心（D4-4）+ preview 审计薄壳
# ---------------------------------------------------------------------------


def _resolve_ds_view(db: Session, ds_id: int, vid: int) -> tuple:
    """防线①注册表白名单：ds 存在且 tenant=1、view 属于该 ds 且 active，否则 40401。"""
    ds = db.get(Datasource, ds_id)
    if ds is None or ds.tenant_id != 1:
        raise BizError(BizCode.NOT_FOUND, f"数据源 id={ds_id} 不存在", 404)
    view = db.get(DatasourceView, vid)
    if view is None:
        raise BizError(
            BizCode.NOT_FOUND,
            f"注册视图 id={vid} 不存在（可先用 list_views 查看当前可用视图清单）",
            404,
            data={"target": f"{ds.code} · view_id={vid}"},
        )
    if view.datasource_id != ds_id or view.status != "active":
        reasons = []
        if view.status != "active":
            reasons.append("已停用")
        if view.datasource_id != ds_id:
            reasons.append(f"不属于数据源 {ds.code}")
        raise BizError(
            BizCode.NOT_FOUND,
            f"注册视图 {view.view_name}（id={vid}）{'、'.join(reasons)}，无法查询",
            404,
            data={"target": f"{ds.code} · {view.view_name}"},
        )
    return ds, view


async def execute_view_query(
    db: Session, ds_id: int, vid: int, limit: int, for_tool: bool = False, offset: int = 0
) -> Dict[str, Any]:
    """视图查询公共核心（D4-4）：并发闸门 → 四道防线 → 序列化结果。**不含审计**。

    消费方：preview()（薄壳补 datasource.preview 审计）、tool_service.query_view
    （自行落 tool.invoke 审计，R4-10）。错误以 BizError 抛出（40401/42901/50401/
    50402/50000），由调用方按场景映射（HTTP 信封或工具结构化回填）。

    truncated 语义（D-BE-01 修复后口径）：
    - for_tool=False（preview 路径）：请求驱动，limit>100 → true（迭代 3 口径零变化）
    - for_tool=True（query_view 工具路径）：数据驱动——limit>100，或结果集超过
      返回行数（TOP (n+1) 溢出检测命中）→ true。5000 行视图 limit=20 也应
      truncated=true（artifact 截断黄条与 LLM 摘要截断语义据此触发）。

    返回 {columns, rows, row_count, latency_ms, truncated}。
    """
    if not preview_gate.try_acquire():
        # 非阻塞获取，第 4 个直接拒（D3-6）
        raise BizError(BizCode.RATE_LIMITED, "查询太频繁了，休息一下再试", 429)
    try:
        ds, view = _resolve_ds_view(db, ds_id, vid)

        # 防线③行数强制：>100 按 100 执行且 truncated=true（非报错）
        top_n = min(limit, settings.ds_preview_max_rows)

        try:
            data = await asyncio.to_thread(_run_preview, ds, view, top_n, for_tool, offset)
        except _PreviewTimeoutError:
            stmt = (
                _api_stmt(ds, view.view_name, top_n, offset)
                if ds.type == "api"
                else _select_stmt(view.view_name, top_n, offset, ds.type)
            )
            raise BizError(
                BizCode.PREVIEW_TIMEOUT,
                f"视图 {ds.code} · {view.view_name} 查询超过 {settings.ds_preview_timeout_seconds} 秒"
                "已自动中止，请减小 limit 或用 offset 分页后重试",
                504,
                data={"target": f"{ds.code} · {view.view_name}", "statement": stmt},
            ) from None
        except DpapiError as exc:
            logger.error("数据源 %s 凭据解密失败（须以 NSSM 服务同账户重置凭据）：%s", ds.code, exc)
            raise BizError(
                BizCode.INTERNAL_ERROR,
                f"数据源 {ds.code} 凭据解密失败，请联系管理员重置凭据",
                500,
                data={"target": f"{ds.code} · {view.view_name}"},
            ) from exc

        overflow = bool(data.pop("overflow", False))
        data["truncated"] = limit > settings.ds_preview_max_rows or (for_tool and overflow)
        return data
    finally:
        preview_gate.release()


# ---------------------------------------------------------------------------
# 表直查（2026-09-10：免注册视图直接读表；四道防线同管线，白名单换库内实名）
# ---------------------------------------------------------------------------


def _resolve_ds(db: Session, ds_id: int) -> Datasource:
    ds = db.get(Datasource, ds_id)
    if ds is None or ds.tenant_id != 1:
        raise BizError(BizCode.NOT_FOUND, "数据源不存在", 404)
    return ds


def _validate_table_name(table: str) -> str:
    """两段式/单段标识符正则白名单（注册视图同宽），拒绝引号/分号等注入面。"""
    stripped = (table or "").strip() if isinstance(table, str) else ""
    if not isinstance(table, str) or not re.fullmatch(
        r"[A-Za-z_][\w]{0,127}(\.[A-Za-z_][\w]{0,127}){0,2}", stripped
    ):
        shown = " ".join(stripped.split())[:120] or "（空）"
        raise BizError(
            BizCode.PARAM_INVALID,
            f"表名格式不合法：{shown}"
            "（仅允许字母/下划线开头的标识符，可含 schema 前缀，不得含引号、分号、空格）",
            400,
            data={"target": shown},
        )
    return table.strip()


def _quoted_ident(table: str, ds_type: str) -> str:
    """标识符引用（对象名已过白名单或注册快照，双保险）：mssql []，mysql ``，pg/sqlite ""。"""
    parts = table.split(".")
    if ds_type == "mysql":
        return ".".join(f"`{p}`" for p in parts)
    if ds_type in ("postgresql", "sqlite"):
        return ".".join(f'"{p}"' for p in parts)
    return ".".join(f"[{p}]" for p in parts)


def _default_schema(ds: Datasource) -> str:
    """单段名默认 schema：mysql=库名，postgresql=public。"""
    return ds.database_name if ds.type == "mysql" else "public"


def _select_stmt(table: str, top_n: int, offset: int = 0, ds_type: str = "mssql") -> str:
    """表/视图直读实际执行语句的可回显文本（对象名已过白名单或注册快照，
    仅含库内对象名与行数常量，无凭据）——失败时随错误结构化回传「哪条语句失败」。"""
    quoted = _quoted_ident(table, ds_type)
    n = max(1, int(top_n))
    if ds_type in ("mysql", "postgresql", "sqlite"):
        return f"SELECT * FROM {quoted} LIMIT {n} OFFSET {max(0, int(offset))}"
    if offset > 0:
        return (
            f"SELECT * FROM {quoted} ORDER BY (SELECT NULL) "
            f"OFFSET {int(offset)} ROWS FETCH NEXT {n} ROWS ONLY"
        )
    return f"SELECT TOP ({n}) * FROM {quoted}"


_DRIVER_TOKEN_RE = re.compile(
    r"\[[^\]]{0,80}\]"                                  # [42S02] [Microsoft] [ODBC Driver 18 …] [SQL Server]
    r"|\(\s*(?:[A-Za-z]\w{3,20}|\d{3,6})\s*\)"          # (SQLExecDirectW) (SQLDriverConnect) (208)
)
_NATIVE_NUM_RE = re.compile(r"\((\d{3,6})\)")


def _db_reason(exc: Exception) -> str:
    """驱动异常 → 一行可执行的具体原因（≤200 字符，已脱敏感）。

    共享约定 5 禁的是堆栈与原始报文透出（D-QA-01 红线：连接类原始错误含实例信息
    与 18456 等原生码），但「表数据查询失败，请稍后重试」这类无信息文案在企业
    场景同样不可接受。折中口径：剥掉 ODBC/驱动包装令牌后保留 SQL Server 错误正文
    （对象名/列名/权限这类用户可自助修正的信息），错误号与状态码单独附在末尾。
    """
    orig = getattr(exc, "orig", None) or exc
    args = getattr(orig, "args", None) or ()
    first = str(args[0]) if args else ""
    state = first if re.fullmatch(r"[0-9A-Za-z]{5}", first) else ""
    raw = str(args[1]) if len(args) > 1 else str(orig)
    nums = _NATIVE_NUM_RE.findall(raw)
    tail = []
    if state:
        tail.append(f"SQL Server 状态 {state}")
    if nums:
        tail.append(f"错误号 {nums[0]}")
    suffix = f"（{'，'.join(tail)}）" if tail else ""
    # 正文按剩余预算截断，保证「正文 + 尾注」总长仍 ≤200（尾注至少留 40 字正文）
    body = " ".join(_DRIVER_TOKEN_RE.sub(" ", raw).split())
    body = redact_secrets(body).strip(" .;")[: max(40, 200 - len(suffix))]
    return (body or "数据库未返回错误详情") + suffix


def _is_timeout(exc: Exception, ds_type: str) -> bool:
    """跨方言超时判定：mssql HYT0 状态码；mysql/pg 驱动消息关键词（timed out /
    statement timeout / canceling statement）。"""
    if ds_type == "mssql":
        orig = getattr(exc, "orig", None) or exc
        state = str(getattr(orig, "args", ())[0]) if getattr(orig, "args", None) else ""
        return state.startswith("HYT0")
    t = str(getattr(exc, "orig", None) or exc).lower()
    return (
        "timed out" in t
        or "timeout" in t
        or "canceling statement" in t
        or "query was cancelled" in t
    )


# 连接建立失败三分类文案（与 datasource_service.test_connection 的 reason_code 同口径，
# 固定文案不拼原始报文——连接期原始错误含服务器/实例信息，属脱敏红线；
# 多类型 2026-09-23：措辞方言中性化）
_CONNECT_REASON_TEXT = {
    "auth_failed": "登录账号或密码不正确（数据库身份验证失败），请在数据源页更正账号密码后重新测试连通性",
    "db_denied": "登录账号无法打开目标数据库（库名有误或该账号未获得此库访问权限），请在数据源页核对库名与账号映射",
    "unreachable": "无法连到数据库服务器（网络不通、实例名/端口有误或连接超时），请先在数据源页测试连通性",
}


def _connect_reason(exc: Exception, ds_type: str = "mssql") -> str:
    """连接失败 → 三分类具体原因（原始异常只落服务端日志，不外发）。"""
    if ds_type == "api":
        return "无法访问接口地址（网络不通、域名/端口有误或超时），请先在数据源页测试连通性"
    try:
        if ds_type in ("mysql", "postgresql"):
            from app.services.datasource_service import classify_sql_error  # 延迟导入防环

            reason = classify_sql_error(exc, ds_type)
        elif isinstance(exc, pyodbc.Error):
            from app.services.datasource_service import classify_pyodbc_error  # 延迟导入防环

            reason = classify_pyodbc_error(exc)
        else:
            reason = "unreachable"
    except Exception:  # noqa: BLE001 —— 分类器异常一律保守归 unreachable
        reason = "unreachable"
    return _CONNECT_REASON_TEXT.get(reason, _CONNECT_REASON_TEXT["unreachable"])


def _echo_stmt(sql_text: str, limit: int = 200) -> str:
    """实际执行语句的单行可回显文本（压平空白 + 超长截断）。
    模板语句已把 @参数 重写成 pyodbc `?` 占位，回显文本天然不含参数值；
    表/视图直查语句只含库内对象名与行数常量——两条路径均无凭据。"""
    text = " ".join(str(sql_text).split())
    return text if len(text) <= limit else text[:limit] + "…"


# ---------------------------------------------------------------------------
# mysql / postgresql 通用方言执行段（多类型 2026-09-23）
# ---------------------------------------------------------------------------


def _run_sql_query(
    ds: Datasource, obj_name: str, top_n: int, detect_overflow: bool,
    offset: int = 0, kind: str = "table",
) -> Dict[str, Any]:
    """mysql/postgresql 通用查询（同步，线程内）：information_schema 实名白名单
    （kind='view' 仅 VIEW / 'table' 含 BASE TABLE）→ LIMIT/OFFSET 强制行数 → 序列化。
    两段名 [schema.]obj；单段名默认 schema：mysql=库名、postgresql=public。"""
    engine = engine_registry.get_engine(ds)
    parts = obj_name.split(".")
    target_schema = parts[0] if len(parts) == 2 else _default_schema(ds)
    target_obj = parts[-1]
    quoted = _quoted_ident(obj_name, ds.type)
    target = f"{ds.code} · {obj_name}"
    try:
        connection = engine.connect()
    except (DBAPIError, Exception) as exc:  # noqa: BLE001 —— 驱动异常统一连接三分类
        if isinstance(exc, DpapiError):
            raise
        logger.warning("目标库连接失败：ds=%s type=%s %s", ds.code, ds.type, exc)
        raise BizError(
            BizCode.DS_UNREACHABLE,
            f"数据源 {ds.code} 连接失败：{_connect_reason(exc, ds.type)}",
            504,
            data={"target": target, "statement": _select_stmt(obj_name, top_n, offset, ds.type)},
        ) from exc
    started = time.monotonic()
    with connection as conn:
        if kind == "view":
            exists_sql = (
                "SELECT COUNT(*) FROM information_schema.VIEWS "
                "WHERE table_schema = :s AND table_name = :t"
            )
            not_found_msg = (
                f"视图 {target} 在目标库中不存在（可能被重命名/删除，"
                "或当前登录账号无权限可见）"
            )
        else:
            exists_sql = (
                "SELECT COUNT(*) FROM information_schema.TABLES "
                "WHERE table_schema = :s AND table_name = :t AND table_type IN ('BASE TABLE', 'VIEW')"
            )
            not_found_msg = (
                f"数据源 {ds.code} 中不存在名为 {obj_name} 的表或视图（登录账号无权限时同样不可见）。"
                "请先用 list_tables 带关键词确认表名，或直接改用已注册视图"
            )
        exists = conn.execute(
            sa_text(exists_sql), {"s": target_schema, "t": target_obj}
        ).scalar()
        if not exists:
            raise BizError(
                BizCode.NOT_FOUND, not_found_msg, 404,
                data={"target": target, "statement": _select_stmt(obj_name, top_n, offset, ds.type)},
            )
        fetch_n = top_n + 1 if detect_overflow else top_n
        try:
            result = conn.execute(
                sa_text(f"SELECT * FROM {quoted} LIMIT :n OFFSET :o"),
                {"n": fetch_n, "o": max(0, int(offset))},
            )
            column_names = [str(name) for name in result.keys()]
            raw_rows = result.fetchall()
        except (DBAPIError, Exception) as exc:  # noqa: BLE001
            if _is_timeout(exc, ds.type):
                raise _PreviewTimeoutError() from exc
            logger.warning("查询失败：ds=%s type=%s obj=%s %s", ds.code, ds.type, obj_name, exc)
            raise BizError(
                BizCode.INTERNAL_ERROR,
                f"{'视图' if kind == 'view' else '表'} {target} 查询失败：{_db_reason(exc)}",
                500,
                data={"target": target, "statement": _select_stmt(obj_name, fetch_n, offset, ds.type)},
            ) from exc
    latency_ms = int((time.monotonic() - started) * 1000)

    overflow = detect_overflow and len(raw_rows) > top_n
    if overflow:
        raw_rows = raw_rows[:top_n]

    if kind == "view":
        # 列快照：mysql/pg 注册时同样抓 INFORMATION_SCHEMA.COLUMNS 入 columns_json，
        # 但本函数无 db 会话（线程内），统一降级 unknown（不额外打库）
        columns = [{"name": name, "data_type": "unknown"} for name in column_names]
    else:
        columns = [{"name": name, "data_type": "unknown"} for name in column_names]
    rows: List[List[Any]] = [[_cell(value) for value in tuple(row)] for row in raw_rows]
    return {
        "columns": columns,
        "rows": rows,
        "row_count": len(rows),
        "latency_ms": latency_ms,
        "overflow": overflow,
    }


def _run_list_tables_sql(ds: Datasource) -> List[Dict[str, Any]]:
    """mysql/postgresql 表清单：information_schema.TABLES（BASE TABLE，含行数估计列）。

    mysql 用 information_schema.tables.table_rows（InnoDB 为估计值）；pg 用 pg_class
    reltuples（ANALYZE 后的估计值，未分析为 -1 → 置 None）。
    """
    engine = engine_registry.get_engine(ds)
    target = f"{ds.code} · 表清单"
    try:
        connection = engine.connect()
    except (DBAPIError, Exception) as exc:  # noqa: BLE001
        if isinstance(exc, DpapiError):
            raise
        logger.warning("表清单目标库连接失败：ds=%s type=%s %s", ds.code, ds.type, exc)
        raise BizError(
            BizCode.DS_UNREACHABLE,
            f"数据源 {ds.code} 连接失败：{_connect_reason(exc, ds.type)}",
            504,
            data={"target": target},
        ) from exc
    with connection as conn:
        try:
            if ds.type == "mysql":
                result = conn.execute(
                    sa_text(
                        "SELECT table_name AS name, table_rows AS row_count "
                        "FROM information_schema.TABLES "
                        "WHERE table_schema = :s AND table_type = 'BASE TABLE' ORDER BY table_name"
                    ),
                    {"s": ds.database_name},
                )
            else:  # postgresql
                result = conn.execute(
                    sa_text(
                        "SELECT n.nspname AS schema_name, c.relname AS name, c.reltuples::bigint AS row_count "
                        "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                        "WHERE c.relkind = 'r' AND n.nspname NOT IN ('pg_catalog', 'information_schema') "
                        "ORDER BY n.nspname, c.relname"
                    )
                )
            rows_out = []
            # pg SELECT 列序=(schema, name, reltuples)，行数在 r[2]；mysql=(name, table_rows) 在 r[1]
            count_idx = 2 if ds.type == "postgresql" else 1
            for r in result.fetchall():
                row_count = int(r[count_idx]) if (len(r) > count_idx and r[count_idx] is not None) else None
                if row_count is not None and row_count < 0:
                    row_count = None
                name = str(r[1]) if ds.type == "postgresql" else str(r[0])
                if ds.type == "postgresql" and str(r[0]) != "public":
                    name = f"{r[0]}.{r[1]}"
                rows_out.append({"name": name, "table_type": "BASE TABLE", "row_count": row_count})
            return rows_out
        except (DBAPIError, Exception) as exc:  # noqa: BLE001
            if _is_timeout(exc, ds.type):
                raise _PreviewTimeoutError() from exc
            logger.warning("表清单查询失败：ds=%s type=%s %s", ds.code, ds.type, exc)
            raise BizError(
                BizCode.INTERNAL_ERROR,
                f"数据源 {target} 查询失败：{_db_reason(exc)}",
                500,
                data={"target": target},
            ) from exc


# ---------------------------------------------------------------------------
# api 类型拉数执行段（多类型 2026-09-23：httpx GET + JSON→表格，凭据仅内存）
# ---------------------------------------------------------------------------

_API_ROW_KEYS = ("data", "items", "list", "rows", "records", "result")


def _validate_api_path(path: str) -> str:
    """api 端点路径白名单：字母开头，可含 / . - _ 与 ?=& 查询串；拒空白/引号/分号。"""
    stripped = (path or "").strip() if isinstance(path, str) else ""
    if not isinstance(path, str) or not re.fullmatch(API_PATH_PATTERN, stripped):
        shown = " ".join(stripped.split())[:120] or "（空）"
        raise BizError(
            BizCode.PARAM_INVALID,
            f"端点路径格式不合法：{shown}"
            "（仅允许字母开头的路径与 ?=& 查询串，不得含空白、引号、分号）",
            400,
            data={"target": shown},
        )
    return stripped


def _api_stmt(ds: Datasource, path: str, top_n: int, offset: int = 0) -> str:
    """api 拉数请求的可回显文本（仅 Base URL + 端点路径 + 行号常量，无凭据）。"""
    base = (ds.host or "").rstrip("/")
    return f"GET {base}/{path.lstrip('/')} · 返回第 {max(0, int(offset)) + 1}~{max(0, int(offset)) + max(1, int(top_n))} 行"


def _api_extract_rows(payload: Any) -> List[Any]:
    """JSON → 行列表：根数组直用；对象按 data/items/list/rows/records/result
    找数组（支持一层嵌套如 data.list）；找不到数组则整体作为单行。"""
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in _API_ROW_KEYS:
            value = payload.get(key)
            if isinstance(value, list):
                return value
        for value in payload.values():
            if isinstance(value, dict):
                for key in _API_ROW_KEYS:
                    inner = value.get(key)
                    if isinstance(inner, list):
                        return inner
        return [payload]
    return [payload]


def _api_rows_to_table(
    rows: List[Any], top_n: int, detect_overflow: bool, offset: int
) -> tuple:
    """行列表 → (columns, rows二维数组, overflow)：dict 键并集为列序（首行优先），
    非字典项包 {"value": …} 单列；offset 为客户端切片（自愈翻页同口径）。"""
    norm = [item if isinstance(item, dict) else {"value": item} for item in rows]
    columns: List[Dict[str, Any]] = []
    seen = set()
    for item in norm[:50]:
        for key in item.keys():
            if key not in seen:
                seen.add(key)
                columns.append({"name": str(key), "data_type": "unknown"})
    start = max(0, int(offset))
    window = norm[start: start + (top_n + 1 if detect_overflow else top_n)]
    overflow = detect_overflow and len(norm) > start + top_n
    window = window[:top_n]
    table_rows = [[_cell(item.get(c["name"])) for c in columns] for item in window]
    return columns, table_rows, overflow


def _run_api_query(
    ds: Datasource, path: str, top_n: int, detect_overflow: bool, offset: int = 0
) -> Dict[str, Any]:
    """api 类型拉数（同步，线程内）：GET {Base URL}/{端点路径}（按 auth_type 带凭据）
    → HTTP 三分类 → JSON→表格（数据驱动溢出检测 + 客户端 offset 切片）。"""
    import httpx

    from app.services.datasource_service import _api_probe_headers  # 延迟导入防环

    safe_path = _validate_api_path(path)
    base = (ds.host or "").rstrip("/")
    target = f"{ds.code} · {safe_path}"
    started = time.monotonic()
    try:
        resp = httpx.get(
            base + "/" + safe_path.lstrip("/"),
            headers=_api_probe_headers(ds),
            timeout=settings.ds_preview_timeout_seconds,
            follow_redirects=True,
        )
    except httpx.TimeoutException:
        raise _PreviewTimeoutError() from None
    except (httpx.ConnectError, httpx.NetworkError) as exc:
        logger.warning("api 数据源连接失败：ds=%s %s", ds.code, exc)
        raise BizError(
            BizCode.DS_UNREACHABLE,
            f"数据源 {ds.code} 连接失败：{_connect_reason(exc, 'api')}",
            504,
            data={"target": target, "statement": _api_stmt(ds, safe_path, top_n, offset)},
        ) from exc
    except Exception as exc:  # noqa: BLE001 —— 其余 httpx 异常保守归 unreachable
        logger.warning("api 数据源请求异常：ds=%s %s", ds.code, exc)
        raise BizError(
            BizCode.DS_UNREACHABLE,
            f"数据源 {ds.code} 连接失败：{_connect_reason(exc, 'api')}",
            504,
            data={"target": target, "statement": _api_stmt(ds, safe_path, top_n, offset)},
        ) from exc

    if resp.status_code in (401, 403):
        raise BizError(
            BizCode.INTERNAL_ERROR,
            f"接口 {target} 返回 HTTP {resp.status_code}（认证失败），"
            "请在数据源页核对认证方式与 Token/账号后重试",
            500,
            data={"target": target, "statement": _api_stmt(ds, safe_path, top_n, offset)},
        )
    if resp.status_code >= 500:
        raise BizError(
            BizCode.INTERNAL_ERROR,
            f"接口 {target} 返回 HTTP {resp.status_code}（服务端错误），请稍后重试或联系接口提供方",
            500,
            data={"target": target, "statement": _api_stmt(ds, safe_path, top_n, offset)},
        )
    if resp.status_code == 404:
        raise BizError(
            BizCode.NOT_FOUND,
            f"接口 {target} 返回 404（端点不存在），请核对端点路径",
            404,
            data={"target": target, "statement": _api_stmt(ds, safe_path, top_n, offset)},
        )
    if resp.status_code >= 400:
        raise BizError(
            BizCode.INTERNAL_ERROR,
            f"接口 {target} 返回 HTTP {resp.status_code}，请核对端点路径与参数",
            500,
            data={"target": target, "statement": _api_stmt(ds, safe_path, top_n, offset)},
        )
    try:
        payload = resp.json()
    except ValueError as exc:
        raise BizError(
            BizCode.INTERNAL_ERROR,
            f"接口 {target} 返回非 JSON 内容（Content-Type={resp.headers.get('content-type', '未知')}），"
            "请确认端点返回 JSON 数组或含 data/items 等数组的对象",
            500,
            data={"target": target, "statement": _api_stmt(ds, safe_path, top_n, offset)},
        ) from exc
    latency_ms = int((time.monotonic() - started) * 1000)
    rows = _api_extract_rows(payload)
    columns, table_rows, overflow = _api_rows_to_table(rows, top_n, detect_overflow, offset)
    return {
        "columns": columns,
        "rows": table_rows,
        "row_count": len(table_rows),
        "latency_ms": latency_ms,
        "overflow": overflow,
    }


def _run_table_query_sqlite(
    ds: Datasource, table: str, top_n: int, detect_overflow: bool, offset: int = 0
) -> Dict[str, Any]:
    """sqlite 表直查（warehouse 落库表消费面）：sqlite_master 实名白名单 → LIMIT/OFFSET → 同序列化口径。"""
    engine = engine_registry.get_engine(ds)
    quoted = _quoted_ident(table, "sqlite")
    target = f"{ds.code} · {table}"
    try:
        connection = engine.connect()
    except Exception as exc:  # noqa: BLE001
        logger.warning("表直查目标库连接失败：ds=%s type=sqlite %s", ds.code, exc)
        raise BizError(
            BizCode.DS_UNREACHABLE,
            f"数据源 {ds.code} 连接失败：{_connect_reason(exc, ds.type)}",
            504,
            data={"target": target, "statement": _select_stmt(table, top_n, offset, "sqlite")},
        ) from exc
    started = time.monotonic()
    with connection as conn:
        exists = conn.execute(sa_text(
            "SELECT COUNT(*) FROM sqlite_master WHERE type IN ('table','view') AND name = :n"
        ), {"n": table}).scalar()
        if not exists:
            raise BizError(
                BizCode.NOT_FOUND,
                f"数据源 {ds.code} 中不存在名为 {table} 的表或视图。请先用 list_tables 确认表名",
                404,
                data={"target": target, "statement": _select_stmt(table, top_n, offset, "sqlite")},
            )
        fetch_n = top_n + 1 if detect_overflow else top_n
        try:
            result = conn.execute(
                sa_text(f"SELECT * FROM {quoted} LIMIT :n OFFSET :o"),
                {"n": fetch_n, "o": max(0, int(offset))},
            )
            column_names = [str(name) for name in result.keys()]
            raw_rows = result.fetchall()
        except Exception as exc:  # noqa: BLE001
            if _is_timeout(exc, ds.type):
                raise _PreviewTimeoutError() from exc
            logger.warning("表直查失败：ds=%s table=%s %s", ds.code, table, exc)
            raise BizError(
                BizCode.INTERNAL_ERROR,
                f"表 {target} 查询失败：{_db_reason(exc)}",
                500,
                data={"target": target, "statement": _select_stmt(table, fetch_n, offset, "sqlite")},
            ) from exc
    latency_ms = int((time.monotonic() - started) * 1000)
    overflow = detect_overflow and len(raw_rows) > top_n
    if overflow:
        raw_rows = raw_rows[:top_n]
    columns = [{"name": name, "data_type": "unknown"} for name in column_names]
    rows: List[List[Any]] = [[_cell(value) for value in tuple(row)] for row in raw_rows]
    return {
        "columns": columns,
        "rows": rows,
        "row_count": len(rows),
        "latency_ms": latency_ms,
        "overflow": overflow,
    }


def _run_table_query(
    ds: Datasource, table: str, top_n: int, detect_overflow: bool, offset: int = 0
) -> Dict[str, Any]:
    """在目标库执行表直查（同步，线程内）：OBJECT_ID 实名白名单（表或视图均可）
    → TOP (?) 强制行数 → 序列化；超时/连接失败映射与 _run_preview 同口径。
    offset>0 改走 OFFSET/FETCH 续查（自愈翻页，与 _run_preview 同口径）。
    多类型：api → _run_api_query；mysql/postgresql → _run_sql_query(kind='table')。"""
    if ds.type == "api":
        return _run_api_query(ds, table, top_n, detect_overflow, offset)
    if ds.type in ("mysql", "postgresql"):
        return _run_sql_query(ds, table, top_n, detect_overflow, offset, kind="table")
    if ds.type == "sqlite":
        return _run_table_query_sqlite(ds, table, top_n, detect_overflow, offset)
    engine = engine_registry.get_engine(ds)
    quoted = _quoted_ident(table, ds.type)
    target = f"{ds.code} · {table}"
    try:
        connection = engine.connect()
    except (DBAPIError, pyodbc.Error) as exc:
        orig = getattr(exc, "orig", exc)
        state = str(orig.args[0]) if getattr(orig, "args", None) else ""
        logger.warning("表直查目标库连接失败：ds=%s state=%s %s", ds.code, state, exc)
        raise BizError(
            BizCode.DS_UNREACHABLE,
            f"数据源 {ds.code} 连接失败：{_connect_reason(exc)}",
            504,
            data={"target": target, "statement": _select_stmt(table, top_n, offset)},
        ) from exc
    started = time.monotonic()
    with connection as conn:
        obj_id = conn.execute(
            sa_text("SELECT OBJECT_ID(:vn)"), {"vn": table}
        ).scalar()
        if obj_id is None:
            raise BizError(
                BizCode.NOT_FOUND,
                f"数据源 {ds.code} 中不存在名为 {table} 的表或视图（登录账号无权限时同样不可见）。"
                "请先用 list_tables 带关键词确认表名，或直接改用已注册视图",
                404,
                data={"target": target, "statement": _select_stmt(table, top_n, offset)},
            )
        fetch_n = top_n + 1 if detect_overflow else top_n
        try:
            if offset > 0:
                result = conn.execute(
                    sa_text(
                        f"SELECT * FROM {quoted} ORDER BY (SELECT NULL) "
                        "OFFSET :off ROWS FETCH NEXT :n ROWS ONLY"
                    ),
                    {"off": offset, "n": fetch_n},
                )
            else:
                result = conn.execute(sa_text(f"SELECT TOP (:n) * FROM {quoted}"), {"n": fetch_n})
            column_names = [str(name) for name in result.keys()]
            raw_rows = result.fetchall()
        except DBAPIError as exc:
            orig = getattr(exc, "orig", None)
            state = str(orig.args[0]) if orig is not None and getattr(orig, "args", None) else ""
            if state.startswith("HYT0"):
                raise _PreviewTimeoutError() from exc
            logger.warning("表直查失败：ds=%s table=%s %s", ds.code, table, exc)
            raise BizError(
                BizCode.INTERNAL_ERROR,
                f"表 {target} 查询失败：{_db_reason(exc)}",
                500,
                data={"target": target, "statement": _select_stmt(table, fetch_n, offset)},
            ) from exc
        except pyodbc.Error as exc:
            state = str(exc.args[0]) if exc.args else ""
            if state.startswith("HYT0"):
                raise _PreviewTimeoutError() from exc
            logger.warning("表直查失败：ds=%s table=%s %s", ds.code, table, exc)
            raise BizError(
                BizCode.INTERNAL_ERROR,
                f"表 {target} 查询失败：{_db_reason(exc)}",
                500,
                data={"target": target, "statement": _select_stmt(table, fetch_n, offset)},
            ) from exc
    latency_ms = int((time.monotonic() - started) * 1000)

    overflow = detect_overflow and len(raw_rows) > top_n
    if overflow:
        raw_rows = raw_rows[:top_n]

    columns = [{"name": name, "data_type": "unknown"} for name in column_names]
    rows: List[List[Any]] = [[_cell(value) for value in tuple(row)] for row in raw_rows]
    return {
        "columns": columns,
        "rows": rows,
        "row_count": len(rows),
        "latency_ms": latency_ms,
        "overflow": overflow,
    }


def _run_list_tables_sqlite(ds: Datasource) -> List[Dict[str, Any]]:
    """sqlite 表清单（warehouse 落库库消费面）：sqlite_master + 逐表 COUNT（前 500 张，其余行数置 None）。"""
    engine = engine_registry.get_engine(ds)
    target = f"{ds.code} · 表清单"
    try:
        connection = engine.connect()
    except Exception as exc:  # noqa: BLE001
        logger.warning("表清单目标库连接失败：ds=%s type=sqlite %s", ds.code, exc)
        raise BizError(
            BizCode.DS_UNREACHABLE,
            f"数据源 {ds.code} 连接失败：{_connect_reason(exc, ds.type)}",
            504,
            data={"target": target},
        ) from exc
    with connection as conn:
        names = [str(r[0]) for r in conn.execute(sa_text(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )).fetchall()]
        out: List[Dict[str, Any]] = []
        for i, name in enumerate(names):
            row_count = None
            if i < 500:
                try:
                    row_count = int(conn.execute(sa_text(
                        f"SELECT COUNT(*) FROM {_quoted_ident(name, 'sqlite')}"
                    )).scalar() or 0)
                except Exception:  # noqa: BLE001  锁中/虚拟表等异常情况行数留空
                    row_count = None
            out.append({"name": name, "table_type": "BASE TABLE", "row_count": row_count})
    return out


def _run_list_tables(ds: Datasource) -> List[Dict[str, Any]]:
    """列出目标库当前用户可读的基础表（BASE TABLE）+ 行数估计（sys.dm_db_partition_stats）。
    多类型：mysql/postgresql → _run_list_tables_sql（information_schema/pg_class）；sqlite → sqlite_master。"""
    if ds.type in ("mysql", "postgresql"):
        return _run_list_tables_sql(ds)
    if ds.type == "sqlite":
        return _run_list_tables_sqlite(ds)
    engine = engine_registry.get_engine(ds)
    target = f"{ds.code} · 表清单"
    try:
        connection = engine.connect()
    except (DBAPIError, pyodbc.Error) as exc:
        orig = getattr(exc, "orig", exc)
        state = str(orig.args[0]) if getattr(orig, "args", None) else ""
        logger.warning("表清单目标库连接失败：ds=%s state=%s %s", ds.code, state, exc)
        raise BizError(
            BizCode.DS_UNREACHABLE,
            f"数据源 {ds.code} 连接失败：{_connect_reason(exc)}",
            504,
            data={"target": target},
        ) from exc
    # 行数统计必须走 dm_db_partition_stats：sys.partitions 全聚合在万表级 ERP 库
    # （NBSLM2021 18308 表实测 62s）必超熔断，dm 版 0.5s（需 VIEW DATABASE STATE）。
    sql = (
        "SELECT t.name, SUM(ps.row_count) AS row_count "
        "FROM sys.tables t "
        "JOIN sys.dm_db_partition_stats ps ON ps.object_id = t.object_id AND ps.index_id IN (0, 1) "
        "GROUP BY t.name ORDER BY t.name"
    )
    fallback_sql = "SELECT name, NULL AS row_count FROM sys.tables ORDER BY name"
    with connection as conn:
        try:
            try:
                result = conn.execute(sa_text(sql))
            except (DBAPIError, pyodbc.Error) as exc:
                orig = getattr(exc, "orig", exc)
                state = str(orig.args[0]) if getattr(orig, "args", None) else ""
                if state.startswith("HYT0"):
                    raise _PreviewTimeoutError() from exc
                # dm 视图需 VIEW DATABASE STATE；未授权登录回退纯表名（行数列置 None）
                logger.warning("dm_db_partition_stats 不可用，回退纯表名清单：ds=%s %s", ds.code, exc)
                result = conn.execute(sa_text(fallback_sql))
        except _PreviewTimeoutError:
            raise
        except (DBAPIError, pyodbc.Error) as exc:
            logger.warning("表清单查询失败：ds=%s %s", ds.code, exc)
            raise BizError(
                BizCode.INTERNAL_ERROR,
                f"数据源 {target} 查询失败：{_db_reason(exc)}",
                500,
                data={"target": target},
            ) from exc
        return [
            {
                "name": str(r[0]),
                "table_type": "BASE TABLE",
                "row_count": int(r[1]) if r[1] is not None else None,
            }
            for r in result.fetchall()
        ]


async def execute_table_query(
    db: Session, ds_id: int, table: str, limit: int, for_tool: bool = False, offset: int = 0
) -> Dict[str, Any]:
    """表直查公共核心：并发闸门 → 表名白名单 → OBJECT_ID 实名复核 → TOP 强制 → 序列化。

    消费方：API tables/preview（薄壳补 datasource.table_preview 审计）、
    tool_service.query_table（自行落 tool.invoke 审计）。与 execute_view_query
    同管线同闸门；允许表与未注册视图（免注册正是本能力诉求）。
    """
    if not preview_gate.try_acquire():
        raise BizError(BizCode.RATE_LIMITED, "查询太频繁了，休息一下再试", 429)
    try:
        ds = _resolve_ds(db, ds_id)
        # api 类型：table=端点路径（api 白名单）；SQL 类：标识符白名单
        safe_table = _validate_api_path(table) if ds.type == "api" else _validate_table_name(table)
        top_n = min(limit, settings.ds_preview_max_rows)
        try:
            data = await asyncio.to_thread(_run_table_query, ds, safe_table, top_n, for_tool, offset)
        except _PreviewTimeoutError:
            stmt = (
                _api_stmt(ds, safe_table, top_n, offset)
                if ds.type == "api"
                else _select_stmt(safe_table, top_n, offset, ds.type)
            )
            raise BizError(
                BizCode.PREVIEW_TIMEOUT,
                f"表 {ds.code} · {safe_table} 查询超过 {settings.ds_preview_timeout_seconds} 秒"
                "已自动中止，请减小 limit 或用 offset 分页后重试",
                504,
                data={"target": f"{ds.code} · {safe_table}",
                      "statement": stmt},
            ) from None
        except DpapiError as exc:
            logger.error("数据源 %s 凭据解密失败（须以 NSSM 服务同账户重置凭据）：%s", ds.code, exc)
            raise BizError(
                BizCode.INTERNAL_ERROR,
                f"数据源 {ds.code} 凭据解密失败，请联系管理员重置凭据",
                500,
                data={"target": f"{ds.code} · {safe_table}"},
            ) from exc
        overflow = bool(data.pop("overflow", False))
        data["truncated"] = limit > settings.ds_preview_max_rows or (for_tool and overflow)
        data["table"] = safe_table
        return data
    finally:
        preview_gate.release()


def _list_tables_api(db: Session, ds: Datasource, keyword: Optional[str]) -> Dict[str, Any]:
    """api 类型表清单（多类型 2026-09-23）：「表」=已注册端点（datasource_view active），
    row_count 置 None（行数取决于接口响应）；keyword 子串过滤同口径。"""
    started = time.monotonic()
    views = list(
        db.scalars(
            select(DatasourceView)
            .where(DatasourceView.datasource_id == ds.id, DatasourceView.status == "active")
            .order_by(DatasourceView.id)
        ).all()
    )
    tables = [
        {"name": str(v.view_name), "table_type": "ENDPOINT", "row_count": None}
        for v in views
    ]
    total_count = len(tables)
    kw = (keyword or "").strip()
    if kw:
        lowered = kw.lower()
        tables = [t for t in tables if lowered in str(t["name"]).lower()]
    return {
        "tables": tables,
        "table_count": len(tables),
        "total_count": total_count,
        "keyword": kw or None,
        "latency_ms": int((time.monotonic() - started) * 1000),
    }


async def _list_tables_core(db: Session, ds_id: int, keyword: Optional[str] = None) -> Dict[str, Any]:
    """表清单公共核心（无审计）：并发闸门 → 解析数据源 → sys.tables + 行数估计 → 关键词过滤。

    消费方：API tables 清单（薄壳补 datasource.tables 审计）、
    tool_service.list_tables（自行落 tool.invoke 审计，审计单源不双落）。

    keyword 为表名子串匹配（不区分大小写）。过滤在 Python 侧完成——不把用户输入
    拼进 SQL 的 LIKE（通配符与转义语义外溢），且 sys.tables 全量本身已一次取回。
    万表级 ERP 库全量清单远超 LLM 单轮结果预算（4000 字符），下沉过滤权，
    工具侧才能按模块前缀分批发现表。table_count 恒为「本次返回表数」（管理面
    无 keyword 时等全量，既有审计与断言口径不变），过滤前总数另由 total_count 承载。
    """
    if not preview_gate.try_acquire():
        raise BizError(BizCode.RATE_LIMITED, "查询太频繁了，休息一下再试", 429)
    try:
        ds = _resolve_ds(db, ds_id)
        if ds.type == "api":
            # api 类型：不打目标接口，「表」=已注册端点清单（应用库直读，零目标侧压力）
            return _list_tables_api(db, ds, keyword)
        started = time.monotonic()
        try:
            tables = await asyncio.to_thread(_run_list_tables, ds)
        except _PreviewTimeoutError:
            raise BizError(
                BizCode.PREVIEW_TIMEOUT,
                f"数据源 {ds.code} 表清单查询超过 {settings.ds_preview_timeout_seconds} 秒已自动中止，"
                "请带 keyword 缩小范围后重试",
                504,
                data={"target": f"{ds.code} · 表清单"},
            ) from None
        latency_ms = int((time.monotonic() - started) * 1000)
        total_count = len(tables)
        kw = (keyword or "").strip()
        if kw:
            lowered = kw.lower()
            tables = [t for t in tables if lowered in str(t["name"]).lower()]
        return {
            "tables": tables,
            "table_count": len(tables),
            "total_count": total_count,
            "keyword": kw or None,
            "latency_ms": latency_ms,
        }
    finally:
        preview_gate.release()


async def list_tables(
    db: Session,
    ds_id: int,
    operator_id: int,
    operator: str,
    ip: str,
) -> Dict[str, Any]:
    """表清单（管理面）：公共核心 + datasource.tables 审计薄壳（ok/失败分支都落）。"""
    try:
        data = await _list_tables_core(db, ds_id)
    except BizError as exc:
        if exc.code == BizCode.RATE_LIMITED:
            raise
        ds = db.get(Datasource, ds_id)
        if ds is not None:
            write_audit(
                db,
                action="datasource.tables",
                user_id=operator_id,
                target=f"datasource:{ds.code}",
                detail={"ds_id": ds.id, "result": str(exc.code), "operator": operator},
                ip=ip,
            )
            db.commit()
        raise
    ds = db.get(Datasource, ds_id)
    write_audit(
        db,
        action="datasource.tables",
        user_id=operator_id,
        target=f"datasource:{ds.code}",
        detail={"ds_id": ds.id, "table_count": data["table_count"],
                "latency_ms": data["latency_ms"], "result": "ok", "operator": operator},
        ip=ip,
    )
    db.commit()
    return data


async def preview_table(
    db: Session,
    ds_id: int,
    table: str,
    limit: int,
    operator_id: int,
    operator: str,
    ip: str,
) -> Dict[str, Any]:
    """表直查预览：公共核心 + datasource.table_preview 审计薄壳（对齐 preview()）。"""
    ds = _resolve_ds(db, ds_id)
    # api 类型：table=端点路径（api 白名单）；SQL 类：标识符白名单
    safe_table = _validate_api_path(table) if ds.type == "api" else _validate_table_name(table)
    started = time.monotonic()
    try:
        data = await execute_table_query(db, ds_id, safe_table, limit)
    except BizError as exc:
        if exc.code == BizCode.PREVIEW_TIMEOUT:
            latency_ms = int((time.monotonic() - started) * 1000)
            write_audit(
                db,
                action="datasource.table_preview",
                user_id=operator_id,
                target=f"datasource:{ds.code}",
                detail={"ds_id": ds.id, "table": safe_table, "limit": limit, "row_count": 0,
                        "latency_ms": latency_ms, "result": "timeout", "operator": operator},
                ip=ip,
            )
            db.commit()
        raise
    write_audit(
        db,
        action="datasource.table_preview",
        user_id=operator_id,
        target=f"datasource:{ds.code}",
        detail={"ds_id": ds.id, "table": safe_table, "limit": limit,
                "row_count": int(data["row_count"]), "truncated": bool(data["truncated"]),
                "latency_ms": int(data["latency_ms"]), "result": "ok", "operator": operator},
        ip=ip,
    )
    db.commit()
    return data


async def preview(
    db: Session,
    ds_id: int,
    vid: int,
    limit: int,
    operator_id: int,
    operator: str,
    ip: str,
) -> Dict[str, Any]:
    """数据预览：公共核心 + datasource.preview 审计薄壳（D4-4，行为零变化）。

    审计口径保持迭代 3 原样：ok 与 timeout 两分支落行（timeout 分支 row_count=0、
    latency 取调用方计时），其余失败分支（40401/42901/50402/50000）不落审计。
    """
    started = time.monotonic()
    try:
        data = await execute_view_query(db, ds_id, vid, limit)
    except BizError as exc:
        if exc.code == BizCode.PREVIEW_TIMEOUT:
            # timeout 审计需 ds/view（公共核心已核验存在，此处取侯补对象仅用于审计字段）
            ds, view = _resolve_ds_view(db, ds_id, vid)
            latency_ms = int((time.monotonic() - started) * 1000)
            _audit_preview(
                db, ds=ds, view_name=view.view_name, limit=limit, row_count=0,
                truncated=limit > settings.ds_preview_max_rows,
                latency_ms=latency_ms, result="timeout",
                operator_id=operator_id, operator=operator, ip=ip,
            )
            db.commit()
        raise

    ds, view = _resolve_ds_view(db, ds_id, vid)
    _audit_preview(
        db, ds=ds, view_name=view.view_name, limit=limit,
        row_count=int(data["row_count"]), truncated=bool(data["truncated"]),
        latency_ms=int(data["latency_ms"]), result="ok",
        operator_id=operator_id, operator=operator, ip=ip,
    )
    db.commit()
    return data
