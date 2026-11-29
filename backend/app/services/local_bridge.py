"""桌面客户端本地文件代理桥（2.1.55，本机 Agent 改造方案A·阶段1）。

控制面留服务器，read_local_file 的磁盘执行派发给当前发言用户的桌面客户端
（Electron 主进程经 WS 长连接注册，token 鉴权）。一用户允许多端同时在线
（不同电脑各挂各的客户端，互不干扰），派发走最近注册的连接；早期「一用户
一连接互踢」设计在多端/测试同账号场景会引发重连风暴（2026-10-20 实证），
已改为多连接共存。
客户端离线 → 调用方回退服务器本机执行（存量行为零漂移）；bridge 已派发但
超时 → 返回超时结构（不回退——用户机器路径在服务器上必然读不到，回退只会
报「路径不存在」死胡同，会话 3266/3267 实证）。

协议：
- 握手：GET /api/v1/ws/local-bridge?token=<access_token>（WS 握手带不了
  Authorization 头，token 走 query；校验口径与 get_current_user 同源）；
- 服务端 → 客户端：{"type":"tool_call","id":..,"tool":"read_local_file","args":{..}}；
- 客户端 → 服务端：{"type":"tool_result","id":..,"result":{..resolve 形状..}}。

batch 缓存：镜像 local_file_service.batch_tree 的「签名未变零解析」语义——
客户端全量解析结果按 (session_id, path) 缓存 TTL 900s，cursor/自动续读的
翻页调用直接吃缓存（免每页重派发全目录解析与全量回传）。
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

# 一用户多端共存（append-only，末位=最近注册；派发优先走最近端）
_connections: Dict[int, List[Any]] = {}
# 在飞派发请求：request id → Future（tool_result 回填）
_pending: Dict[str, "asyncio.Future[Optional[dict]]"] = {}

# batch 翻页缓存（客户端全量解析结果；key=(session_id, path)，TTL 对齐 _BATCH_RESUME）
_BATCH_BRIDGE_CACHE: Dict[Tuple[int, str], Dict[str, Any]] = {}
_BATCH_BRIDGE_TTL_SECONDS = 900.0
_BATCH_BRIDGE_MAX_ENTRIES = 16

# 单次派发执行超时（覆盖整目录 batch 全量解析；list/read 毫秒级同用此上限）
DISPATCH_TIMEOUT_SECONDS = 300.0

# 注册后此时长内即断开 ⇒ 判为短命连接并 WARN（现场「连上即断」重连循环的识别位）
_SHORT_LIVED_SECONDS = 2.0


def is_connected(user_id: int) -> bool:
    """该用户桌面客户端 bridge 是否在线（至少一端）。"""
    return bool(_connections.get(user_id))


def status() -> Dict[str, Any]:
    """状态汇总（状态接口/巡检用）：在线用户数与连接明细。"""
    return {
        "connected_users": sorted(_connections.keys()),
        "count": len(_connections),
        "connections": sum(len(v) for v in _connections.values()),
    }


async def register(user_id: int, ws: Any) -> None:
    """注册连接（多端共存：同用户的新连接直接追加，互不踢）。"""
    conns = _connections.setdefault(user_id, [])
    if not any(c is ws for c in conns):
        conns.append(ws)
    ws._m10_registered_at = time.monotonic()
    logger.info("local_bridge: user=%s 客户端文件代理已连接（在线端数=%s）", user_id, len(conns))


def unregister(user_id: int, ws: Any) -> None:
    """摘除指定连接（幂等；不影响该用户其余在线端）。"""
    conns = _connections.get(user_id)
    if conns is None:
        return
    remaining = [c for c in conns if c is not ws]
    if len(remaining) != len(conns):
        started = getattr(ws, "_m10_registered_at", None)
        life = round(time.monotonic() - started, 3) if started else None
        logger.info(
            "local_bridge: user=%s 客户端文件代理已断开（剩余端数=%s）", user_id, len(remaining))
        if life is not None and life < _SHORT_LIVED_SECONDS:
            # 现场定位「连上即断」死循环：注册后秒级即断的多半是客户端主动拆桥
            peer = getattr(ws, "client", None)
            logger.warning(
                "local_bridge: user=%s 短命连接 %.3fs 即断开（对端=%s），"
                "疑似客户端拆桥循环，请查客户端 userData/m10-bridge.log",
                user_id, life, peer[0] if isinstance(peer, tuple) else peer)
    if remaining:
        _connections[user_id] = remaining
    else:
        _connections.pop(user_id, None)


async def dispatch(user_id: int, tool: str, args: Dict[str, Any]) -> Optional[dict]:
    """派发工具调用给该用户的客户端，等待回传 resolve 形状结果。

    从最近注册的连接起逐个尝试发送；发送失败（连接已死）摘除该端并尝试
    上一端，全部失败按离线处理。返回 None = 离线/发送失败/客户端未回（超时）
    ——调用方按需回退或回填超时。
    """
    conns = list(reversed(_connections.get(user_id) or []))
    if not conns:
        return None
    req_id = uuid.uuid4().hex
    payload = json.dumps(
        {"type": "tool_call", "id": req_id, "tool": tool, "args": args},
        ensure_ascii=False,
    )
    # 在飞登记必须先于发送：客户端（含同步回填的测试假端）可能在 send_text
    # 返回前就回 tool_result，后登记会让 settle 扑空、请求白等到超时
    fut: "asyncio.Future[Optional[dict]]" = asyncio.get_running_loop().create_future()
    _pending[req_id] = fut
    sent = False
    for ws in conns:
        try:
            await ws.send_text(payload)
            sent = True
            break
        except Exception as e:  # noqa: BLE001 - 该端已死，摘除后试上一端
            logger.warning("local_bridge: user=%s 派发发送失败（%s），换上一端", user_id, e)
            unregister(user_id, ws)
    if not sent:
        _pending.pop(req_id, None)
        return None
    try:
        return await asyncio.wait_for(fut, DISPATCH_TIMEOUT_SECONDS)
    except (asyncio.TimeoutError, TimeoutError):
        logger.warning("local_bridge: user=%s 派发超时（%.0fs）", user_id, DISPATCH_TIMEOUT_SECONDS)
        return None
    finally:
        _pending.pop(req_id, None)


def settle(req_id: str, result: Optional[dict]) -> bool:
    """客户端回传结果落 Future（非在飞 id/已收口 → False，调用方忽略即可）。"""
    fut = _pending.get(req_id)
    if fut is None or fut.done():
        return False
    fut.set_result(result)
    return True


def _cache_get(key: Tuple[int, str]) -> Optional[dict]:
    hit = _BATCH_BRIDGE_CACHE.get(key)
    if hit and time.monotonic() - hit["ts"] < _BATCH_BRIDGE_TTL_SECONDS:
        hit["ts"] = time.monotonic()
        return hit["data"]
    return None


def _cache_put(key: Tuple[int, str], data: dict) -> None:
    if len(_BATCH_BRIDGE_CACHE) >= _BATCH_BRIDGE_MAX_ENTRIES:
        _BATCH_BRIDGE_CACHE.pop(next(iter(_BATCH_BRIDGE_CACHE)))
    _BATCH_BRIDGE_CACHE[key] = {"ts": time.monotonic(), "data": data}


async def resolve_via_bridge(
    user_id: int, session_id: int, args: Dict[str, Any]
) -> Tuple[Optional[dict], str]:
    """read_local_file 经 bridge 执行的编排入口（阶段1）。

    返回 (result, source)：
    - (resolve形状dict, "bridge") —— 客户端执行成功（含客户端结构化错误，如路径不存在）；
    - (None, "offline") —— 客户端离线（调用方回退服务器本机执行）；
    - ({"status":"error",...}, "bridge_timeout") —— 已派发但超时（不回退，回填人话错误）。
    batch 翻页（缓存命中）零派发直接回缓存。
    """
    if not is_connected(user_id):
        return None, "offline"
    path = str(args.get("path") or "")
    mode = str(args.get("mode") or "auto")
    if mode == "batch":
        key = (int(session_id or 0), path)
        cached = _cache_get(key)
        if cached is not None:
            return cached, "bridge"
    result = await dispatch(user_id, "read_local_file", args)
    if result is None:
        if is_connected(user_id):
            return {"status": "error", "path": path,
                    "message": "客户端文件代理执行超时（可能正在解析大目录），请稍后重试"}, "bridge_timeout"
        return None, "offline"
    if mode == "batch" and result.get("status") == "ok":
        _cache_put((int(session_id or 0), path), result)
    return result, "bridge"


async def write_via_bridge(user_id: int, args: Dict[str, Any]) -> Tuple[Optional[dict], str]:
    """write_local_file 经 bridge 执行的编排入口（阶段2，写前确认弹窗在客户端）。

    返回 (result, source)：
    - (write形状dict, "bridge") —— 客户端经用户确认后落盘（含拒绝/校验错误的结构化结果）；
    - (None, "offline") —— 客户端离线（调用方回退服务器本机写入）；
    - ({"status":"error",...}, "bridge_timeout") —— 已派发但超时（不回退）。

    超时绝不回退服务器写：弹窗可能仍在等用户点「允许」，此刻回退会在用户
    机器与服务器各落一份，造成双写。拒绝（denied=true）原样透传给模型。
    """
    if not is_connected(user_id):
        return None, "offline"
    path = str(args.get("path") or "")
    result = await dispatch(user_id, "write_local_file", args)
    if result is None:
        if is_connected(user_id):
            return {"status": "error", "denied": False, "path": path,
                    "message": "客户端文件代理写入超时（确认弹窗可能仍在等待用户操作），"
                               "请稍后重试或提示用户查看桌面客户端弹窗"}, "bridge_timeout"
        return None, "offline"
    return result, "bridge"
