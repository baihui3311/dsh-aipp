"""技能包安装/审核/启停/删除/候选/沉淀草稿（迭代 10 / T05，契约 §7.4，规则 65 三道闸）。

口径要点：
- 上传=解析→扫描→落库一步完成（status=disabled, review_status=pending）；
  扫描 reject → 40001 拒入（不落库不落盘，对抗包文案明确，A2 素材）；
- 同 code 再传=版本更新（version 递增一行，UQ(tenant_id,code,version) 不重复行）；
- D10-35：上传仅落暂存 skills/.staging/{code}/，正式盘 skills/{code}/ 的切换
  时点后移到 enable（最新版本行启用时暂存→正式原子切换）；上传不再污染
  启用中版本磁盘；enable 时无暂存且无正式盘 → 400 fail-closed；
- enable 前置 review_status='approved'（拍板⑧：has_scripts=1 未 review 不得 enable）；
  enable 管理操作幂等创建 skill:{code}:use 权限点并授予全部持 skill:manage 角色
  （2026-09-08：上传技能此前无使用点授予通道，启用后仅种子技能可用——管理操作授权
  即时生效，权限点进 sys_permission 后可经角色管理细粒度调配/回收）；
- approve 前置扫描 verdict='pass'（纯 Markdown 包扫描通过后可审）；
- 删除有 agent_skill_binding/expert_skill 引用 → 40902；落盘目录随同 code 末行
  一并清理（安全删除白名单：解析后路径必须位于 skills/ 根内）；
- 候选=enabled+approved 且当前用户持 skill:{code}:use 使用点（D10-21①）；
- scripts 本期只登记不执行（N6，has_scripts 仅标记）。
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
from pathlib import Path
from typing import List, Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.database import utcnow
from app.core.errors import BizCode, BizError
from app.models.agent import Agent
from app.models.chat import ChatMessage
from app.models.expert import ExpertSkill
from app.models.rbac import SysPermission, SysRole, SysRolePermission
from app.models.skill import AgentSkillBinding, Skill
from app.schemas.common import iso_z
from app.services import audit_service, skill_package, skill_scanner

logger = logging.getLogger(__name__)

__all__ = [
    "list_skills",
    "upload_skill",
    "save_skill_from_tool",
    "install_skill_from_tool",
    "get_skill_detail",
    "review_skill",
    "set_skill_status",
    "delete_skill",
    "list_candidates",
    "draft_from_message",
]


# ---------------------------------------------------------------------------
# 序列化
# ---------------------------------------------------------------------------


def _triggers(row: Skill) -> List[str]:
    if not row.triggers_json:
        return []
    try:
        value = json.loads(row.triggers_json)
        return [str(item) for item in value] if isinstance(value, list) else []
    except (ValueError, TypeError):
        return []


def _row_out(row: Skill) -> dict:
    """列表/操作回显行（§7.4 列表字段）。"""
    return {
        "id": row.id,
        "code": row.code,
        "name": row.name,
        "version": row.version,
        "source": row.source,
        "review_status": row.review_status,
        "status": row.status,
        "has_scripts": bool(row.has_scripts),
        "description": row.description,
        "triggers": _triggers(row),
        "created_at": iso_z(row.created_at),
        "updated_at": iso_z(row.updated_at),
    }


def _scan_report(row: Skill) -> Optional[dict]:
    if not row.scan_report_json:
        return None
    try:
        return json.loads(row.scan_report_json)
    except (ValueError, TypeError):
        return None


def _load_skill(db: Session, skill_id: int) -> Skill:
    row = db.get(Skill, skill_id)
    if row is None or row.tenant_id != 1:
        raise BizError(BizCode.NOT_FOUND, "资源不存在或已被删除", 404)
    return row


# ---------------------------------------------------------------------------
# 列表 / 详情
# ---------------------------------------------------------------------------


def list_skills(
    db: Session,
    status: Optional[str],
    source: Optional[str],
    keyword: Optional[str],
    page: int,
    size: int,
) -> dict:
    """分页列表（?status=&source=&keyword=，§7.4）。"""
    stmt = select(Skill).where(Skill.tenant_id == 1)
    if status:
        stmt = stmt.where(Skill.status == status)
    if source:
        stmt = stmt.where(Skill.source == source)
    if keyword:
        like = f"%{keyword.strip()}%"
        stmt = stmt.where(Skill.code.like(like) | Skill.name.like(like))
    total = db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one()
    rows = db.execute(
        stmt.order_by(Skill.id.desc()).offset((page - 1) * size).limit(size)
    ).scalars().all()
    counts = _bound_agent_counts(db, [row.id for row in rows])
    items = [_row_out(row) for row in rows]
    for item in items:
        item["bound_agents"] = counts.get(item["id"], 0)
    return {"items": items, "total": total, "page": page, "size": size}


def _bound_agent_counts(db: Session, skill_ids: List[int]) -> dict:
    """一批技能行的「绑定智能体数」（2026-10-16 能力目录改版补的只读透出）。

    一次 GROUP BY 取全批，不逐行发查询。0 是事实（确实没绑），与 MCP 工具数
    「探测不到→null」的口径不同，这里不做 null 回落。
    """
    if not skill_ids:
        return {}
    rows = db.execute(
        select(AgentSkillBinding.skill_id, func.count())
        .where(AgentSkillBinding.skill_id.in_(skill_ids))
        .group_by(AgentSkillBinding.skill_id)
    ).all()
    return {int(sid): int(n) for sid, n in rows}


def get_skill_detail(db: Session, skill_id: int) -> dict:
    """详情：行字段 + skill_md（落盘读取）+ scan_report + bindings + grants。"""
    row = _load_skill(db, skill_id)

    skill_md: Optional[str] = None
    md_path = _safe_install_dir(row.install_path) / "SKILL.md"
    # D10-35：最新版本行且暂存有包 → 详情预览读暂存（上传后未启用也能看到新包内容）
    if _is_latest_version(db, row):
        staged_md = _staging_dir(row.code) / "SKILL.md"
        if staged_md.is_file():
            md_path = staged_md
    if md_path.is_file():
        skill_md = md_path.read_text(encoding="utf-8", errors="replace")

    bindings = [
        {"agent_id": agent.id, "agent_code": agent.code, "agent_name": agent.name}
        for agent in db.execute(
            select(Agent)
            .join(AgentSkillBinding, AgentSkillBinding.agent_id == Agent.id)
            .where(AgentSkillBinding.skill_id == row.id)
            .order_by(Agent.id)
        ).scalars().all()
    ]
    use_point = f"skill:{row.code}:use"
    grants = [
        {"role_id": role.id, "role_code": role.code, "role_name": role.name}
        for role in db.execute(
            select(SysRole)
            .join(SysRolePermission, SysRolePermission.role_id == SysRole.id)
            .join(SysPermission, SysPermission.id == SysRolePermission.permission_id)
            .where(SysPermission.code == use_point)
            .order_by(SysRole.id)
        ).scalars().all()
    ]

    detail = _row_out(row)
    detail.update(
        {
            "description": row.description,
            "install_path": row.install_path,
            "reviewed_by": row.reviewed_by,
            "reviewed_at": iso_z(row.reviewed_at),
            "updated_at": iso_z(row.updated_at),
            "skill_md": skill_md,
            "scan_report": _scan_report(row),
            "bindings": bindings,
            "grants": grants,
        }
    )
    return detail


# ---------------------------------------------------------------------------
# 上传安装（解析→扫描→落库一步完成）
# ---------------------------------------------------------------------------


def _safe_install_dir(install_path: str) -> Path:
    """落盘目录解析（白名单第二闸）：必须位于 skills/ 根内，否则 50000 记日志拒操作。"""
    root = skill_package.skills_root().resolve()
    target = (skill_package.REPO_ROOT / install_path).resolve()
    if root != target and root not in target.parents:
        logger.error("技能 install_path 越出 skills/ 白名单：%r", install_path)
        raise BizError(BizCode.INTERNAL_ERROR, "服务器内部错误，请稍后重试", 500)
    return target


def _staging_root() -> Path:
    """暂存根目录 skills/.staging/（D10-35）。"""
    return skill_package.skills_root() / ".staging"


def _staging_dir(code: str) -> Path:
    """暂存目录解析（白名单复核口径同 _safe_install_dir）：必须位于 skills/.staging/ 内。"""
    root = _staging_root().resolve()
    target = (root / code).resolve()
    if root != target and root not in target.parents:
        logger.error("技能暂存目录越出白名单：%r", code)
        raise BizError(BizCode.INTERNAL_ERROR, "服务器内部错误，请稍后重试", 500)
    return target


def _is_latest_version(db: Session, row: Skill) -> bool:
    """row 是否为同 code 最新版本行（id 最大）。"""
    latest_id = db.execute(
        select(func.max(Skill.id)).where(Skill.tenant_id == 1, Skill.code == row.code)
    ).scalar_one()
    return row.id == latest_id


def _write_package_to_staging(code: str, files: dict) -> Path:
    """解包落暂存 skills/.staging/{code}/（D10-35：上传不碰正式盘；逐条目白名单复核）。"""
    target_dir = _staging_dir(code)
    if target_dir.exists():
        shutil.rmtree(target_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    for rel, content in files.items():
        dest = (target_dir / rel).resolve()
        if target_dir != dest and target_dir not in dest.parents:
            # parse 层已拒穿越条目，此处为纵深防御（不落半截包）
            shutil.rmtree(target_dir, ignore_errors=True)
            logger.error("技能包条目落盘路径越出包目录：%r", rel)
            raise BizError(BizCode.PARAM_INVALID, f"技能包条目路径非法：{rel!r}", 400)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(content)
    return target_dir


def _promote_staging_to_install(code: str) -> None:
    """enable 时点把暂存切换为正式落盘（rmtree 旧盘 + move 暂存→正式；失败 50000 不 commit）。"""
    staging = _staging_dir(code)
    root = skill_package.skills_root().resolve()
    install = (root / code).resolve()
    if root not in install.parents:
        logger.error("技能落盘目录越出白名单：%r", code)
        raise BizError(BizCode.INTERNAL_ERROR, "服务器内部错误，请稍后重试", 500)
    try:
        if install.exists():
            shutil.rmtree(install)
        shutil.move(str(staging), str(install))
    except OSError:
        logger.exception("技能落盘切换失败：%r", code)
        raise BizError(BizCode.INTERNAL_ERROR, "服务器内部错误，请稍后重试", 500)


def upload_skill(
    db: Session, data: bytes, filename: str, user_id: int, ip: str,
    market_soft: bool = False,
) -> dict:
    """上传安装：解析（大小/条目/穿越/frontmatter）→ 静态扫描 → 落库（pending+disabled）。

    同 code 已有 → 版本更新（version 递增一行）；扫描 reject → 40001 不落库不落盘。
    market_soft=True（048 对话内市场安装通道）：管理员预置只读目录背书，按
    MARKET_SOFT_RULES 分档降级留痕 scan_report.market_soft_hits，硬禁则仍拒装；
    散包 HTTP 上传缺省全硬不受影响。
    """
    if not filename.lower().endswith(".zip"):
        raise BizError(BizCode.PARAM_INVALID, "仅支持 .zip 技能包", 400)
    # 套件防呆（2026-09-17 改版）：专家套件包误传技能页 → 指路报错而非静默装成单技能
    # （套件根 SKILL.md frontmatter 合法会被 parse_skill_files 顶层剥前缀后解析通过；
    # 局部导入规避循环依赖——expert_suite 反向复用本模块的 staging/use-point 工具）
    from app.services.expert_suite import looks_like_expert_suite

    if looks_like_expert_suite(data):
        raise BizError(
            BizCode.PARAM_INVALID,
            "检测到专家套件包（zip 内含 expert.json）：请到「开发 → 专家套件」"
            "一键安装（专家 + 联动技能一步装齐），本页仅用于纯技能包上传",
            400,
        )
    max_bytes, max_entries = skill_package.load_upload_limits(db)
    package = skill_package.parse_skill_zip(
        data, max_bytes=max_bytes, max_entries=max_entries
    )

    text_files = {
        rel: content.decode("utf-8", errors="replace")
        for rel, content in package.files.items()
    }
    scan = skill_scanner.scan_skill_files(
        text_files,
        soft_rules=skill_scanner.MARKET_SOFT_RULES if market_soft else None,
        doc_soft_rules=skill_scanner.MARKET_DOC_SOFT_RULES if market_soft else None,
        soft_key="market_soft_hits",
    )
    if scan["verdict"] != "pass":
        top = "；".join(
            f"{hit['file']}:{hit['line_no']} 命中 {hit['rule']}"
            for hit in scan["hits"][:3]
        )
        raise BizError(
            BizCode.PARAM_INVALID,
            f"技能包静态扫描未通过（命中 {len(scan['hits'])} 处禁则）：{top}",
            400,
        )
    # scan_report_json 入库口径对齐 T02 预检整报结构（scripts/precheck_009_skill.py：
    # 顶层 verdict + 嵌套 scan{rules,hits,verdict} + files 指纹，确定性可 diff）
    scan_report = {
        "checker": "skill_upload",
        "skill_code": package.code,
        "files": [
            {"path": rel, "bytes": len(content), "sha256": hashlib.sha256(content).hexdigest()}
            for rel, content in sorted(package.files.items())
        ],
        "frontmatter": package.frontmatter,
        "required_keys": skill_package.REQUIRED_KEYS,
        "has_scripts": package.has_scripts,
        "scan": scan,
        "errors": [],
        "verdict": scan["verdict"],
    }

    existing_versions = [
        ver
        for (ver,) in db.execute(
            select(Skill.version).where(Skill.tenant_id == 1, Skill.code == package.code)
        ).all()
    ]
    version = (
        skill_package.bump_version(existing_versions)
        if existing_versions
        else package.version
    )

    # D10-35：上传仅落暂存，正式盘 skills/{code}/ 切换时点后移到 enable
    _write_package_to_staging(package.code, package.files)

    row = Skill(
        tenant_id=1,
        code=package.code,
        name=str(package.frontmatter["name"]).strip(),
        version=version,
        description=package.description,
        triggers_json=json.dumps(package.triggers, ensure_ascii=False),
        source="upload",
        install_path=f"skills/{package.code}",
        has_scripts=package.has_scripts,
        scan_report_json=json.dumps(scan_report, ensure_ascii=False),
        review_status="pending",
        status="disabled",
        created_by=user_id,
    )
    db.add(row)
    db.flush()
    audit_service.write_audit(
        db,
        action="skill.upload",
        user_id=user_id,
        target=f"skill:{row.id}",
        detail={
            "code": row.code,
            "version": row.version,
            "has_scripts": row.has_scripts,
            "scan_verdict": scan_report["verdict"],
            "file": filename,
        },
        ip=ip,
    )
    db.commit()
    db.refresh(row)
    return {
        "id": row.id,
        "parse": {
            "code": package.code,
            "version": row.version,
            "description": package.description,
            "triggers": package.triggers,
            "frontmatter": package.frontmatter,
            "files": sorted(package.files),
        },
        "scan_report": scan_report,
        "need_review": True,
    }


# ---------------------------------------------------------------------------
# 对话生成技能包（save_skill 工具执行侧，2026-09-18 / 031 DDL）
# ---------------------------------------------------------------------------


def save_skill_from_tool(
    db: Session, code: str, description: str, content: str,
    operator_id: int, ip: str = "unknown",
) -> dict:
    """对话生成技能包：LLM 产出 SKILL.md 正文 → 服务端拼 frontmatter（name=code、
    triggers=[code]）→ parse_skill_files 标准解析（code 形态/frontmatter 子集校验
    同上传口径零漂移）→ 静态扫描 → 暂存落盘 → 落库（pending+disabled，与上传同
    保守语义：须管理面审核通过并启用后才进对话技能清单）。同 code 已有 → version
    递增一行（同上传）。不 commit（调用方 tool_service 分支统一提交，同
    save_kb_doc_from_tool 口径）。content 全文不进审计 detail（防刷屏）。
    """
    skill_md = (
        "---\n"
        f"name: {code}\n"
        f"description: {description}\n"
        "version: 1.0.0\n"
        f"triggers: [{code}]\n"
        "---\n\n"
        f"{content.strip()}\n"
    )
    files = {"SKILL.md": skill_md.encode("utf-8")}
    package = skill_package.parse_skill_files(files)
    text_files = {
        rel: raw.decode("utf-8", errors="replace")
        for rel, raw in package.files.items()
    }
    scan = skill_scanner.scan_skill_files(text_files)
    if scan["verdict"] != "pass":
        top = "；".join(
            f"{hit['file']}:{hit['line_no']} 命中 {hit['rule']}"
            for hit in scan["hits"][:3]
        )
        raise BizError(
            BizCode.PARAM_INVALID,
            f"技能静态扫描未通过（命中 {len(scan['hits'])} 处禁则）：{top}；"
            "请修正内容后重新调用",
            400,
        )
    scan_report = {
        "checker": "skill_generate",
        "skill_code": package.code,
        "files": [
            {"path": rel, "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}
            for rel, raw in sorted(package.files.items())
        ],
        "frontmatter": package.frontmatter,
        "required_keys": skill_package.REQUIRED_KEYS,
        "has_scripts": package.has_scripts,
        "scan": scan,
        "errors": [],
        "verdict": scan["verdict"],
    }
    existing_versions = [
        ver
        for (ver,) in db.execute(
            select(Skill.version).where(Skill.tenant_id == 1, Skill.code == package.code)
        ).all()
    ]
    version = (
        skill_package.bump_version(existing_versions)
        if existing_versions
        else package.version
    )
    _write_package_to_staging(package.code, package.files)
    row = Skill(
        tenant_id=1,
        code=package.code,
        name=str(package.frontmatter["name"]).strip(),
        version=version,
        description=package.description,
        triggers_json=json.dumps(package.triggers, ensure_ascii=False),
        source="generate",
        install_path=f"skills/{package.code}",
        has_scripts=package.has_scripts,
        scan_report_json=json.dumps(scan_report, ensure_ascii=False),
        review_status="pending",
        status="disabled",
        created_by=operator_id,
    )
    db.add(row)
    db.flush()
    audit_service.write_audit(
        db,
        action="skill.generate",
        user_id=operator_id,
        target=f"skill:{row.id}",
        detail={
            "code": row.code,
            "version": row.version,
            "has_scripts": row.has_scripts,
            "scan_verdict": scan_report["verdict"],
            "content_chars": len(content),
        },
        ip=ip,
    )
    return {
        "id": row.id,
        "code": row.code,
        "version": row.version,
        "need_review": True,
    }


# ---------------------------------------------------------------------------
# 对话内自主安装技能包（install_skill 工具执行侧，2026-10-17 / 048 DDL）
# ---------------------------------------------------------------------------

# 服务端技能市场白名单文件名形态：code 形态 + .zip（路径分隔符/大写/双扩展名
# 直接拒绝；包内容仍走 upload_skill 解析四闸+静态扫描，市场目录只读取包）
_MARKET_ZIP_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,49}\.zip$")


def _market_root() -> Path:
    # 局部导入规避循环依赖（同 upload_skill 引 expert_suite 口径）
    from app.core.config import REPO_ROOT, settings

    return (REPO_ROOT / settings.skill_market_dir).resolve()


def _market_zip_path(market_file: str) -> Path:
    """market_file → 市场目录内 zip 路径（resolve 后父目录恒等闸，fail-closed）。"""
    root = _market_root()
    name = (market_file or "").strip()
    if not _MARKET_ZIP_NAME_RE.fullmatch(name):
        raise BizError(
            BizCode.PARAM_INVALID,
            "market_file 须为技能市场目录内文件名：小写字母/数字/中划线 + .zip（不允许路径前缀）",
            400,
        )
    target = (root / name).resolve()
    if target.parent != root or not target.is_file():
        available = sorted(p.name for p in root.glob("*.zip")) if root.is_dir() else []
        raise BizError(
            BizCode.PARAM_INVALID,
            "服务端技能市场目录中不存在该包。可用包："
            + ("、".join(available) if available else "（无）"),
            400,
        )
    return target


def install_skill_from_tool(
    db: Session, user_id: int,
    code: Optional[str] = None, market_file: Optional[str] = None,
    ip: str = "chat-tool",
) -> dict:
    """对话内自主安装（两用法进同一收口内核）：
    ① market_file：读服务端 skill_market 目录 zip → upload_skill（解析四闸+静态
       扫描+staging+落库 pending）；
    ② code：取技能库该 code 最新版本行（save_skill 生成的 pending 行直接接管）。
    收口：pending → review_skill approve（执行者持 skill:manage，审核背书=
    install_suite「管理员显式安装即背书」同口径）→ set_skill_status enable
    （staging→正式盘原子切换 + _ensure_use_point 使用点授权，盘缺失 fail-closed
    由 enable 闸承担）。rejected 行拒装；已 approved+enabled 幂等直通。
    权限闸（skill:manage）与智能体闸（skill_install_enabled）由 tool_service
    执行侧复核，本函数不重复挂闸。"""
    skill_id: Optional[int] = None
    resolved_file: Optional[str] = None
    if market_file:
        path = _market_zip_path(market_file)
        resolved_file = path.name
        # 048：市场目录=管理员预置只读盘，装包即背书，扫描按套件同口径软降级
        info = upload_skill(
            db, path.read_bytes(), path.name, user_id, ip, market_soft=True
        )
        skill_id = int(info["id"])
    elif code:
        row = db.execute(
            select(Skill)
            .where(Skill.tenant_id == 1, Skill.code == code.strip().lower())
            .order_by(Skill.version.desc())
        ).scalars().first()
        if row is None:
            raise BizError(
                BizCode.PARAM_INVALID,
                f"技能库中不存在 code={code.strip().lower()} 的技能包"
                "（save_skill 生成后须先于安装存在于技能库；也可改传 market_file 安装市场包）",
                400,
            )
        skill_id = int(row.id)
    else:
        raise BizError(BizCode.PARAM_INVALID, "须提供 code 或 market_file 之一", 400)

    row = _load_skill(db, skill_id)
    if row.review_status == "pending":
        review_skill(
            db, skill_id, "approve",
            comment="对话内自主安装（install_skill）", user_id=user_id, ip=ip,
        )
    elif row.review_status == "rejected":
        raise BizError(
            BizCode.PARAM_INVALID,
            f"技能 {row.code} v{row.version} 已被审核驳回，不可对话内安装，请联系管理员处理",
            400,
        )
    enabled_out = set_skill_status(db, skill_id, "enable", user_id, ip)
    return {
        "skill": enabled_out,
        "installed": True,
        "market_file": resolved_file,
    }


# ---------------------------------------------------------------------------
# 审核 / 启停 / 删除
# ---------------------------------------------------------------------------


def review_skill(
    db: Session, skill_id: int, action: str, comment: Optional[str], user_id: int, ip: str
) -> dict:
    """审核（approve/reject）。approve 前置扫描 verdict='pass'（纯 Markdown 可审）。"""
    row = _load_skill(db, skill_id)
    if action == "approve":
        report = _scan_report(row)
        if report is None or report.get("verdict") != "pass":
            raise BizError(
                BizCode.PARAM_INVALID, "静态扫描未通过的技能包不可审核通过", 400
            )
        row.review_status = "approved"
    else:
        row.review_status = "rejected"
        # 驳回即停用（防御：已启用技能被驳回不得继续可用）
        row.status = "disabled"
    row.reviewed_by = user_id
    row.reviewed_at = utcnow()
    row.updated_at = utcnow()
    audit_service.write_audit(
        db,
        action="skill.review",
        user_id=user_id,
        target=f"skill:{row.id}",
        detail={"code": row.code, "action": action, "comment": comment},
        ip=ip,
    )
    db.commit()
    db.refresh(row)
    return _row_out(row)


def _ensure_use_point(db: Session, code: str) -> int:
    """启用时点授权（规则 66「使用点即授权」的管理操作入口）：幂等创建
    skill:{code}:use 权限点并授予全部持 skill:manage 角色。

    返回本次新授予的角色数（权限点已存在且授权齐备 → 0）。权限每请求实时取库
    （D6-6①），授予对在线会话即时生效，无需重新登录。
    """
    use_code = f"skill:{code}:use"
    perm = db.execute(
        select(SysPermission).where(SysPermission.code == use_code)
    ).scalar_one_or_none()
    if perm is None:
        perm = SysPermission(code=use_code, name=f"技能 {code} 使用", type="skill")
        db.add(perm)
        db.flush()
    manage_role_ids = set(
        db.execute(
            select(SysRolePermission.role_id)
            .join(SysPermission, SysPermission.id == SysRolePermission.permission_id)
            .where(SysPermission.code == "skill:manage")
        ).scalars().all()
    )
    if not manage_role_ids:
        return 0
    existing = set(
        db.execute(
            select(SysRolePermission.role_id).where(
                SysRolePermission.permission_id == perm.id,
                SysRolePermission.role_id.in_(manage_role_ids),
            )
        ).scalars().all()
    )
    for role_id in sorted(manage_role_ids - existing):
        db.add(SysRolePermission(role_id=role_id, permission_id=perm.id))
    return len(manage_role_ids - existing)


def set_skill_status(
    db: Session, skill_id: int, action: str, user_id: int, ip: str
) -> dict:
    """启停（action=enable/disable）。enable 前置 review_status='approved'（拍板⑧）。"""
    row = _load_skill(db, skill_id)
    if action == "enable":
        if row.review_status != "approved":
            raise BizError(
                BizCode.PARAM_INVALID, "技能未审核通过，不得启用（含 scripts 包须人工确认）", 400
            )
        # D10-35：最新版本行启用时，暂存→正式盘切换（commit 前执行，失败不 commit）；
        # 无暂存且无正式盘 → fail-closed 400；旧版本行启用不动盘（正式盘属最新包）
        if _is_latest_version(db, row):
            if _staging_dir(row.code).is_dir():
                _promote_staging_to_install(row.code)
            elif not (skill_package.skills_root() / row.code).is_dir():
                raise BizError(
                    BizCode.PARAM_INVALID, "技能包文件缺失，请重新上传", 400
                )
        granted_roles = _ensure_use_point(db, row.code)
        row.status = "enabled"
    else:
        row.status = "disabled"
        granted_roles = 0
    row.updated_at = utcnow()
    audit_service.write_audit(
        db,
        action=f"skill.{action}",
        user_id=user_id,
        target=f"skill:{row.id}",
        detail={"code": row.code, "granted_roles": granted_roles},
        ip=ip,
    )
    db.commit()
    db.refresh(row)
    return _row_out(row)


def delete_skill(db: Session, skill_id: int, user_id: int, ip: str) -> dict:
    """删除：有 agent_skill_binding/expert_skill 引用 → 40902；同 code 末行连盘清理。"""
    row = _load_skill(db, skill_id)
    binding_count = db.execute(
        select(func.count())
        .select_from(AgentSkillBinding)
        .where(AgentSkillBinding.skill_id == row.id)
    ).scalar_one()
    expert_count = db.execute(
        select(func.count()).select_from(ExpertSkill).where(ExpertSkill.skill_id == row.id)
    ).scalar_one()
    if binding_count or expert_count:
        raise BizError(
            BizCode.HAS_RELATIONS,
            f"存在关联数据，请先解除绑定（智能体绑定 {binding_count} 处，专家引用 {expert_count} 处）",
            409,
        )

    code, install_path = row.code, row.install_path
    was_latest = _is_latest_version(db, row)
    remaining = db.execute(
        select(func.count())
        .select_from(Skill)
        .where(Skill.tenant_id == 1, Skill.code == code, Skill.id != row.id)
    ).scalar_one()
    db.delete(row)
    audit_service.write_audit(
        db,
        action="skill.delete",
        user_id=user_id,
        target=f"skill:{row.id}",
        detail={"code": code},
        ip=ip,
    )
    db.commit()
    if not remaining:
        # 同 code 无其他版本行 → 落盘目录一并清理（白名单复核；失败仅 WARN 不阻断）
        target = _safe_install_dir(install_path)
        if target.exists():
            try:
                shutil.rmtree(target)
            except OSError:
                logger.warning("技能目录清理失败（已忽略）：%s", target)
    if was_latest or not remaining:
        # D10-35：最新行被删（暂存属该版本包）或同 code 无剩余 → 暂存目录一并清理
        try:
            staging = _staging_dir(code)
        except BizError:
            staging = None
        if staging is not None and staging.exists():
            try:
                shutil.rmtree(staging)
            except OSError:
                logger.warning("技能暂存目录清理失败（已忽略）：%s", staging)
    return {"deleted": True}


# ---------------------------------------------------------------------------
# @唤起候选 / 对话沉淀草稿
# ---------------------------------------------------------------------------


def list_candidates(db: Session, permissions: set, keyword: Optional[str]) -> list:
    """@唤起候选（D10-21①）：enabled+approved 且用户持 skill:{code}:use；无点不出候选。

    输出含 id——智能体绑定表单复用本接口作候选（绑定校验走存在性，不做使用点预检）。
    """
    rows = db.execute(
        select(Skill)
        .where(
            Skill.tenant_id == 1,
            Skill.status == "enabled",
            Skill.review_status == "approved",
        )
        .order_by(Skill.code, Skill.id.desc())
    ).scalars().all()
    items = []
    seen_codes: set = set()
    for row in rows:
        if row.code in seen_codes:
            continue  # 同 code 多版本仅露出最新一行（id 倒序首行）
        seen_codes.add(row.code)
        if f"skill:{row.code}:use" not in permissions:
            continue
        if keyword:
            needle = keyword.strip().lower()
            haystack = f"{row.code} {row.name} {row.description or ''}".lower()
            if needle not in haystack:
                continue
        items.append(
            {
                "id": row.id,
                "code": row.code,
                "name": row.name,
                "description": row.description,
                "triggers": _triggers(row),
            }
        )
    return items


_DRAFT_CODE_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{0,49}$")


def draft_from_message(
    db: Session,
    message_id: int,
    name: Optional[str],
    description: Optional[str],
    user_id: int,
    ip: str,
) -> dict:
    """对话沉淀草稿（R10-18 P1）：取 assistant 文本消息生成 SKILL.md 草稿（frontmatter 预填）。

    前端另存后走 upload 流（草稿本身不落库，技能资产唯一入口=上传三道闸）。
    """
    message = db.get(ChatMessage, message_id)
    if message is None:
        raise BizError(BizCode.NOT_FOUND, "消息不存在", 404)
    if message.role != "assistant":
        raise BizError(BizCode.PARAM_INVALID, "仅支持 assistant 消息沉淀为技能草稿", 400)
    try:
        text = json.loads(message.content_json)["text"]
    except (ValueError, KeyError, TypeError):
        raise BizError(
            BizCode.PARAM_INVALID, "该消息不是可沉淀的文本消息（msg_type 须为 text）", 400
        )

    code = (name or f"draft-skill-{message_id}").strip()
    if not _DRAFT_CODE_PATTERN.match(code):
        raise BizError(
            BizCode.PARAM_INVALID,
            "name 须为小写字母/数字/中划线（首位字母或数字，≤50 字符），"
            f"当前值：{code!r}",
            400,
        )
    desc = (description or "").strip() or "由对话消息沉淀的技能草稿，请补充描述"
    draft = (
        "---\n"
        f"name: {code}\n"
        f"description: {desc}\n"
        "version: 1.0.0\n"
        "triggers:\n"
        "  - 待补充触发词\n"
        "---\n\n"
        f"# {code}\n\n"
        f"> 以下来自对话消息 #{message_id}，请整理为技能指令后另存为 zip 走上传流安装。\n\n"
        f"{text.strip()}\n"
    )
    return {"draft_skill_md": draft}
