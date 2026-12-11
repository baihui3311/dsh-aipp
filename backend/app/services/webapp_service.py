"""网页小程序服务（迭代 11 起）。

职责：
- publish_webapp：对话报告卡「发布」→ artifact kind='report' 校验 → html 快照落库
  （复用 artifact_service.get_owned 归属与数据授权链：发布者=会话本人，天然通过；
  非本人/无数据授权的产物 40401/40301 拒绝）。发布即固化快照，产物后续更新需重新发布
- list_webapps / get_webapp / update_webapp / delete_webapp：管理面 CRUD
  （列表/改/删挂 webapp:manage；详情挂 agent:chat 登录即可看——全屏页 /webapp/{id} 直连）
- webapp_file 数据文件（迭代 12 / 018 DDL）：render_data_file（JSONP 形态纯函数）+
  upsert_webapp_file（采集任务定时写，UQ 三元组，touch webapp.updated_at=版本水位）+
  get_webapp_file / files_brief（详情摘要与 /latest 端点装配）
- webapp_options：本人发布的小程序候选（采集任务绑定面，agent:chat 闸下限定
  created_by=本人，防写他人小程序的内容污染面）

口径：
- source_agent_code = 发布时 artifact 所属会话的 agent_code（血缘记录，弱引用）
- source_artifact_id 仅血缘追溯，artifact 删除不级联、不影响已发布小程序
- 发布成功自动绑定来源智能体（agent_webapp_binding，012 DDL；幂等 NOT EXISTS，
  来源 agent 已被删则跳过）——管理面 PUT /agents/{id} webapp_ids 可改绑/解绑
- webapp.updated_at 语义=版本水位：数据文件 upsert 后 touch（重命名不 touch）；
  全屏页轮询 /latest 变化后重组 srcdoc 实现在线刷新
- 数据文件内容形态（与前端/生成技能三方约定）：
  window.M10_DATA_FILES = window.M10_DATA_FILES || {};
  window.M10_DATA_FILES['<name>'] = {"meta":{...},"columns":[...],"rows":[...]};
- 审计：webapp.publish / webapp.update / webapp.delete / webapp.data_refresh
  （write_audit 同事务）
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.database import utcnow
from app.core.deps import CurrentUser
from app.core.errors import BizCode, BizError
from app.models.agent import Agent
from app.models.artifact import Artifact
from app.models.webapp import AgentWebAppBinding, WebApp, WebAppFile
from app.schemas.common import iso_z
from app.services import artifact_service
from app.services.audit_service import write_audit

__all__ = [
    "COLLECT_FILE_DEFAULT",
    "COLLECT_FILE_PATTERN",
    "delete_webapp",
    "files_brief",
    "get_webapp",
    "get_webapp_file",
    "latest",
    "list_webapps",
    "publish_webapp",
    "render_data_file",
    "update_webapp",
    "upsert_webapp_file",
    "webapp_options",
]

# 采集目标文件名约束（018）：小写字母数字开头，允许 . _ -，须 .js 结尾；
# 禁路径分隔符与大小写混排（前端同名约定一致），默认 data.js
COLLECT_FILE_DEFAULT = "data.js"
COLLECT_FILE_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]{0,89}\.js$")


def _load(db: Session, webapp_id: int) -> WebApp:
    row = db.get(WebApp, webapp_id)
    if row is None:
        raise BizError(BizCode.NOT_FOUND, "网页小程序不存在或已被删除", 404)
    return row


def _out(row: WebApp, *, with_html: bool = False) -> Dict[str, Any]:
    data: Dict[str, Any] = {
        "id": int(row.id),
        "title": row.title,
        "description": row.description,
        "source_agent_code": row.source_agent_code,
        "source_artifact_id": int(row.source_artifact_id) if row.source_artifact_id else None,
        "created_at": iso_z(row.created_at),
        "updated_at": iso_z(row.updated_at),
    }
    if with_html:
        data["html"] = row.html
    return data


def files_brief(db: Session, webapp_id: int) -> List[Dict[str, Any]]:
    """数据文件摘要（name/kind/provenance/updated_at，不含 content）：详情与 /latest 共用。"""
    rows = db.scalars(
        select(WebAppFile).where(
            WebAppFile.tenant_id == 1, WebAppFile.webapp_id == int(webapp_id)
        )
    ).all()
    return [
        {
            "name": r.name,
            "kind": r.kind,
            "provenance": getattr(r, "provenance", None) or "sample",
            "updated_at": iso_z(r.updated_at),
        }
        for r in rows
    ]


def latest(db: Session, webapp_id: int) -> Dict[str, Any]:
    """轻量版本载荷（GET /webapps/{id}/latest）：webapp 版本水位 + 文件时间戳映射。

    全屏页每 30s 轮询；updated_at 或任一文件时间戳变化 → 重取详情与数据文件
    重组 srcdoc（在线刷新协议，018 三方约定）。
    """
    row = _load(db, webapp_id)
    return {
        "id": int(row.id),
        "updated_at": iso_z(row.updated_at),
        "files": {f["name"]: f["updated_at"] for f in files_brief(db, webapp_id)},
    }


def render_data_file(
    name: str,
    *,
    view_name: str,
    columns: List[Dict[str, Any]],
    rows: List[List[Any]],
    truncated: bool,
    updated_at: str,
) -> str:
    """采集结果 → JSONP 赋值形态 JS 文本（018 三方约定，纯函数可单测）。

    ensure_ascii=True 全量 ASCII 转义 + '</' 改 '<\\/'（JSON 字符串内合法转义），
    杜绝内容破坏外层 <script> 注入（在线 srcdoc 内联与 file:// 外链同形态）。
    """
    payload = {
        "meta": {"updatedAt": updated_at, "view": view_name, "truncated": truncated},
        "columns": columns,
        "rows": rows,
        "row_count": len(rows),
    }
    body = json.dumps(payload, ensure_ascii=True).replace("</", "<\\/")
    return (
        "window.M10_DATA_FILES = window.M10_DATA_FILES || {};\n"
        f"window.M10_DATA_FILES[{json.dumps(name)}] = {body};\n"
    )


def render_adhoc_data_file(data: Any, updated_at: str, view_name: str = "adhoc",
                           provenance: str = "sample") -> str:
    """data 参数/定时采集 → JSONP 赋值形态 JS 文本（纯函数可单测）。

    统一形状 M10_DATA_FILES["data"] = {meta:{updatedAt,view,truncated,provenance}, data:<payload>}；
    provenance=数据血缘（P1-7：sample/api/erp），产物页 JS 可直接读 meta 展示口径；
    转义规则与 render_data_file 一致（ensure_ascii + '</'→'<\\/'），
    杜绝内容破坏外层 <script> 注入。
    """
    payload = {
        "meta": {"updatedAt": updated_at, "view": view_name, "truncated": False,
                 "provenance": provenance},
        "data": data,
    }
    body = json.dumps(payload, ensure_ascii=True, allow_nan=False).replace("</", "<\\/")
    return (
        "window.M10_DATA_FILES = window.M10_DATA_FILES || {};\n"
        'window.M10_DATA_FILES["data"] = ' + body + ";\n"
    )


def upsert_webapp_file(
    db: Session, webapp_id: int, name: str, content: str, provenance: str = "sample"
) -> WebAppFile:
    """采集结果落库（UQ 三元组 upsert）+ touch webapp.updated_at（版本水位）。

    provenance=数据血缘（P1-7）：sample=会话/界面手传、api=API 落库快照、
    erp=采集任务 ERP SQL——画廊徽标依据。调用方（task_executor 采集管线）
    保证 webapp 存在、name 已过 COLLECT_FILE_PATTERN；本函数不做审计。
    """
    ensure_provenance_column(db)
    row = db.scalar(
        select(WebAppFile).where(
            WebAppFile.tenant_id == 1,
            WebAppFile.webapp_id == int(webapp_id),
            WebAppFile.name == name,
        )
    )
    now = utcnow()
    if row is None:
        row = WebAppFile(tenant_id=1, webapp_id=int(webapp_id), name=name, content=content,
                         provenance=provenance)
        db.add(row)
    else:
        row.content = content
        row.updated_at = now
        row.provenance = provenance
    webapp = _load(db, int(webapp_id))
    webapp.updated_at = now
    db.flush()
    return row


_PROV_READY = False


def ensure_provenance_column(db: Session) -> None:
    """存量库补 provenance 列（P1-7 迁移）：幂等，PRAGMA 检查 + ALTER（进程内一次）。

    必须在启动时机调用（main lifespan）——模型已声明该列，读路径（files_brief
    的 SELECT 全列）在存量库上会 no such column，仅挂写路径覆盖不了。"""
    global _PROV_READY
    if _PROV_READY:
        return
    cols = {row[1] for row in db.execute(text("PRAGMA table_info(webapp_file)"))}
    if "provenance" not in cols:
        db.execute(text(
            "ALTER TABLE webapp_file ADD COLUMN provenance NVARCHAR(10) "
            "NOT NULL CONSTRAINT DF_webapp_file_prov DEFAULT ('sample')"))
        db.commit()
    _PROV_READY = True


def touch_webapp(db: Session, webapp_id: int) -> None:
    """仅刷新版本水位（updated_at），不动任何数据文件。

    无视图采集任务执行体（2026-09-23 视图选填）使用：任务照常调度产生运行记录，
    但不拉数不写文件，网页小程序内容保持不变。
    """
    webapp = _load(db, int(webapp_id))
    webapp.updated_at = utcnow()
    db.flush()


def get_webapp_file(db: Session, webapp_id: int, name: str) -> Dict[str, Any]:
    """单数据文件全文（挂 agent:chat，全屏页在线注入用；40401 不存在）。"""
    row = db.scalar(
        select(WebAppFile).where(
            WebAppFile.tenant_id == 1,
            WebAppFile.webapp_id == int(webapp_id),
            WebAppFile.name == name,
        )
    )
    if row is None:
        raise BizError(BizCode.NOT_FOUND, "数据文件不存在", 404)
    return {
        "name": row.name,
        "kind": row.kind,
        "content": row.content,
        "updated_at": iso_z(row.updated_at),
    }


def webapp_options(db: Session, user_id: int) -> List[Dict[str, Any]]:
    """本人发布的小程序候选（采集任务绑定面；created_by 收窄防内容污染面）。"""
    rows = db.scalars(
        select(WebApp).where(WebApp.tenant_id == 1, WebApp.created_by == int(user_id))
        .order_by(WebApp.id.desc())
    ).all()
    return [{"id": int(r.id), "title": r.title} for r in rows]


def list_webapps(
    db: Session,
    keyword: Optional[str],
    agent_code: Optional[str],
    page: int,
    size: int,
) -> dict:
    """分页列表（?keyword=&agent_code=，摘要不含 html）。"""
    stmt = select(WebApp).where(WebApp.tenant_id == 1)
    if agent_code:
        stmt = stmt.where(WebApp.source_agent_code == agent_code)
    if keyword:
        like = f"%{keyword.strip()}%"
        stmt = stmt.where(WebApp.title.like(like) | WebApp.description.like(like))
    total = db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one()
    rows = db.execute(
        stmt.order_by(WebApp.id.desc()).offset((page - 1) * size).limit(size)
    ).scalars().all()
    items = [_out(row) for row in rows]
    # 一次 GROUP BY 出整页的数据文件数（2026-10-16 能力目录改版：卡片「数据表 N」标签与
    # 有数据表/纯看板页签都要它。前端原先逐条问 GET /webapps/{id}/latest，
    # 一页 12 卡就是 12 次额外请求，会撞按路由分桶的限流）
    ids = [int(row.id) for row in rows]
    counts: Dict[int, int] = {}
    if ids:
        pairs = db.execute(
            select(WebAppFile.webapp_id, func.count())
            .where(WebAppFile.tenant_id == 1, WebAppFile.webapp_id.in_(ids))
            .group_by(WebAppFile.webapp_id)
        ).all()
        counts = {int(wid): int(n) for wid, n in pairs}
    for item in items:
        item["data_file_count"] = counts.get(item["id"], 0)
    return {"items": items, "total": total, "page": page, "size": size}


def publish_webapp(
    db: Session,
    *,
    artifact_id: int,
    title: Optional[str],
    description: Optional[str],
    user: CurrentUser,
    ip: Optional[str],
) -> dict:
    """报告产物发布为网页小程序（快照落库，发布即固化）。"""
    artifact = artifact_service.get_owned(db, user, artifact_id)
    if artifact.get("kind") != "report" or not artifact.get("html"):
        raise BizError(BizCode.PARAM_INVALID, "仅 HTML 报告产物可发布为网页小程序", 400)
    # 发布台版：artifact/session 域已下线，血缘仅保留 artifact 引用位
    row = WebApp(
        title=(title or artifact.get("title") or "未命名网页").strip()[:200] or "未命名网页",
        description=(description or "").strip()[:500] or None,
        source_agent_code=None,
        source_artifact_id=artifact_id,
        html=artifact["html"],
        created_by=user.id,
    )
    db.add(row)
    db.flush()
    # 自动绑定来源智能体（agent_webapp_binding，012 DDL；幂等：绑定已存在则跳过）
    source_agent_id: Optional[int] = None
    if row.source_agent_code:
        source_agent_id = db.scalar(
            select(Agent.id).where(Agent.tenant_id == 1, Agent.code == row.source_agent_code)
        )
        if source_agent_id is not None and not db.scalar(
            select(AgentWebAppBinding.id).where(
                AgentWebAppBinding.tenant_id == 1,
                AgentWebAppBinding.agent_id == source_agent_id,
                AgentWebAppBinding.webapp_id == row.id,
            )
        ):
            db.add(
                AgentWebAppBinding(
                    tenant_id=1, agent_id=source_agent_id, webapp_id=row.id,
                    created_by=user.id,
                )
            )
    write_audit(
        db, action="webapp.publish", user_id=user.id, target=str(row.id),
        detail={"artifact_id": artifact_id, "title": row.title,
                "bound_agent_id": source_agent_id}, ip=ip,
    )
    db.commit()
    return _out(row)


def get_webapp(db: Session, webapp_id: int) -> dict:
    """详情（含 html 全文 + 数据文件摘要；挂 agent:chat 登录即可看，全屏页直连）。"""
    out = _out(_load(db, webapp_id), with_html=True)
    out["files"] = files_brief(db, webapp_id)
    return out


def update_webapp(
    db: Session,
    webapp_id: int,
    *,
    title: Optional[str],
    description: Optional[str],
    user: CurrentUser,
    ip: Optional[str],
) -> dict:
    """重命名/改描述（html 快照不在此改，重新发布产生新行）。"""
    row = _load(db, webapp_id)
    if title is not None:
        row.title = title.strip()[:200] or row.title
    if description is not None:
        row.description = description.strip()[:500] or None
    write_audit(
        db, action="webapp.update", user_id=user.id, target=str(row.id),
        detail={"title": row.title}, ip=ip,
    )
    db.commit()
    return _out(row)


def delete_webapp(db: Session, webapp_id: int, *, user: CurrentUser, ip: Optional[str]) -> dict:
    """删除（硬删，快照随行；绑定与数据文件行一并清理防悬挂）。"""
    row = _load(db, webapp_id)
    db.query(AgentWebAppBinding).filter(
        AgentWebAppBinding.tenant_id == 1, AgentWebAppBinding.webapp_id == webapp_id
    ).delete(synchronize_session=False)
    db.query(WebAppFile).filter(
        WebAppFile.tenant_id == 1, WebAppFile.webapp_id == webapp_id
    ).delete(synchronize_session=False)
    db.delete(row)
    write_audit(
        db, action="webapp.delete", user_id=user.id, target=str(webapp_id),
        detail={"title": row.title}, ip=ip,
    )
    db.commit()
    return {"id": webapp_id}
