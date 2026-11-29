"""MCP 服务器服务（迭代 10 / 契约 §7.7，R10-10，D10-16）。

要点：
- 序列化白名单（共享约定 16）：mcp_server_out 显式列举字段，永不含
  auth / auth_json_encrypted，仅 has_auth 布尔（凭证零回显，A1 核验面）；
- 凭证：auth JSON 整体 DPAPI CurrentUser 信封落库（复用 app.core.dpapi，
  迭代 3 datasource 凭据同机制）；编辑时 auth 缺省=保持、显式 null=清除、
  显式对象=整体重置；endpoint/auth 变更 → status 复位 unconfigured +
  last_test_at/last_error/tools_json 清空（懒心跳列，D3-3 同口径）；
- 连通测试：mcp_probe 协议级 initialize 探测（5s 护栏），成功/失败均回写
  status/last_test_at/last_error（懒心跳）；失败四分类脱敏文案，
  原始错误仅进服务端日志；响应体仅 {ok} / {ok, reason}；
- 审计 action：mcp.create/update/delete/test（detail 不含凭证明文）。
"""
from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.database import utcnow
from app.core.dpapi import DpapiError, protect, unprotect
from app.core.errors import BizCode, BizError
from app.models.mcp import McpServer
from app.schemas.common import iso_z
from app.schemas.mcp import McpAuthIn, McpServerIn, McpServerUpdateIn
from app.services import mcp_probe
from app.services.audit_service import write_audit

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# 序列化（白名单，凭证零回显）
# ---------------------------------------------------------------------------


def _visibility_out(raw: Optional[str]) -> Optional[Dict[str, Any]]:
    """visibility_json → 出参（解析失败按 None=全量）；None=全量下发。"""
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _visibility_json(visibility: Optional[dict]) -> Optional[str]:
    """入参 → 落库 JSON；None=全量；非法结构（缺 user_ids 或非整数列表）40001。"""
    if visibility is None:
        return None
    ids = (visibility or {}).get("user_ids")
    if not isinstance(ids, list) or not all(
        isinstance(v, int) and not isinstance(v, bool) for v in ids
    ):
        raise BizError(BizCode.PARAM_INVALID, "visibility.user_ids 必须为用户 id 整数数组")
    if not ids:
        return None  # 空名单=全量
    return json.dumps({"user_ids": ids}, ensure_ascii=False)


def mcp_server_out(srv: McpServer) -> Dict[str, Any]:
    """MCP 服务器对象输出（契约 §7.7 列表项口径；永不含凭证，仅 has_auth 布尔）。"""
    return {
        "id": srv.id,
        "code": srv.code,
        "name": srv.name,
        "endpoint": srv.endpoint,
        "status": srv.status,
        "last_test_at": iso_z(srv.last_test_at),
        "last_error": srv.last_error,
        "has_auth": bool(srv.auth_json_encrypted),
        "tool_count": _tool_count(srv),
        "visibility": _visibility_out(srv.visibility_json),
        "created_at": iso_z(srv.created_at),
        "updated_at": iso_z(srv.updated_at),
    }


def _tool_count(srv: McpServer) -> Optional[int]:
    """缓存工具数（2026-10-16 能力目录改版补的只读透出，卡片 meta 槽用）。

    只读 tools_json 缓存列，绝不在列表里触发网络探测；从未拉过清单 → None，
    不能回落 0——那会把「还没探测」显示成「这个服务器没有工具」。
    """
    if not srv.tools_json:
        return None
    try:
        tools = json.loads(srv.tools_json)
    except (ValueError, TypeError):
        return None
    return len(tools) if isinstance(tools, list) else None


def _get_srv_or_404(db: Session, srv_id: int) -> McpServer:
    srv = db.get(McpServer, srv_id)
    if srv is None or srv.tenant_id != 1:
        raise BizError(BizCode.NOT_FOUND, "MCP 服务器不存在", 404)
    return srv


# ---------------------------------------------------------------------------
# 凭证加解密（DPAPI 信封，明文仅内存）
# ---------------------------------------------------------------------------


def _encrypt_auth(auth: McpAuthIn) -> str:
    plain = json.dumps(auth.model_dump(), ensure_ascii=False)
    try:
        return protect(plain.encode("utf-8"))
    except DpapiError as exc:
        logger.error("DPAPI 加密失败（不含密钥材料）：%s", exc)
        raise BizError(BizCode.INTERNAL_ERROR, "凭据加密失败，请联系管理员", 500) from exc
    finally:
        plain = ""


