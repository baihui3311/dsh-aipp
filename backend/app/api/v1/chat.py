"""对话与会话管理接口（契约 7.2/7.3）。

T02：POST /chat/completions —— SSE 流式对话。
T03：会话管理 6 接口（列表/详情/消息分页/重命名/删除/置顶）。

口径：
- 全接口挂 require_perm("agent:chat")，无权限点 → 40301
- 流开始前的校验失败（40102/40301/40001/40304/40401/42901）走既有 JSON 信封（非 SSE）；
  流开始后的错误只走 error 事件（50301/50000，共享约定 8）
- 响应头：Content-Type: text/event-stream; charset=utf-8、Cache-Control: no-cache、
  X-Accel-Buffering: no（防代理缓冲，风险 R1；ARR 适配留迭代 4）
- 对话限流独立桶 rl:chat:{sub} 30 次/分由 RateLimitMiddleware 承载（D2-7）
- 会话归属：非本人/已删除/不存在一律 40401（不暴露存在性）
- 迭代 10 / T10（§7.12）：SSE confirm 确认卡片事件由 chat_service.stream_chat
  在工具轮内下发（事件类型 confirm，字段含 command_id/scene_code/title/params/
  preview/expire_at/confirm_token/message_id）；本文件新增 PUT 卡片回执端点
  （确认/取消后卡片就地更新为终态 status/result，confirm_token 剥离作废）
"""
import json
import logging
from typing import Literal, Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.core.database import get_db
from app.core.deps import CurrentUser, require_perm
from app.core.errors import BizCode, BizError
from app.core.config import settings
from app.schemas.chat import (
    AdminSessionDetailOut,
    AdminSessionListOut,
    ArtifactListOut,
    ArtifactOut,
    ChatSendIn,
    MessageListOut,
    PinIn,
    RewindIn,
    SessionListOut,
    SessionOut,
    SessionRenameIn,
)
from app.schemas.common import Res, ok
from app.services import artifact_export, artifact_service, asr_service, chat_service, session_service

router = APIRouter(prefix="/chat", tags=["chat"])

logger = logging.getLogger(__name__)


def _ip(request: Request) -> str:
    """客户端 IP（审计用）。"""
    return request.client.host if request.client else "unknown"


