"""插件框架服务（迭代 10 / T14，契约 §7.9，D10-1 案 A：插件=技能包的分发封装）。

口径要点：
- 插件 zip 结构：根级 plugin.json + skills/<code>.zip 若干（每个内含技能包=标准
  技能 zip，与技能上传同格式）；其余条目形态一律 40001；
- 解包防护复用 skill_package（import 不复制）：大小/条目上限热读、条目名穿越/
  绝对/盘符校验走 skill_package._check_entry_name 同一函数，两模块口径零漂移；
- manifest 校验：JSON 合法 + PluginManifest 结构 + code/name/version 形态 +
  contains.skills 非空且逐元素为技能 code 形态，缺项/非法一律 40001 字段级点名；
- install=注册内含技能包：逐技能包走 skill_service.upload_skill 同一安装流
  （解析/扫描/版本递增/落盘/审核口径零分叉）；全部技能包预检（解析+扫描+声明
  一致性）通过后才落库落盘，杜绝半截安装；
- enable/disable=联动技能启停：enable 取各 code 最新版本行，前置 review_status
  ='approved'（拍板⑧ 同口径，未审技能点名 40001）；disable/uninstall 停用该
  manifest 声明 code 的全部 enabled 行；启停经 skill_service.set_skill_status
  同一函数（skill.enable/skill.disable 审计留痕同口径）；
- uninstall=状态 'uninstalled' + 联动停用：插件行与技能行均保留留痕（不删行
  不删盘）；同 code+version 已卸载行再传 = 复活重装（UQ 语义内），非卸载态
  重复传 = 40901；
- 审计 plugin.install/plugin.enable/plugin.disable/plugin.uninstall，detail 含
  old_status→new_status 与联动技能清单。
"""
from __future__ import annotations

import io
import json
import logging
import re
import shutil
import zipfile
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import REPO_ROOT
from app.core.database import utcnow
from app.core.errors import BizCode, BizError
from app.models.plugin import Plugin
from app.models.skill import Skill
from app.schemas.common import iso_z
from app.schemas.plugin import PluginManifest
from app.services import audit_service, skill_package, skill_scanner, skill_service

logger = logging.getLogger(__name__)

__all__ = [
    "list_plugins",
    "upload_plugin",
    "set_plugin_status",
    "uninstall_plugin",
]

# 插件/技能 code 形态（install_path=plugins/{code}/ 落盘目录名的安全前提）
_CODE_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{0,49}$")
_VERSION_PATTERN = re.compile(r"^\d+(\.\d+)*$")
# 插件包内技能条目形态：skills/<code>.zip（插件 zip 仅允许 plugin.json 与该形态）
_SKILL_ENTRY_PATTERN = re.compile(r"^skills/([a-z0-9][a-z0-9-]{0,49})\.zip$")


def plugins_root() -> Path:
    """插件落盘根（REPO_ROOT/plugins）。"""
    return REPO_ROOT / "plugins"


# ---------------------------------------------------------------------------
# 序列化
# ---------------------------------------------------------------------------


def _manifest_of(row: Plugin) -> dict:
    try:
        return json.loads(row.manifest_json)
    except (ValueError, TypeError):
        return {}


def _skill_codes(row: Plugin) -> List[str]:
    """manifest 声明的内含技能 code 列表（联动启停的对象集）。"""
    contains = _manifest_of(row).get("contains") or {}
    skills = contains.get("skills")
    return [str(code) for code in skills] if isinstance(skills, list) else []


def _row_out(row: Plugin) -> dict:
    """列表/操作回显行（§7.9：manifest 摘要 contains.skills）。

    description/icon 为 2026-10-16 能力目录改版补的两个只读透出（卡片描述槽与图标槽
    此前无锚点，只能显示「无」）；manifest 未声明时恒 None，前端回落占位文案。
    """
    manifest = _manifest_of(row)
    contains = manifest.get("contains") or {}
    skills = contains.get("skills")
    return {
        "id": row.id,
        "code": row.code,
        "name": row.name,
        "version": row.version,
        "status": row.status,
        "description": _text_or_none(manifest.get("description")),
        "icon": _text_or_none(manifest.get("icon")),
        "contains": {
            "skills": [str(code) for code in skills] if isinstance(skills, list) else [],
            "connectors": contains.get("connectors") or [],
        },
        "created_at": iso_z(row.created_at),
    }