def _decrypt_auth(srv: McpServer) -> Optional[Dict[str, Any]]:
    """取回 auth dict（连通探测用，仅内存）。无凭证返回 None；解密失败抛 DpapiError。"""
    if not srv.auth_json_encrypted:
        return None
    plain = unprotect(srv.auth_json_encrypted)
    try:
        return json.loads(plain.decode("utf-8"))
    finally:
        plain = b""


# ---------------------------------------------------------------------------
# 查询
# ---------------------------------------------------------------------------


def list_servers(db: Session) -> List[Dict[str, Any]]:
    """MCP 服务器列表（纯读缓存列，不触发测试）。"""
    items = list(
        db.scalars(select(McpServer).where(McpServer.tenant_id == 1).order_by(McpServer.id)).all()
    )
    return [mcp_server_out(srv) for srv in items]


# ---------------------------------------------------------------------------
# CRUD
# ---------------------------------------------------------------------------


def create_server(
    db: Session, payload: McpServerIn, operator_id: int, operator: str, ip: str
) -> Dict[str, Any]:
    """新建 MCP 服务器：code 唯一（40901）；auth → DPAPI 信封落库；status=unconfigured。"""
    exists = db.scalar(
        select(McpServer).where(McpServer.tenant_id == 1, McpServer.code == payload.code)
    )
    if exists is not None:
        raise BizError(BizCode.UNIQUE_CONFLICT, "编码已存在", 409)

    encrypted = _encrypt_auth(payload.auth) if payload.auth is not None else None
    srv = McpServer(
        code=payload.code,
        name=payload.name,
        endpoint=payload.endpoint,
        auth_json_encrypted=encrypted,
        visibility_json=_visibility_json(getattr(payload, "visibility", None)),
        status="unconfigured",
    )
    db.add(srv)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise BizError(BizCode.UNIQUE_CONFLICT, "编码已存在", 409) from exc
    write_audit(
        db,
        action="mcp.create",
        user_id=operator_id,
        target=f"mcp_server:{srv.code}",
        detail={
            "mcp_id": srv.id,
            "code": srv.code,
            "name": srv.name,
            "endpoint": srv.endpoint,
            "has_auth": bool(encrypted),
            "operator": operator,
        },
        ip=ip,
    )
    db.commit()
    return mcp_server_out(srv)


def update_server(
    db: Session, srv_id: int, payload: McpServerUpdateIn, operator_id: int, operator: str, ip: str
) -> Dict[str, Any]:
    """编辑 MCP 服务器：code 不可改；auth 缺省=保持/显式 null=清除/显式对象=重置；
    endpoint 或 auth 变更 → status 复位 unconfigured + 懒心跳列与工具缓存清空。"""
    srv = _get_srv_or_404(db, srv_id)
    data = payload.model_dump(exclude_unset=True)

    changed_fields: List[str] = []
    for field_name in ("name", "endpoint"):
        if field_name not in data or data[field_name] is None:
            continue
        if getattr(srv, field_name) != data[field_name]:
            setattr(srv, field_name, data[field_name])
            changed_fields.append(field_name)

    if "visibility" in data:
        new_vis = _visibility_json(data["visibility"])
        if srv.visibility_json != new_vis:
            srv.visibility_json = new_vis
            changed_fields.append("visibility")

    auth_changed = False
    auth_cleared = False
    if "auth" in data:
        if data["auth"] is None:
            if srv.auth_json_encrypted:
                srv.auth_json_encrypted = None
                auth_changed = True
                auth_cleared = True
        else:
            srv.auth_json_encrypted = _encrypt_auth(McpAuthIn(**data["auth"]))
            auth_changed = True

    # endpoint/auth 变更 → 状态复位 + 懒心跳列与工具缓存清空（D3-3 同口径）
    if "endpoint" in changed_fields or auth_changed:
        srv.status = "unconfigured"
        srv.last_test_at = None
        srv.last_error = None
        srv.tools_json = None

    srv.updated_at = utcnow()
    write_audit(
        db,
        action="mcp.update",
        user_id=operator_id,
        target=f"mcp_server:{srv.code}",
        detail={
            "mcp_id": srv.id,
            "changed_fields": changed_fields,
            "auth_reset": auth_changed and not auth_cleared,
            "auth_cleared": auth_cleared,
            "operator": operator,
        },
        ip=ip,
    )
    db.commit()
    return mcp_server_out(srv)