@router.post("/completions", summary="发起对话（SSE 流式）")
async def chat_completions(
    payload: ChatSendIn,
    user: CurrentUser = Depends(require_perm("agent:chat")),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    """发起一轮对话：流前校验（JSON 信封）→ SSE 流（delta/done/error + 15s 心跳）。"""
    # 流前校验链 + 会话创建 + user 消息落库（失败抛 BizError → JSON 信封）
    # prepare_chat 为同步 DB 编排（含 KB RAG 注入最长 3s 护栏），线程池执行避免阻塞事件循环
    prepared = await run_in_threadpool(chat_service.prepare_chat, db, user, payload)
    return StreamingResponse(
        chat_service.stream_chat(prepared),
        media_type="text/event-stream",  # Starlette 自动补 ; charset=utf-8
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/transcribe", summary="语音转写（本地 faster-whisper ASR）")
async def transcribe_audio(
    request: Request,
    user: CurrentUser = Depends(require_perm("agent:chat")),
) -> Res[dict]:
    """录音字节 → 转写文本（2026-10-17 录音入口）。

    - 原始字节体（Content-Type 不限），容器格式经 ?ext=（webm/mp3/wav/m4a/ogg）
    - asr_enabled=false → 50301（前端按钮隐藏，端点兜底）
    - 大小闸 asr_max_upload_mb；转写/模型加载失败 50000（原始异常只进日志）
    """
    if not settings.asr_enabled:
        raise BizError(BizCode.LLM_UNAVAILABLE, "语音转写未启用", 503)
    body = await request.body()
    if not body:
        raise BizError(BizCode.PARAM_INVALID, "音频内容为空", 400)
    max_bytes = settings.asr_max_upload_mb * 1024 * 1024
    if len(body) > max_bytes:
        raise BizError(
            BizCode.PARAM_INVALID,
            f"音频过大（>{settings.asr_max_upload_mb}MB）", 400,
        )
    ext = (request.query_params.get("ext") or "webm").lower()
    try:
        result = await run_in_threadpool(asr_service.transcribe, body, ext)
    except asr_service.AsrError as exc:
        logger.warning("ASR 转写失败（user=%s）：%s", user.id, exc)
        raise BizError(BizCode.INTERNAL_ERROR, "语音转写失败，请重试", 500) from exc
    return ok(result)


@router.get("/local-bridge/status", summary="桌面客户端文件代理连接状态（2.1.55 方案A阶段1）")
def local_bridge_status(user: CurrentUser = Depends(require_perm("agent:chat"))) -> dict:
    """当前登录用户的桌面客户端是否已建立文件代理长连接（前端状态徽标用）。"""
    from app.services import local_bridge

    return ok({"connected": local_bridge.is_connected(user.id)})


@router.post("/attachments/upload", summary="附件实体上传（单文件落盘，返回服务端路径）")
async def upload_attachment(
    request: Request,
    user: CurrentUser = Depends(require_perm("agent:chat")),
) -> Res[dict]:
    """非文本白名单文件实体上传（2026-10-19 口径「只落盘给路径」）。

    - 原始字节体（Content-Type 不限），原始文件名经 ?filename=（URL 编码）
    - 大小闸 attach_upload_max_mb（默认 20MB）；空体 40001
    - 落盘 {ATTACH_UPLOAD_DIR|REPO_ROOT}/uploads/{yyyyMM}/{uuid8}_{安全基名}
    - 返回服务端绝对路径：前端写进「文件引用」条目，模型直接调 read_local_file
      读取（docx/doc 服务端解析文本），不再向用户询问本机路径
    """
    body = await request.body()
    if not body:
        raise BizError(BizCode.PARAM_INVALID, "文件内容为空", 400)
    max_bytes = settings.attach_upload_max_mb * 1024 * 1024
    if len(body) > max_bytes:
        raise BizError(
            BizCode.PARAM_INVALID,
            f"文件过大（>{settings.attach_upload_max_mb}MB）", 400,
        )
    raw_name = request.query_params.get("filename") or "file"
    from app.services import attach_upload_service

    try:
        result = await run_in_threadpool(
            attach_upload_service.save_upload, body, raw_name,
        )
    except OSError as exc:
        logger.warning("附件落盘失败（user=%s）：%s", user.id, exc)
        raise BizError(BizCode.INTERNAL_ERROR, "文件保存失败，请重试", 500) from exc
    return ok(result)

@router.get(
    "/artifacts",
    response_model=Res[ArtifactListOut],
    summary="本人工件清单（摘要分页，2026-09-11 / 024 批次5②）",
)
def list_artifacts(
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=100),
    user: CurrentUser = Depends(require_perm("agent:chat")),
    db: Session = Depends(get_db),
) -> dict:
    """本人 artifact 清单（含附件直通 kind='file'，ADK save_input_blobs_as_artifacts 对照）：
    artifact→session 归属 join（active 口径同 get_owned），id 倒序；摘要不含全量数据，
    全量走 GET /chat/artifacts/{artifact_id}。"""
    return ok(artifact_service.list_for_user(db, user, page=page, size=size))


@router.get(
    "/artifacts/{artifact_id}",
    response_model=Res[ArtifactOut],
    summary="拉取结构化产物全量（live 渲染用）",
)
def get_artifact(
    artifact_id: int,
    user: CurrentUser = Depends(require_perm("agent:chat")),
    db: Session = Depends(get_db),
) -> dict:
    """artifact 全量拉取（D4-8 live 路径：SSE artifact 事件只带摘要，前端凭 id 拉全量）。

    校验链（D8-9a 补遗，方案 A）：api 层 require_perm("agent:chat") 使用点 → 40301；
    服务层归属校验（artifact→session→user 非本人）→ 40401（不暴露存在性，在先）；
    数据授权闸（datasource:read 或该会话 agent 使用点任一点）→ 无点 40301。
    """
    return ok(artifact_service.get_owned(db, user, artifact_id))


@router.get(
    "/artifacts/{artifact_id}/export",
    summary="产物导出为文件（html/xlsx/docx/pptx，迭代 11）",
)
def export_artifact(
    artifact_id: int,
    format: str = Query(..., description="导出格式：html / xlsx / docx / pptx"),
    user: CurrentUser = Depends(require_perm("agent:chat")),
    db: Session = Depends(get_db),
) -> Response:
    """产物下载：校验链与 get_artifact 完全同口径（get_owned 复用）。

    文件名 = 中文标题安全化 + 时间戳；Content-Disposition 双写
    （ASCII fallback + RFC 5987 filename* 保中文，与审计导出先例一致）。
    """
    content, filename, media = artifact_export.export(db, user, artifact_id, format)
    ascii_fallback = filename.encode("ascii", "ignore").decode() or "artifact"
    return Response(
        content=content,
        media_type=media,
        headers={
            "Content-Disposition": (
                f'attachment; filename="{ascii_fallback}"; '
                f"filename*=UTF-8''{quote(filename)}"
            )
        },
    )


@router.put(
    "/messages/{message_id}/command-receipt",
    summary="确认卡片就地更新为回执（迭代 10 / T10，§7.12）",
)
def update_command_receipt(
    message_id: int,
    user: CurrentUser = Depends(require_perm("agent:chat")),
    db: Session = Depends(get_db),
) -> dict:
    """确认/取消后将卡片消息 content_json 更新为终态（status/result）。

    终态由服务端按 write_command 库内事实派生（不信客户端提交的结果）；
    confirm_token 同步剥离（D10-17 用后作废）。未完结命令 → 40901；
    非本人会话/非发起人命令/非 confirm 消息 → 40401/40001；重复 PUT 幂等。
    """
    return ok(chat_service.apply_command_receipt(db, user, message_id))


# ---------------------------------------------------------------------------
# 会话管理（契约 7.3，T03）
# ---------------------------------------------------------------------------


@router.get("/sessions", response_model=Res[SessionListOut], summary="本人会话列表（置顶优先；q 标题搜索 + order + counts）")
def list_sessions(
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=100),
    q: Optional[str] = Query(default=None, max_length=100),
    order: Literal["updated_desc", "updated_asc", "created_desc", "created_asc"] = Query(default="updated_desc"),
    source: Optional[Literal["user", "task"]] = Query(default=None),
    pinned: Optional[bool] = Query(default=None),
    user: CurrentUser = Depends(require_perm("agent:chat")),
    db: Session = Depends(get_db),
) -> dict:
    """本人 active 会话列表：置顶优先 + 时间序（默认 updated_at 倒序）。

    2026-10-16 流水页目录改版 B1：q=标题 LIKE、order=四档时间序、source/pinned=页签过滤、
    counts=页签全局计数（与列表同 WHERE、不含页签维度）。
    """
    return ok(session_service.list_sessions(db, user, page, size, q, order, source, pinned))


