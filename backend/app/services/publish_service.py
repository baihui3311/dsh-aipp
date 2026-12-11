"""发布编排服务（发布台新增，FE-05/FE-04）：DSH 会话与人工界面共用的发布事实源。

口径（功能设计报告最终版）：
- 三写事务：内容表（webapp/agent）+ app_entry 上架（直达 published）+ publish_log
- 发布即固化：webapp html 全文快照；更新=重发新快照（version 口径由调用方语境解释）
- kind 分流：agent → agent 表 + app_entry(kind='agent')；
  webapp/app/board → webapp 表 + app_entry(kind=..., webapp_id)
- 分类匹配：category_code 精确→名称模糊→未分类（99 兜底，H1 实测）
- 去授权：visibility_json 恒 {"mode":"all"}；行级/权限点不消费
- 旧口径不入：不写 agent_webapp_binding（绑定运行面退场）
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import sys
from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.database import utcnow
from app.schemas.common import iso_z
from app.core.errors import BizCode, BizError
from app.models.agent import Agent
from app.models.catalog import AppCategory, AppEntry
from app.models.webapp import WebApp
from app.services.audit_service import write_audit

logger = logging.getLogger(__name__)

TENANT = 1
KINDS = ("agent", "webapp", "app", "board")
UNCATEGORIZED_CODE = "none"
DATA_MAX_BYTES = 1_000_000  # data 快照 JSON 序列化上限（≤1MB）
HTML_MAX_BYTES = 2_000_000  # 单文件 HTML 上限（≤2MB）——P2-11：此前只是文档口径，服务端无校验


def _resolve_html(html: Optional[str], html_path: Optional[str]) -> Optional[str]:
    """html 内联与 html_path 文件二选一（P1-5：36KB 大页面塞工具参数会顶爆上下文并逼
    agent 绕过 MCP 直连 HTTP——审计 actor 失真、绕过守闸）。统一 2MB 上限（P2-11）。
    形状校验（DOCTYPE/<html 开头）只对 html_path 严格执行：落盘产物必然是完整文档；
    内联通道保留片段兼容（界面粘贴场景）。"""
    if html is not None and html_path:
        raise BizError(BizCode.PARAM_INVALID, "html 与 html_path 二选一", 400)
    if html_path:
        from pathlib import Path

        p = Path(html_path)
        if not p.is_absolute():
            raise BizError(BizCode.PARAM_INVALID, "html_path 须为绝对路径", 400)
        if not p.is_file():
            raise BizError(BizCode.PARAM_INVALID, f"html_path 文件不存在：{html_path}", 400)
        raw = p.read_bytes()
        if len(raw) > HTML_MAX_BYTES:
            raise BizError(BizCode.PARAM_INVALID,
                           f"HTML 超过 {HTML_MAX_BYTES // 1_000_000}MB 上限（{len(raw)} 字节）", 400)
        html = raw.decode("utf-8", errors="replace")
        head = html.lstrip("﻿ \t\r\n").lower()
        if not (head.startswith("<!doctype") or head.startswith("<html")):
            raise BizError(BizCode.PARAM_INVALID, "html_path 文件须是完整单文件 HTML（<!DOCTYPE 或 <html 开头）", 400)
    elif html is not None:
        if len(html.encode("utf-8")) > HTML_MAX_BYTES:
            raise BizError(BizCode.PARAM_INVALID, f"HTML 超过 {HTML_MAX_BYTES // 1_000_000}MB 上限", 400)
    return html


def _resolve_data(data: Optional[Any], data_path: Optional[str]) -> Optional[Any]:
    """data 内联与 data_path 文件二选一（P1-5，同 html_path 动机）；≤1MB 校验由
    _write_data_snapshot 统一执行（路径来源先查文件大小，避免读入后再拒）。"""
    if data is not None and data_path:
        raise BizError(BizCode.PARAM_INVALID, "data 与 data_path 二选一", 400)
    if data_path:
        from pathlib import Path

        p = Path(data_path)
        if not p.is_absolute():
            raise BizError(BizCode.PARAM_INVALID, "data_path 须为绝对路径", 400)
        if not p.is_file():
            raise BizError(BizCode.PARAM_INVALID, f"data_path 文件不存在：{data_path}", 400)
        if p.stat().st_size > DATA_MAX_BYTES:
            raise BizError(BizCode.PARAM_INVALID,
                           f"data 文件超过 {DATA_MAX_BYTES // 1000}KB 上限", 400)
        try:
            data = json.loads(p.read_text("utf-8"))
        except ValueError as exc:
            raise BizError(BizCode.PARAM_INVALID, f"data_path 不是合法 JSON：{exc}", 400) from exc
    return data


def _guard_write(db: Session, action: str, confirm: bool) -> None:
    """P1-6：写闸前移到 service 唯一入口（HTTP 与 MCP 都覆盖）——guard_check 此前只是
    独立查询工具，prompt 档挡不住任何写操作（现场 6 次 prompt 后写入照做）。"""
    from app.services import command_policy

    decision = command_policy.decide(db, scene_code="chat",
                                     preview={"action": action, "table": "app_entry"},
                                     session_id=None)
    if decision == "forbidden":
        raise BizError(BizCode.PERMISSION_DENIED,
                       f"该操作被守闸规则禁止（{action} app_entry）", 403)
    if decision == "prompt" and not confirm:
        raise BizError(BizCode.NEED_CONFIRM,
                       "该操作需用户确认（守闸 prompt 档）：请带 confirm=true 重试，"
                       "或在发布台界面人工执行", 409)


def _write_data_snapshot(db: Session, webapp_id: int, data: Any) -> str:
    """data 参数 → JSONP 快照落库（webapp_file，name="data"）+ touch 版本水位。

    与采集任务共用 upsert_webapp_file；页面按在线刷新协议 /latest 轮询 +
    /files/data 注入 M10_DATA_FILES["data"]。不可序列化或超 1MB 拒绝（40001）。
    """
    from app.services import webapp_service

    now = utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
    # provenance="sample"（P1-7）：会话/界面手传的 data 快照默认按示例数据标记，
    # 真实来源（API 落库快照 / ERP 采集）走各自 writer 的专属 provenance。
    try:
        content = webapp_service.render_adhoc_data_file(data, updated_at=now, provenance="sample")
    except (TypeError, ValueError) as exc:
        raise BizError(BizCode.PARAM_INVALID, f"data 不可 JSON 序列化：{exc}", 400)
    if len(content.encode("utf-8")) > DATA_MAX_BYTES:
        raise BizError(BizCode.PARAM_INVALID, f"data 序列化后超 {DATA_MAX_BYTES // 1000}KB 上限", 400)
    webapp_service.upsert_webapp_file(db, int(webapp_id), "data", content, provenance="sample")
    return now


class _FixedOperator:
    """单用户固定操作者（审计用）。"""

    id = 1
    username = "admin"
    name = "admin"


def _log(db: Session, entry_id: int, action: str, actor: str, detail: Dict[str, Any]) -> None:
    db.add(
        _PublishLog(entry_id=entry_id, action=action, actor=actor, detail_json=json.dumps(detail, ensure_ascii=False))
    )


from app.models.publish import PublishLog as _PublishLog  # noqa: E402  （延后导入避免循环）


def _resolve_category(db: Session, category_code: Optional[str]) -> int:
    """code 精确 → 名称模糊 → 未分类（none，缺则建行）。

    绝不退到「任意首个分类」：真实数据实测时 code='buy' 未命中曾被塞进 id=1 的采购中心，
    与 MCP 契约「匹配不上自动落未分类」相反（画廊里发布物出现在错误的业务分类下）。
    """
    if category_code:
        row = db.scalar(select(AppCategory).where(AppCategory.tenant_id == TENANT, AppCategory.code == category_code))
        if row is None:
            row = db.scalar(
                select(AppCategory).where(AppCategory.tenant_id == TENANT, AppCategory.name.contains(category_code))
            )
        if row is not None:
            return int(row.id)
    fallback = db.scalar(
        select(AppCategory).where(AppCategory.tenant_id == TENANT, AppCategory.code == UNCATEGORIZED_CODE)
    )
    if fallback is None:
        fallback = AppCategory(tenant_id=TENANT, code=UNCATEGORIZED_CODE, name="未分类",
                               icon_svg="", sort=999, enabled=True)
        db.add(fallback)
        db.flush()
        logger.info("未分类种子缺失，已自动补建 app_category(code=%s)", UNCATEGORIZED_CODE)
    return int(fallback.id)


def _next_webapp(
    db: Session, *, title: str, description: Optional[str], html: str, source: str
) -> WebApp:
    row = WebApp(
        title=title.strip()[:200] or "未命名网页",
        description=(description or "").strip()[:500] or None,
        source_agent_code=None,
        source_artifact_id=None,
        html=html,
        created_by=1,
    )
    db.add(row)
    db.flush()
    return row


def publish(
    db: Session,
    *,
    kind: str,
    title: str,
    description: Optional[str] = None,
    category_code: Optional[str] = None,
    html: Optional[str],
    html_path: Optional[str] = None,
    prompt_preset: Optional[List[str]] = None,
    welcome_prompt: Optional[str] = None,
    icon_svg: Optional[str] = None,
    data: Optional[Any] = None,
    data_path: Optional[str] = None,
    confirm: bool = False,
    actor: str = "dsh",
) -> Dict[str, Any]:
    """发布主入口（三写事务）。返回条目出参。"""
    kind = (kind or "").strip().lower()
    if kind not in KINDS:
        raise BizError(BizCode.PARAM_INVALID, f"kind 仅支持 {'/'.join(KINDS)}", 400)
    title = (title or "").strip()
    if not title:
        raise BizError(BizCode.PARAM_INVALID, "title 必填", 400)
    html = _resolve_html(html, html_path)
    data = _resolve_data(data, data_path)
    _guard_write(db, "create", confirm)
    category_id = _resolve_category(db, category_code)
    now = utcnow()

    webapp_id: Optional[int] = None
    agent_code: Optional[str] = None
    if kind == "agent":
        # P2-9（现场报告 2026-12-11）：原 slug 用 isalnum() 对中文恒 True，
        # 生成了「dsh-采购价格对比智能体」这类中文 code（进 YAML id/文件名/路由）。
        # 改为 title 的 SHA1 前 8 位——ASCII、稳定、同名仍复用（查询语义不变），
        # 人类可读名继续放 name/display_name。存量中文 code 行不动，只影响新发布。
        code = "dsh-" + hashlib.sha1(title.encode("utf-8")).hexdigest()[:8]
        row_agent = db.scalar(select(Agent).where(Agent.tenant_id == TENANT, Agent.code == code))
        if row_agent is None:
            persona = welcome_prompt or ("You are the [{}] agent.".format(title))
            nl = chr(10)
            if prompt_preset:
                persona += nl + nl.join("- " + p for p in prompt_preset)
            row_agent = Agent(
                tenant_id=TENANT, code=code, name=title,
                category_code=category_code,
                system_prompt=persona,
                welcome_prompt=(welcome_prompt or None),
                status="published", created_by=1,
            )
            db.add(row_agent)
            db.flush()
        else:
            row_agent.name = title
            row_agent.status = "published"
            row_agent.updated_at = utcnow()
        agent_code = code
    else:
        if not (html or "").strip():
            raise BizError(BizCode.PARAM_INVALID, "kind=webapp/app/board 须提供 html", 400)
        w = _next_webapp(db, title=title, description=description, html=html, source="dsh-session")
        webapp_id = int(w.id)
        agent_code = f"webapp-{webapp_id}"  # NOT NULL+唯一约束占位（弱引用语义）
        if data is not None:
            _write_data_snapshot(db, webapp_id, data)

    entry = AppEntry(
        tenant_id=TENANT,
        category_id=category_id,
        agent_code=agent_code or "",
        publish_status="published",
        published_at=now,
        display_name=title,
        icon_svg=icon_svg,
        welcome_prompt=welcome_prompt,
        preset_prompts_json=json.dumps(prompt_preset or [], ensure_ascii=False) if prompt_preset else None,
        kind=kind,
        webapp_id=webapp_id,
        source="dsh-session" if actor == "dsh" else "ui",
        description=description,
    )
    db.add(entry)
    db.flush()
    _log(db, int(entry.id), "publish", actor, {"kind": kind, "category": category_code, "title": title})
    write_audit(db, action="publish.publish", user_id=1, target=f"app:{entry.id}",
                detail={"kind": kind, "title": title}, ip=None)
    db.commit()
    db.refresh(entry)
    if kind == "agent":
        try:
            _write_preset_patch(agent_code, title, prompt_preset or [], welcome_prompt)
        except Exception:  # noqa: BLE001 —— preset 落盘失败不阻断发布
            logger.exception("preset patch 落盘失败：%s", agent_code)
    return _entry_out(db, entry)


def _write_preset_patch(code: str, title: str, prompts: List[str], welcome: Optional[str]) -> Optional[str]:
    """G2 preset 直通车：agent 发布物同步落 DSH 预设 patch（m10- 前缀，卸载按前缀清理）。"""
    from pathlib import Path
    repo_root = Path(__file__).resolve().parents[3]
    bundle = Path(os.environ.get("M10_BUNDLE_DIR", str(repo_root / "bundle")))
    pdir = bundle / "presets"
    pdir.mkdir(parents=True, exist_ok=True)
    venv_py = Path(sys.executable).resolve()
    backend = Path(__file__).resolve().parents[2]
    nl = chr(10)
    lines_out = [
        "- insert:",
        "    - id: m10-preset-" + code,
        "      name: '@deepseek-ai/dsh-agent-preset'",
        "      config:",
        "        id: m10-" + code,
        "        order: 100",
        "        plugins:",
        "          - id: m10-mcp",
        "            name: '@deepseek-ai/dsh-mcp-client'",
        "            config:",
        "              serverName: m10",
        "              transport: stdio",
        "              command: '" + str(venv_py) + "'",
        "              args: ['-X', 'utf8', '-m', 'app.mcp_stdio']",
        "              cwd: '" + str(backend) + "'",
        "              toolCallTimeoutMs: 300000",
    ]
    out = pdir / ("m10-" + code + ".patch.yml")
    out.write_text(nl.join(lines_out) + nl, encoding="utf-8")
    logger.info("preset patch 已落盘：%s（persona 侧由 MCP server instructions 承载）", out)
    return str(out)


def _entry_out(db: Session, e: AppEntry) -> Dict[str, Any]:
    cat = db.get(AppCategory, e.category_id)
    w = db.get(WebApp, e.webapp_id) if e.webapp_id else None
    a = db.scalar(select(Agent).where(Agent.tenant_id == TENANT, Agent.code == e.agent_code)) if (e.kind == "agent" and e.agent_code) else None
    from app.services import webapp_service
    return {
        "id": int(e.id),
        "kind": e.kind,
        "title": e.display_name or (a.name if a else (w.title if w else "")),
        "description": e.description,
        "category_id": int(e.category_id),
        "category": cat.name if cat else "未分类",
        "category_code": (cat.code if cat else UNCATEGORIZED_CODE),
        "status": e.publish_status,
        "source": e.source,
        "webapp_id": int(e.webapp_id) if e.webapp_id else None,
        "agent_code": e.agent_code or None,
        "welcome_prompt": e.welcome_prompt,
        "preset_prompts": json.loads(e.preset_prompts_json) if e.preset_prompts_json else [],
        "icon_svg": e.icon_svg,
        "sort": int(e.sort),
        "published_at": iso_z(e.published_at),
        "preview_url": f"/webapp/{e.webapp_id}" if e.webapp_id else None,
        "data_files": webapp_service.files_brief(db, int(e.webapp_id)) if e.webapp_id else [],
    }


def _load_entry(db: Session, entry_id: int) -> AppEntry:
    e = db.get(AppEntry, entry_id)
    if e is None or e.tenant_id != TENANT:
        raise BizError(BizCode.NOT_FOUND, "发布条目不存在", 404)
    return e


def get_entry(db: Session, entry_id: int) -> Dict[str, Any]:
    return _entry_out(db, _load_entry(db, entry_id))


def update_entry(
    db: Session,
    entry_id: int,
    *,
    title: Optional[str] = None,
    description: Optional[str] = None,
    kind: Optional[str] = None,
    category_code: Optional[str] = None,
    icon_svg: Optional[str] = None,
    sort: Optional[int] = None,
    html: Optional[str] = None,
    html_path: Optional[str] = None,
    data: Optional[Any] = None,
    data_path: Optional[str] = None,
    status: Optional[str] = None,
    confirm: bool = False,
    actor: str = "ui",
) -> Dict[str, Any]:
    e = _load_entry(db, entry_id)
    html = _resolve_html(html, html_path)
    data = _resolve_data(data, data_path)
    _guard_write(db, "update", confirm)
    changes: Dict[str, Any] = {}
    if title is not None:
        e.display_name = title.strip()[:100]
        changes["title"] = e.display_name
        if e.agent_code:
            a = db.scalar(select(Agent).where(Agent.tenant_id == TENANT, Agent.code == e.agent_code))
            if a:
                a.name = e.display_name
    if description is not None:
        e.description = description
    if kind is not None:
        k = (kind or "").strip().lower()
        if k not in KINDS:
            raise BizError(BizCode.PARAM_INVALID, f"kind 仅支持 {'/'.join(KINDS)}", 400)
        if k != e.kind:
            # 只改分类口径；agent_code/webapp_id 产物关联保持不变（改回原类别即可还原产物按钮形态）
            e.kind = k
            changes["kind"] = k
    if category_code is not None:
        e.category_id = _resolve_category(db, category_code)
        changes["category"] = category_code
    if icon_svg is not None:
        e.icon_svg = icon_svg
    if sort is not None:
        e.sort = int(sort)
    if status in ("disabled", "offline"):
        # 读侧返回的是库内值 'offline'（CK_ae_status 枚举），写侧两种写法都要认：
        # 否则前端把自己读到的状态回填时会被静默忽略（2026-12-05 真实 UI 回归实测）
        e.publish_status = "offline"
        changes["status"] = "offline"
    elif status == "published":
        e.publish_status = "published"
        changes["status"] = "published"
    if html is not None and e.webapp_id:
        w = db.get(WebApp, e.webapp_id)
        if w:
            w.html = html
            w.updated_at = utcnow()
            changes["html"] = "重新发布快照"
    if data is not None:
        if not e.webapp_id:
            raise BizError(BizCode.PARAM_INVALID, "kind=agent 无数据快照（data 仅适用于 webapp/app/board）", 400)
        _write_data_snapshot(db, int(e.webapp_id), data)
        changes["data"] = "更新数据快照"
    e.updated_at = utcnow()
    if changes:
        _log(db, entry_id, "update" if status != "disabled" else "unpublish", actor, changes)
        write_audit(db, action="publish.update", user_id=1, target=f"app:{entry_id}", detail=changes, ip=None)
    db.commit()
    return _entry_out(db, e)


def unpublish(db: Session, entry_id: int, confirm: bool = False, actor: str = "ui") -> Dict[str, Any]:
    e = _load_entry(db, entry_id)
    _guard_write(db, "update", confirm)
    e.publish_status = "offline"
    e.updated_at = utcnow()
    _log(db, entry_id, "unpublish", actor, {})
    db.commit()
    return _entry_out(db, e)


def republish(db: Session, entry_id: int, actor: str = "ui") -> Dict[str, Any]:
    e = _load_entry(db, entry_id)
    e.publish_status = "published"
    e.updated_at = utcnow()
    _log(db, entry_id, "update", actor, {"status": "published"})
    db.commit()
    return _entry_out(db, e)


def delete_entry(db: Session, entry_id: int, actor: str = "ui") -> Dict[str, Any]:
    e = _load_entry(db, entry_id)
    db.delete(e)
    _log(db, entry_id, "delete", actor, {"title": e.display_name})
    db.commit()
    return {"id": entry_id, "deleted": True}


def list_entries(
    db: Session,
    *,
    kind: Optional[str] = None,
    category: Optional[str] = None,
    status: Optional[str] = None,
    q: Optional[str] = None,
    page: int = 1,
    size: int = 50,
) -> Dict[str, Any]:
    conds = [AppEntry.tenant_id == TENANT]
    if kind:
        conds.append(AppEntry.kind == kind)
    if status:
        conds.append(AppEntry.publish_status == status)
    if q:
        conds.append(AppEntry.display_name.contains(q))
    if category:
        cat = db.scalar(select(AppCategory).where(AppCategory.tenant_id == TENANT, AppCategory.code == category))
        conds.append(AppEntry.category_id == (cat.id if cat else -1))
    total = int(db.scalar(select(func.count()).select_from(AppEntry).where(*conds)) or 0)
    rows = db.scalars(
        select(AppEntry).where(*conds).order_by(AppEntry.sort, AppEntry.id.desc())
        .offset((page - 1) * size).limit(size)
    ).all()
    return {"total": total, "page": page, "size": size,
            "items": [_entry_out(db, e) for e in rows]}


def gallery(
    db: Session,
    *,
    category: Optional[str] = None,
    kind: Optional[str] = None,
    q: Optional[str] = None,
) -> Dict[str, Any]:
    """画廊聚合（FE-01）：published 条目 + 分类 chips 计数。kind 分流单表口径。"""
    conds = [AppEntry.tenant_id == TENANT, AppEntry.publish_status == "published"]
    cat_rows = db.scalars(
        select(AppCategory).where(AppCategory.tenant_id == TENANT).order_by(AppCategory.sort, AppCategory.id)
    ).all()
    cat_map = {int(c.id): c for c in cat_rows}
    if category and category != "all":
        cat = cat_map.get(int(category)) if str(category).isdigit() else db.scalar(
            select(AppCategory).where(AppCategory.tenant_id == TENANT, AppCategory.code == category))
        conds.append(AppEntry.category_id == (cat.id if cat else -1))
    if kind and kind != "all":
        conds.append(AppEntry.kind == kind)
    if q:
        conds.append(AppEntry.display_name.contains(q))
    rows = db.scalars(
        select(AppEntry).where(*conds).order_by(AppEntry.sort, AppEntry.id.desc())
    ).all()
    counts: Dict[str, int] = {}
    for c in cat_rows:
        counts[c.code] = 0
    counts["none"] = 0
    for e in db.scalars(select(AppEntry).where(
            AppEntry.tenant_id == TENANT, AppEntry.publish_status == "published")).all():
        key = cat_map[int(e.category_id)].code if int(e.category_id) in cat_map else UNCATEGORIZED_CODE
        counts[key] = counts.get(key, 0) + 1
    items = []
    for e in rows:
        out = _entry_out(db, e)
        out["when"] = (e.published_at.strftime("%m-%d") if e.published_at else "")
        items.append(out)
    return {"items": items, "total": len(items), "category_counts": counts}