def _text_or_none(value) -> Optional[str]:
    """manifest 自由字段收口：非字符串或空串一律 None（前端按缺省渲染）。"""
    if isinstance(value, str):
        text = value.strip()
        return text or None
    return None


def _load_plugin(db: Session, plugin_id: int) -> Plugin:
    row = db.get(Plugin, plugin_id)
    if row is None or row.tenant_id != 1:
        raise BizError(BizCode.NOT_FOUND, "资源不存在或已被删除", 404)
    return row


# ---------------------------------------------------------------------------
# 列表
# ---------------------------------------------------------------------------


def list_plugins(db: Session) -> list:
    """插件列表（含 uninstalled 留痕行，id 倒序）。"""
    rows = db.execute(
        select(Plugin).where(Plugin.tenant_id == 1).order_by(Plugin.id.desc())
    ).scalars().all()
    return [_row_out(row) for row in rows]


# ---------------------------------------------------------------------------
# 安装（解包→manifest 校验→技能包预检→注册）
# ---------------------------------------------------------------------------


def _parse_plugin_zip(
    data: bytes, *, max_bytes: int, max_entries: int
) -> Tuple[dict, str, Dict[str, bytes]]:
    """解析插件 zip（防护全复用 skill_package），返回 (manifest dict, plugin.json 原文, {技能 code: zip 原文})。

    校验链：大小 → zip 可读 → 条目数 → 条目名（skill_package._check_entry_name
    穿越/绝对/盘符同一函数）→ 条目形态（仅 plugin.json 与 skills/<code>.zip）。
    manifest 缺/JSON 非法 → 40001。
    """
    if len(data) > max_bytes:
        raise BizError(
            BizCode.PARAM_INVALID,
            f"插件包大小 {len(data) // 1024 // 1024}MB 超过上限 "
            f"{max_bytes // 1024 // 1024}MB（skill.upload_max_mb）",
            400,
        )
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise BizError(BizCode.PARAM_INVALID, "上传文件不是合法的 zip 包", 400)

    with archive:
        infos = [info for info in archive.infolist() if not info.is_dir()]
        if len(infos) > max_entries:
            raise BizError(
                BizCode.PARAM_INVALID,
                f"插件包条目数 {len(infos)} 超过上限 {max_entries}（skill.zip_max_entries）",
                400,
            )
        files: Dict[str, bytes] = {}
        for info in infos:
            rel = skill_package._check_entry_name(info.filename)
            files[rel] = archive.read(info)

    if "plugin.json" not in files:
        raise BizError(
            BizCode.PARAM_INVALID, "插件包根目录缺 plugin.json（须位于 zip 根级）", 400
        )
    skill_zips: Dict[str, bytes] = {}
    for rel, content in files.items():
        if rel == "plugin.json":
            continue
        match = _SKILL_ENTRY_PATTERN.match(rel)
        if match is None:
            raise BizError(
                BizCode.PARAM_INVALID,
                f"插件包条目形态非法（仅允许 plugin.json 与 skills/<code>.zip）：{rel!r}",
                400,
            )
        skill_zips[match.group(1)] = content

    plugin_json_text = files["plugin.json"].decode("utf-8", errors="replace")
    try:
        manifest = json.loads(plugin_json_text)
    except ValueError:
        raise BizError(BizCode.PARAM_INVALID, "plugin.json 不是合法的 JSON", 400)
    if not isinstance(manifest, dict):
        raise BizError(BizCode.PARAM_INVALID, "plugin.json 顶层必须是 JSON 对象", 400)
    return manifest, plugin_json_text, skill_zips