@router.get("/sessions/{session_id}", response_model=Res[SessionOut], summary="会话详情（续聊进入）")
def get_session(
    session_id: int,
    user: CurrentUser = Depends(require_perm("agent:chat")),
    db: Session = Depends(get_db),
) -> dict:
    """会话详情（agent_status 供"已下线仅供回看"横幅）。40401：非本人/已删除/不存在。"""
    return ok(session_service.get_session_detail(db, user, session_id))


@router.get(
    "/sessions/{session_id}/messages",
    response_model=Res[MessageListOut],
    summary="消息分页回放（先最近 20 条，上拉加载更早）",
)
def list_messages(
    session_id: int,
    before_seq: Optional[int] = Query(default=None),
    size: int = Query(default=20, ge=1, le=100),
    user: CurrentUser = Depends(require_perm("agent:chat")),
    db: Session = Depends(get_db),
) -> dict:
    """消息分页：无 before_seq 取最新 size 条；有则取 seq < before_seq 的最近 size 条，响应正序。"""
    return ok(session_service.list_messages(db, user, session_id, before_seq, size))


@router.put("/sessions/{session_id}", response_model=Res[SessionOut], summary="重命名会话")
def rename_session(
    session_id: int,
    payload: SessionRenameIn,
    request: Request,
    user: CurrentUser = Depends(require_perm("agent:chat")),
    db: Session = Depends(get_db),
) -> dict:
    """重命名（trim 1~200 字，40001）；审计 session.rename。"""
    return ok(session_service.rename_session(db, user, session_id, payload.title, _ip(request)))