def delete_server(db: Session, srv_id: int, operator_id: int, operator: str, ip: str) -> None:
    """删除 MCP 服务器（物理删除）。"""
    srv = _get_srv_or_404(db, srv_id)
    code = srv.code
    db.delete(srv)
    write_audit(
        db,
        action="mcp.delete",
        user_id=operator_id,
        target=f"mcp_server:{code}",
        detail={"mcp_id": srv_id, "code": code, "operator": operator},
        ip=ip,
    )
    db.commit()


# ---------------------------------------------------------------------------
# 连通测试（D10-16：协议级 initialize 探测，5s 护栏 + 懒心跳回写）
# ---------------------------------------------------------------------------


def test_connection(
    db: Session, srv_id: int, operator_id: int, operator: str, ip: str
) -> Dict[str, Any]:
    """连通测试：initialize 握手；成功/失败均回写 status/last_test_at/last_error；
    失败四分类脱敏文案透出，原始错误仅进服务端日志；响应体 {ok} / {ok, reason}。"""
    srv = _get_srv_or_404(db, srv_id)
    try:
        auth = _decrypt_auth(srv)
    except DpapiError as exc:
        # 账户上下文失配（R1 缓释同口径）：按 auth_failed 兜底不显性崩溃，日志不含密文
        logger.error("MCP 服务器 %s 凭据解密失败（须以服务同账户重置凭据）：%s", srv.code, exc)
        result = mcp_probe.ProbeResult(
            ok=False,
            reason_code=mcp_probe.REASON_AUTH_FAILED,
            reason=mcp_probe.REASON_TEXT[mcp_probe.REASON_AUTH_FAILED],
        )
    else:
        result = mcp_probe.probe_initialize(srv.endpoint, mcp_probe.build_auth_headers(auth))

    # OAuth 凭证过期自动刷新（连接器通道）：auth_failed 且信封含 refresh_token
    # 时尝试刷新后重探一次（mcp_connector 惰性导入防环）
    if not result.ok and result.reason_code == mcp_probe.REASON_AUTH_FAILED:
        from app.services import mcp_connector

        if mcp_connector.try_refresh(db, srv):
            auth = _decrypt_auth(srv)
            result = mcp_probe.probe_initialize(srv.endpoint, mcp_probe.build_auth_headers(auth))

    srv.status = "connected" if result.ok else "error"
    srv.last_test_at = utcnow()
    srv.last_error = None if result.ok else result.reason
    srv.updated_at = utcnow()
    write_audit(
        db,
        action="mcp.test",
        user_id=operator_id,
        target=f"mcp_server:{srv.code}",
        detail={
            "mcp_id": srv.id,
            "success": result.ok,
            "latency_ms": result.latency_ms,
            "reason_code": result.reason_code,
            "operator": operator,
        },
        ip=ip,
    )
    db.commit()
    if result.ok:
        return {"ok": True}
    return {"ok": False, "reason": result.reason}


# ---------------------------------------------------------------------------
# 工具清单（R10-19：tools/list 同通道拉取并缓存 tools_json；写类不注册归 T27）
# ---------------------------------------------------------------------------


def list_tools(db: Session, srv_id: int) -> Dict[str, Any]:
    """拉取工具清单：tools/list 实时拉取（5s 护栏）→ readonly 启发标注 → 缓存 tools_json。

    拉取失败 → 40001（脱敏 reason 内联，不新增错误码）。
    """
    srv = _get_srv_or_404(db, srv_id)
    try:
        auth = _decrypt_auth(srv)
    except DpapiError as exc:
        logger.error("MCP 服务器 %s 凭据解密失败：%s", srv.code, exc)
        raise BizError(BizCode.PARAM_INVALID, "凭据不可用，请重新保存凭证", 400) from exc

    result = mcp_probe.fetch_tools(srv.endpoint, mcp_probe.build_auth_headers(auth))
    if not result.ok:
        raise BizError(BizCode.PARAM_INVALID, f"工具清单拉取失败：{result.reason}", 400)

    tools = [
        {
            "name": str(tool.get("name", "")),
            "description": tool.get("description"),
            "readonly": mcp_probe.is_readonly_tool(
                str(tool.get("name", "")), tool.get("description")
            ),
            # #127：inputSchema 随缓存落库（对话链路菜单组装用；非 dict 存 None，
            # 组装侧回退空 schema——旧缓存行无此键同样回退，重新拉取即补齐）
            "input_schema": tool.get("inputSchema") if isinstance(tool.get("inputSchema"), dict) else None,
        }
        for tool in result.tools
        if isinstance(tool, dict)
    ]
    srv.tools_json = json.dumps(tools, ensure_ascii=False)
    srv.updated_at = utcnow()
    db.commit()
    return {"tools": tools}