def _validate_manifest(manifest: dict) -> PluginManifest:
    """manifest 结构 + 字段级语义校验（§7.9：name/version/contains.skills 必填 40001）。"""
    try:
        parsed = PluginManifest.model_validate(manifest)
    except ValidationError as exc:
        first = exc.errors()[0]
        loc = ".".join(str(part) for part in first.get("loc", ()))
        raise BizError(
            BizCode.PARAM_INVALID,
            f"plugin.json manifest 缺必填项或形态非法：{loc or 'root'}",
            400,
        )
    code = parsed.code.strip()
    if not _CODE_PATTERN.match(code):
        raise BizError(
            BizCode.PARAM_INVALID,
            "manifest code 须为小写字母/数字/中划线（首位字母或数字，≤50 字符），"
            f"当前值：{code!r}",
            400,
        )
    if not parsed.name.strip():
        raise BizError(BizCode.PARAM_INVALID, "manifest name 不能为空", 400)
    if not _VERSION_PATTERN.match(parsed.version.strip()):
        raise BizError(
            BizCode.PARAM_INVALID,
            f"manifest version 须为数字点分格式（如 1.0.0），当前值：{parsed.version!r}",
            400,
        )
    if not parsed.contains.skills:
        raise BizError(
            BizCode.PARAM_INVALID, "manifest contains.skills 必须为非空列表", 400
        )
    for skill_code in parsed.contains.skills:
        if not _CODE_PATTERN.match(skill_code.strip()):
            raise BizError(
                BizCode.PARAM_INVALID,
                "manifest contains.skills 元素须为技能 code 形态"
                "（小写字母/数字/中划线），"
                f"当前值：{skill_code!r}",
                400,
            )
    return parsed


def _precheck_skill_zips(
    db: Session, manifest: PluginManifest, skill_zips: Dict[str, bytes]
) -> None:
    """内含技能包全量预检（不落库不落盘）：解析 + 静态扫描 + manifest 声明一致性。"""
    declared = {code.strip() for code in manifest.contains.skills}
    provided = set(skill_zips.keys())
    missing = sorted(declared - provided)
    if missing:
        raise BizError(
            BizCode.PARAM_INVALID,
            f"manifest contains.skills 声明的技能未随包提供：{'、'.join(missing)}",
            400,
        )
    extra = sorted(provided - declared)
    if extra:
        raise BizError(
            BizCode.PARAM_INVALID,
            f"包内技能未在 manifest contains.skills 声明：{'、'.join(extra)}",
            400,
        )

    max_bytes, max_entries = skill_package.load_upload_limits(db)
    for code in sorted(skill_zips):
        # 与 skill_service.upload_skill 同口径解析（frontmatter name 须等于条目 code）
        package = skill_package.parse_skill_zip(
            skill_zips[code], max_bytes=max_bytes, max_entries=max_entries
        )
        if package.code != code:
            raise BizError(
                BizCode.PARAM_INVALID,
                f"技能包条目名与 SKILL.md frontmatter name 不一致："
                f"skills/{code}.zip 内含 name={package.code!r}",
                400,
            )
        text_files = {
            rel: content.decode("utf-8", errors="replace")
            for rel, content in package.files.items()
        }
        scan_report = skill_scanner.scan_skill_files(text_files)
        if scan_report["verdict"] != "pass":
            top = "；".join(
                f"{hit['file']}:{hit['line_no']} 命中 {hit['rule']}"
                for hit in scan_report["hits"][:3]
            )
            raise BizError(
                BizCode.PARAM_INVALID,
                f"内含技能包 {code} 静态扫描未通过"
                f"（命中 {len(scan_report['hits'])} 处禁则）：{top}",
                400,
            )