@router.delete("/sessions/{session_id}", summary="删除会话（软删，消息物理保留）")
def delete_session(
    session_id: int,
    request: Request,
    user: CurrentUser = Depends(require_perm("agent:chat")),
    db: Session = Depends(get_db),
) -> dict:
    """软删 status='deleted'（用户拍板①）；审计 session.delete；此后该 id 全接口 40401。"""
    session_service.delete_session(db, user, session_id, _ip(request))
    return ok(None)


@router.put("/sessions/{session_id}/pin", response_model=Res[SessionOut], summary="置顶/取消置顶")
def pin_session(
    session_id: int,
    payload: PinIn,
    request: Request,
    user: CurrentUser = Depends(require_perm("agent:chat")),
    db: Session = Depends(get_db),
) -> dict:
    """置顶/取消置顶；审计 session.pin。"""
    return ok(session_service.pin_session(db, user, session_id, payload.is_pinned, _ip(request)))


@router.put(
    "/sessions/{session_id}/rewind",
    response_model=Res[SessionOut],
    summary="轮级撤回（ADK rewind 对照，2026-09-11）",
)
def rewind_session(
    session_id: int,
    payload: RewindIn,
    request: Request,
    user: CurrentUser = Depends(require_perm("agent:chat")),
    db: Session = Depends(get_db),
) -> dict:
    """撤回指定用户消息及其后全部消息（chat_message.hidden 行级墓碑，消息物理保留非破坏性）。

    目标行须为本会话 user/text 且未撤回（已撤回段不可再撤）→ 40001；
    摘要边界被覆盖时全量回退；审计 session.rewind。
    """
    return ok(session_service.rewind_session(db, user, session_id, payload.before_seq, _ip(request)))


@router.get("/sessions/{session_id}/export", summary="会话导出 JSON（2026-09-11）")
def export_session(
    session_id: int,
    user: CurrentUser = Depends(require_perm("agent:chat")),
    db: Session = Depends(get_db),
) -> Response:
    """本人会话导出：元信息 + 可见消息全量（撤回段不导出），文本面过 redact 脱敏管道。"""
    payload = session_service.export_session(db, user, session_id)
    filename = f"会话导出-{payload['session']['id']}-{payload['session']['updated_at'][:10]}.json"
    ascii_fallback = f"session-{payload['session']['id']}.json"
    return Response(
        content=json.dumps(payload, ensure_ascii=False, indent=2),
        media_type="application/json; charset=utf-8",
        headers={
            "Content-Disposition": (
                f'attachment; filename="{ascii_fallback}"; '
                f"filename*=UTF-8''{quote(filename)}"
            )
        },
    )


# ---------------------------------------------------------------------------
# 管理面只读会话查看器（024 批次5③，require_perm("session:read")；
# 与用户侧 require_perm("agent:chat") 物理隔离，跨用户只读审计视图）
# ---------------------------------------------------------------------------

_AdminPerm = require_perm("session:read")


@router.get(
    "/admin/sessions",
    response_model=Res[AdminSessionListOut],
    summary="管理面：全租户会话列表（session:read）",
)
def admin_list_sessions(
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=100),
    keyword: Optional[str] = Query(default=None, description="模糊匹配标题/用户名"),
    user: CurrentUser = Depends(_AdminPerm),
    db: Session = Depends(get_db),
) -> dict:
    """跨用户会话列表（join sys_user 带用户名，updated_at 倒序，含已删除会话）。"""
    return ok(session_service.admin_list_sessions(db, user, page=page, size=size, keyword=keyword))


@router.get(
    "/admin/sessions/{session_id}",
    response_model=Res[AdminSessionDetailOut],
    summary="管理面：会话原始详情（原始消息流+meta，session:read）",
)
def admin_session_detail(
    session_id: int,
    user: CurrentUser = Depends(_AdminPerm),
    db: Session = Depends(get_db),
) -> dict:
    """只读审计视图：全部消息行（含撤回墓碑行 hidden=true）+ meta_json 原样，
    不做出站脱敏（管理面为原始数据审计口径；用户侧导出仍走 redact 管道）。"""
    return ok(session_service.admin_session_detail(db, user.tenant_id, session_id))