def _write_plugin_to_disk(code: str, files: Dict[str, bytes]) -> Path:
    """插件原文落盘 plugins/{code}/（同 code 覆盖式重写；逐条目 resolved 路径白名单复核）。"""
    root = plugins_root().resolve()
    target_dir = (plugins_root() / code).resolve()
    if root not in target_dir.parents:
        logger.error("插件落盘目录越出白名单：%r", code)
        raise BizError(BizCode.INTERNAL_ERROR, "服务器内部错误，请稍后重试", 500)
    if target_dir.exists():
        shutil.rmtree(target_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    for rel, content in files.items():
        dest = (target_dir / rel).resolve()
        if target_dir != dest and target_dir not in dest.parents:
            shutil.rmtree(target_dir, ignore_errors=True)
            logger.error("插件包条目落盘路径越出包目录：%r", rel)
            raise BizError(BizCode.PARAM_INVALID, f"插件包条目路径非法：{rel!r}", 400)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(content)
    return target_dir


def upload_plugin(db: Session, data: bytes, filename: str, user_id: int, ip: str) -> dict:
    """上传安装插件：解包 → manifest 校验 → 技能包预检 → 落库落盘 → 注册内含技能。

    预检（含静态扫描/声明一致性）全部通过后才写盘写库；内含技能注册走
    skill_service.upload_skill 同一安装流（扫描/审核/版本口径零分叉）。
    """
    if not filename.lower().endswith(".zip"):
        raise BizError(BizCode.PARAM_INVALID, "仅支持 .zip 插件包", 400)
    max_bytes, max_entries = skill_package.load_upload_limits(db)
    manifest_raw, plugin_json_text, skill_zips = _parse_plugin_zip(
        data, max_bytes=max_bytes, max_entries=max_entries
    )
    manifest = _validate_manifest(manifest_raw)
    _precheck_skill_zips(db, manifest, skill_zips)

    code, version = manifest.code.strip(), manifest.version.strip()
    existing = db.execute(
        select(Plugin).where(
            Plugin.tenant_id == 1, Plugin.code == code, Plugin.version == version
        )
    ).scalar_one_or_none()
    if existing is not None and existing.status != "uninstalled":
        raise BizError(
            BizCode.UNIQUE_CONFLICT,
            f"插件 {code} 版本 {version} 已存在（状态 {existing.status}）",
            409,
        )

    # 预检全过，落盘 + 落库（已卸载同 code+version 行复活重装；manifest_json=原文）
    all_files = {"plugin.json": plugin_json_text.encode("utf-8")}
    for entry_code, content in skill_zips.items():
        all_files[f"skills/{entry_code}.zip"] = content
    _write_plugin_to_disk(code, all_files)

    if existing is not None:
        row = existing
        row.name = manifest.name.strip()
        row.manifest_json = plugin_json_text
        row.install_path = f"plugins/{code}"
        row.status = "installed"
        row.created_by = user_id
        row.updated_at = utcnow()
    else:
        row = Plugin(
            tenant_id=1,
            code=code,
            name=manifest.name.strip(),
            version=version,
            manifest_json=plugin_json_text,
            install_path=f"plugins/{code}",
            status="installed",
            created_by=user_id,
        )
        db.add(row)
    db.flush()

    # 注册内含技能包（同口径安装流；upload_skill 内部逐技能 commit）
    skills_registered: List[dict] = []
    for skill_code in sorted(skill_zips):
        result = skill_service.upload_skill(
            db, skill_zips[skill_code], f"skills/{skill_code}.zip", user_id, ip
        )
        skills_registered.append(
            {
                "id": result["id"],
                "code": result["parse"]["code"],
                "version": result["parse"]["version"],
                "review_status": "pending",
                "status": "disabled",
            }
        )

    audit_service.write_audit(
        db,
        action="plugin.install",
        user_id=user_id,
        target=f"plugin:{row.id}",
        detail={
            "code": row.code,
            "version": row.version,
            "skills": [
                {"id": item["id"], "code": item["code"], "version": item["version"]}
                for item in skills_registered
            ],
            "file": filename,
        },
        ip=ip,
    )
    db.commit()
    db.refresh(row)
    return {
        "id": row.id,
        "manifest": manifest.model_dump(),
        "skills_registered": skills_registered,
    }


# ---------------------------------------------------------------------------
# 生命周期（enable/disable/uninstall，联动技能启停）
# ---------------------------------------------------------------------------


def _latest_skill_rows(db: Session, codes: List[str]) -> Dict[str, Skill]:
    """各 code 最新版本技能行（id 倒序首行；无行=该 code 缺席）。"""
    latest: Dict[str, Skill] = {}
    for code in codes:
        row = db.execute(
            select(Skill)
            .where(Skill.tenant_id == 1, Skill.code == code)
            .order_by(Skill.id.desc())
            .limit(1)
        ).scalar_one_or_none()
        if row is not None:
            latest[code] = row
    return latest


def _disable_linked_skills(
    db: Session, codes: List[str], user_id: int, ip: str
) -> List[str]:
    """联动停用：声明 code 的全部 enabled 行置 disabled（经 skill_service 同口径审计）。"""
    if not codes:
        return []
    rows = db.execute(
        select(Skill).where(
            Skill.tenant_id == 1,
            Skill.code.in_(codes),
            Skill.status == "enabled",
        )
    ).scalars().all()
    disabled: List[str] = []
    for row in rows:
        skill_service.set_skill_status(db, row.id, "disable", user_id, ip)
        disabled.append(row.code)
    return sorted(set(disabled))


def set_plugin_status(
    db: Session, plugin_id: int, action: str, user_id: int, ip: str
) -> dict:
    """启停（action=enable/disable），联动内含技能启停。

    enable：取各 code 最新版本行，前置 review_status='approved'（拍板⑧ 同口径，
    未审技能点名 40001 全或无）；已卸载插件 → 40001；同态请求=幂等直返。
    """
    row = _load_plugin(db, plugin_id)
    if row.status == "uninstalled":
        raise BizError(BizCode.PARAM_INVALID, "插件已卸载，不可执行启停操作", 400)
    target = "enabled" if action == "enable" else "disabled"
    if row.status == target:
        return _row_out(row)

    old_status = row.status
    codes = _skill_codes(row)
    if action == "enable":
        latest = _latest_skill_rows(db, codes)
        not_approved = sorted(
            code for code, skill in latest.items()
            if skill.review_status != "approved"
        )
        if not_approved:
            raise BizError(
                BizCode.PARAM_INVALID,
                f"内含技能未审核通过，请先在技能管理审核：{'、'.join(not_approved)}",
                400,
            )
        enabled: List[str] = []
        for code in codes:
            skill = latest.get(code)
            if skill is None:
                continue  # 技能行已删（安装后被清理）→ 跳过并在审计 detail 标注
            if skill.status != "enabled":
                skill_service.set_skill_status(db, skill.id, "enable", user_id, ip)
            enabled.append(code)
        row.status = "enabled"
        row.updated_at = utcnow()
        audit_service.write_audit(
            db,
            action="plugin.enable",
            user_id=user_id,
            target=f"plugin:{row.id}",
            detail={
                "code": row.code,
                "old_status": old_status,
                "new_status": "enabled",
                "skills_enabled": enabled,
                "skills_missing": sorted(set(codes) - set(latest.keys())),
            },
            ip=ip,
        )
    else:
        skills_disabled = _disable_linked_skills(db, codes, user_id, ip)
        row.status = "disabled"
        row.updated_at = utcnow()
        audit_service.write_audit(
            db,
            action="plugin.disable",
            user_id=user_id,
            target=f"plugin:{row.id}",
            detail={
                "code": row.code,
                "old_status": old_status,
                "new_status": "disabled",
                "skills_disabled": skills_disabled,
            },
            ip=ip,
        )
    db.commit()
    db.refresh(row)
    return _row_out(row)


def uninstall_plugin(db: Session, plugin_id: int, user_id: int, ip: str) -> dict:
    """卸载：状态 'uninstalled' + 联动停用内含技能（插件行/技能行/落盘均保留留痕）。"""
    row = _load_plugin(db, plugin_id)
    if row.status == "uninstalled":
        return {"deleted": True}  # 幂等直返
    old_status = row.status
    skills_disabled = _disable_linked_skills(db, _skill_codes(row), user_id, ip)
    row.status = "uninstalled"
    row.updated_at = utcnow()
    audit_service.write_audit(
        db,
        action="plugin.uninstall",
        user_id=user_id,
        target=f"plugin:{row.id}",
        detail={
            "code": row.code,
            "old_status": old_status,
            "new_status": "uninstalled",
            "skills_disabled": skills_disabled,
        },
        ip=ip,
    )
    db.commit()
    return {"deleted": True}
