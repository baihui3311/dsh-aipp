"""专家套件安装（2026-09-08，参考千问办公专家套件）：zip 包 → 专家 + 联动技能一步装齐。

套件包格式（2026-09-17 起多方言兼容，统一归一为 expert.json 口径后走同一管线）：
- 千问/WorkBuddy 导出包：根 expert.json（name=专家 code / display_name / alias /
  description / version / tags / skills[{logical_name,trigger,path}]）+ 根 SKILL.md
  （frontmatter 容忍缺失，正文=system_prompt）+ skills/{name}/ 子目录；
- assistant 导出包：根 assistant.json（{type,id,name,description}，code 取 id 首段）
  + 根 agent.md（专家指令正文）+ skills/{name}/SKILL.md 同构直用；
- CodeBuddy 插件包：.codebuddy-plugin/plugin.json（displayName/description/teamInfo）
  + agents/*.md——leadAgent 即专家指令，成员 agent 转为 skills/{id}/SKILL.md。
  子包 frontmatter 宽容整形（`description: |` 多行标量折叠单行，见 _flatten_frontmatter）；
- 纯技能散包（2026-09-17 第六批收编第四方言）：仅 SKILL.md（根级或单一顶层目录，
  无任一方言标记）——frontmatter name=code，正文=专家 system_prompt，整包转
  skills/{code}/ 作为唯一联动技能，一步装成「专家+技能」（同 code 双实体）。

口径：
- 管理操作（expert:manage 守门），安装意图=套件完整性背书：联动技能扫描 pass 即
  review_status='approved' + status='enabled'（区别于散包上传 pending+disabled 三道闸），
  并即时创建 skill:{code}:use 使用点授权（复用技能启用时点授权通道）；
- 全量解析+扫描先行（硬禁则任一子包命中 → 40001 整体拒装，不落库不落盘半截包；
  SUITE_SOFT_RULES 软规则——纯文档引用 URL——降级警告留痕 suite_soft_hits）；
- 联动技能同 code 已有 → 版本递增新行（同技能上传语义）；暂存→正式盘原子切换；
- 专家 upsert：同 code 更新（name/persona/system_prompt/重绑技能），否则新建；
  persona_json 扩展键携带套件溯源（alias/tags/suite_version/suite_source），零 DDL；
- 审计 expert.suite_install 单条落库（含联动技能清单）。
"""
from __future__ import annotations

import io
import json
import re
import zipfile
from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import BizCode, BizError
from app.models.expert import Expert, ExpertSkill
from app.services import audit_service, skill_package, skill_scanner
from app.services.skill_service import (
    _ensure_use_point,
    _promote_staging_to_install,
    _write_package_to_staging,
)

# 专家 code 形态（同 schemas/expert.py 口径；套件 name 即 code）
_CODE_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{1,49}$")

# 方言判定标记（2026-09-17 多方言兼容）：包根任一标记命中即认定为专家套件包。
# 千问/WorkBuddy=expert.json；assistant 导出包=assistant.json+agent.md；
# CodeBuddy 插件包=.codebuddy-plugin/plugin.json+agents/*.md。
_DIALECT_MARKERS = ("expert.json", "assistant.json", ".codebuddy-plugin/plugin.json")


def _strip_frontmatter(text: str) -> str:
    """SKILL.md 正文提取：frontmatter 容忍缺失（有则剥除，无则全文即正文）。"""
    try:
        skill_package.parse_frontmatter_subset(text)
    except skill_package.FrontmatterError:
        return text.strip()
    lines = text.splitlines()
    end = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
    return "\n".join(lines[end + 1:]).strip()


def looks_like_expert_suite(data: bytes) -> bool:
    """轻量判定 zip 是否为专家套件包（方言标记：expert.json / assistant.json /
    .codebuddy-plugin/plugin.json，根级或单一顶层目录内）。

    技能上传入口防呆用（2026-09-17 改版）：套件包误传「技能」页时给出指路报错，
    而非把套件根 SKILL.md 当技能静默装成单技能（历史陷阱：根 frontmatter 合法，
    parse_skill_files 剥顶层目录后可解析成功）。坏 zip 一律返回 False 走原报错链。
    """
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = [n for n in archive.namelist() if not n.endswith("/")]
            if any(m in names for m in _DIALECT_MARKERS):
                return True
            tops = {n.split("/", 1)[0] for n in names if "/" in n}
            if len(tops) == 1 and any(
                f"{next(iter(tops))}/{m}" in names for m in _DIALECT_MARKERS
            ):
                return True
    except (zipfile.BadZipFile, OSError):
        return False
    return False


def _normalize_root(files: Dict[str, bytes]) -> Dict[str, bytes]:
    """包根归一：根无方言标记且条目恰好全部位于单一顶层目录时剥前缀
    （senior-developer-expert/… 导出布局，同技能包顶层目录兼容口径）。
    无标记但仅 SKILL.md（根级或单一顶层目录）= 纯技能散包，放行交
    _resolve_dialect 走第四方言适配（2026-09-17 第六批收编）。"""
    if any(marker in files for marker in _DIALECT_MARKERS):
        return files
    tops = sorted({rel.split("/")[0] for rel in files})
    if len(tops) == 1 and any(f"{tops[0]}/{m}" in files for m in _DIALECT_MARKERS):
        return _strip_single_top(files, tops[0])
    if "SKILL.md" in files:
        return files
    if len(tops) == 1 and f"{tops[0]}/SKILL.md" in files:
        return _strip_single_top(files, tops[0])
    raise BizError(
        BizCode.PARAM_INVALID,
        "专家套件包根缺 expert.json（支持的套件格式：千问/WorkBuddy 导出包"
        "（expert.json）、assistant 导出包（agent.md + assistant.json）、"
        "CodeBuddy 插件包（.codebuddy-plugin/plugin.json + agents/）、"
        "纯技能包（仅 SKILL.md））",
        400,
    )


def _strip_single_top(files: Dict[str, bytes], top: str) -> Dict[str, bytes]:
    shift = f"{top}/"
    return {rel[len(shift):]: content for rel, content in files.items()}


def _flatten_frontmatter(text: str) -> str:
    """方言子包 SKILL.md frontmatter 宽容整形（2026-09-17）：第三方导出包常用
    `description: |` 多行标量、悬行续接等子集外形态，parse_frontmatter_subset
    会拒收；此处把 frontmatter 块整形回子集形态（多行标量折叠单行、悬行续接
    前键值），正文原样保留。仅方言适配层调用——技能上传主链路仍走严格子集解析。
    已是子集合法形态则原样返回。"""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return text
    end = None
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            end = i
            break
    if end is None:
        return text
    try:
        skill_package.parse_frontmatter_subset(text)
        return text
    except skill_package.FrontmatterError:
        pass
    out: List[str] = []
    last_key: Optional[str] = None
    multiline = False
    buf: List[str] = []

    def _emit_buf() -> None:
        """续接缓冲发射（2026-09-17 第六批补两形态）：全 `- item` 行按子集块列表
        原样发射（tags 列表等）；否则折叠单行标量并剥成对引号（`version: "1.0.0"`
        带引号会被数字点分校验拒）。发射后清空缓冲，幂等可重复调用。"""
        if not buf:
            return
        if all(b.startswith("- ") for b in buf):
            out.append(f"{last_key}:")
            out.extend(buf)
        else:
            out.append(f"{last_key}: {_strip_yaml_quotes(' '.join(buf))}")
        buf.clear()

    for raw in lines[1:end]:
        s = raw.strip()
        if multiline:
            m = re.match(r"^([A-Za-z_][A-Za-z0-9_-]*)\s*:\s*(.*)$", s)
            if s and (raw[:1] in (" ", "\t") or not m):
                buf.append(s)
                continue
            _emit_buf()
            multiline = False
            buf = []
            if not s:
                continue
        m = re.match(r"^([A-Za-z_][A-Za-z0-9_-]*)\s*:\s*(.*)$", s)
        if m:
            key, value = m.group(1), m.group(2).strip()
            if value in ("|", ">", "|-", ">-", "|+", ">+"):
                last_key, multiline, buf = key, True, []
                continue
            if not value:
                # 空值键（2026-09-17 业务蓝图套件批次：导出器丢出的裸 `metadata:`
                # 等，子集解析按嵌套映射拒收）——进入续接收集；无续接内容则整键丢弃。
                last_key, multiline, buf = key, True, []
                continue
            out.append(f"{key}: {_strip_yaml_quotes(value)}")
            last_key = key
            continue
        if s.startswith("- ") and last_key:
            out.append(s)
            continue
        if out and last_key and s:
            out[-1] = f"{out[-1]} {s}"
    _emit_buf()
    return "\n".join(["---", *out, "---", *lines[end + 1:]])


def _strip_yaml_quotes(value: str) -> str:
    """剥成对 YAML 引号（2026-09-17 第六批）：第三方导出器常给标量加引号，
    子集解析按字面保留，version 带引号会挂数字点分校验。仅方言整形层使用。"""
    v = value.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in ("\"", "'"):
        return v[1:-1].strip()
    return v


def _flatten_dialect_sub_skills(files: Dict[str, bytes]) -> Dict[str, bytes]:
    """对方言包内 skills/*/SKILL.md 应用 frontmatter 宽容整形（正文不动）。"""
    adapted = dict(files)
    for rel, content in files.items():
        parts = rel.split("/")
        if len(parts) == 3 and parts[0] == "skills" and parts[2] == "SKILL.md":
            adapted[rel] = _flatten_frontmatter(
                content.decode("utf-8", errors="replace")
            ).encode("utf-8")
    return adapted


def _adapt_assistant_dialect(files: Dict[str, bytes]) -> tuple[dict, Dict[str, bytes]]:
    """assistant 导出包归一（2026-09-17）：agent.md=专家指令正文，
    assistant.json={type,id,name,description}，skills/*/SKILL.md 同构直用。
    code 取 id 首段（下划线后缀剥离，如 ai-negotiation-specialist_p3z8jl）。"""
    try:
        raw = json.loads(files["assistant.json"].decode("utf-8", errors="replace"))
    except (ValueError, UnicodeDecodeError):
        raise BizError(BizCode.PARAM_INVALID, "assistant.json 不是合法的 JSON 文件", 400)
    if not isinstance(raw, dict):
        raise BizError(BizCode.PARAM_INVALID, "assistant.json 顶层须为 JSON 对象", 400)
    aid = str(raw.get("id", "")).strip().lower()
    code = aid.split("_", 1)[0] if aid else ""
    if not _CODE_PATTERN.match(code):
        raise BizError(
            BizCode.PARAM_INVALID,
            "assistant.json id 无法推导合法专家 code（小写字母/数字/中划线，"
            f"2-50 字符）：{aid!r}",
            400,
        )
    meta = {
        "name": code,
        "display_name": str(raw.get("name") or code).strip(),
        "description": str(raw.get("description") or "").strip(),
        "version": "1.0.0",
        "tags": [],
        "skills": [],
    }
    adapted = dict(files)
    adapted["SKILL.md"] = files["agent.md"]
    return meta, _flatten_dialect_sub_skills(adapted)


def _adapt_codebuddy_dialect(files: Dict[str, bytes]) -> tuple[dict, Dict[str, bytes]]:
    """CodeBuddy 插件包归一（2026-09-17）：.codebuddy-plugin/plugin.json 元数据，
    agents/*.md 中 leadAgent 即专家指令，成员 agent 各自转为 skills/{id}/SKILL.md
    （agent md 自带 name/description frontmatter，parse_skill_files 直解析）。"""
    try:
        raw = json.loads(
            files[".codebuddy-plugin/plugin.json"].decode("utf-8", errors="replace")
        )
    except (ValueError, UnicodeDecodeError):
        raise BizError(
            BizCode.PARAM_INVALID, ".codebuddy-plugin/plugin.json 不是合法的 JSON 文件", 400
        )
    if not isinstance(raw, dict):
        raise BizError(
            BizCode.PARAM_INVALID, ".codebuddy-plugin/plugin.json 顶层须为 JSON 对象", 400
        )
    code = str(raw.get("name", "")).strip().lower()
    if not _CODE_PATTERN.match(code):
        raise BizError(
            BizCode.PARAM_INVALID,
            "plugin.json name 须为小写字母/数字/中划线（首位字母或数字，2-50 字符），"
            f"当前值：{code!r}",
            400,
        )

    def _loc(field: Any, fallback: str = "") -> str:
        if isinstance(field, dict):
            return str(field.get("zh") or field.get("en") or fallback).strip()
        return str(field or fallback).strip()

    display_name = _loc(raw.get("displayName"), code)
    description = _loc(raw.get("displayDescription"), str(raw.get("description") or ""))
    tags_raw = raw.get("tags")
    if isinstance(tags_raw, dict):
        tags = [str(t) for t in (tags_raw.get("zh") or tags_raw.get("en") or []) if str(t).strip()]
    else:
        tags = [str(t) for t in (tags_raw or []) if str(t).strip()]

    agents = sorted({
        rel.split("/")[1][:-3]
        for rel in files
        if rel.startswith("agents/") and rel.endswith(".md") and len(rel.split("/")) == 2
    })
    if not agents:
        raise BizError(
            BizCode.PARAM_INVALID, "CodeBuddy 插件包缺 agents/*.md（无专家指令可用）", 400
        )
    team_info = raw.get("teamInfo") if isinstance(raw.get("teamInfo"), dict) else {}
    lead = str(raw.get("agentName") or team_info.get("leadAgent") or agents[0]).strip()
    if lead not in agents:
        lead = agents[0]
    members = [m for m in (team_info.get("memberAgents") or []) if m in agents and m != lead]
    if not members:
        members = [a for a in agents if a != lead]

    adapted: Dict[str, bytes] = {
        "SKILL.md": files[f"agents/{lead}.md"],
        **{f"skills/{m}/SKILL.md": files[f"agents/{m}.md"] for m in sorted(members)},
    }
    meta = {
        "name": code,
        "display_name": display_name,
        "description": description,
        "version": str(raw.get("version") or "1.0.0").strip() or "1.0.0",
        "tags": tags,
        "skills": [],
    }
    return meta, _flatten_dialect_sub_skills(adapted)


def _adapt_single_skill_dialect(files: Dict[str, bytes]) -> tuple[dict, Dict[str, bytes]]:
    """纯技能散包归一（2026-09-17 第六批第四方言）：仅 SKILL.md（无任一方言标记）
    的技能包——专家指令与技能同源：frontmatter name=code，正文=专家 system_prompt，
    整包转 skills/{code}/ 作为唯一联动技能，一步装成「专家+技能」（同 code 双实体，
    服务商机识别/方案撰写师两附件实证）。frontmatter 宽容整形同方言口径
    （`description: |` 多行标量等第三方导出形态，技能上传主链路仍严格不受影响）。"""
    raw = files["SKILL.md"].decode("utf-8", errors="replace")
    flattened = _flatten_frontmatter(raw)
    try:
        fm = skill_package.parse_frontmatter_subset(flattened)
    except skill_package.FrontmatterError as exc:
        raise BizError(
            BizCode.PARAM_INVALID, f"SKILL.md frontmatter 无法解析：{exc}", 400
        )
    code = str(fm.get("name", "")).strip().lower()
    if not _CODE_PATTERN.match(code):
        raise BizError(
            BizCode.PARAM_INVALID,
            "SKILL.md frontmatter name 无法作为专家 code（小写字母/数字/中划线，"
            f"2-50 字符）：{code!r}",
            400,
        )
    adapted: Dict[str, bytes] = {
        "SKILL.md": flattened.encode("utf-8"),
        f"skills/{code}/SKILL.md": flattened.encode("utf-8"),
    }
    for rel, content in files.items():
        if rel != "SKILL.md":
            adapted[f"skills/{code}/{rel}"] = content
    meta = {
        "name": code,
        "display_name": str(fm.get("name") or code).strip(),
        "description": str(fm.get("description") or "").strip(),
        "version": str(fm.get("version") or "1.0.0").strip() or "1.0.0",
        "tags": [str(t).strip() for t in (fm.get("tags") or []) if str(t).strip()],
        "skills": [],
    }
    return meta, adapted


def _resolve_dialect(files: Dict[str, bytes]) -> tuple[dict, Dict[str, bytes]]:
    """方言归一：expert.json 口径直读；assistant/CodeBuddy/纯技能散包先适配再走同管线。"""
    if "expert.json" in files:
        return _parse_meta(files), files
    if "assistant.json" in files and "agent.md" in files:
        return _adapt_assistant_dialect(files)
    if ".codebuddy-plugin/plugin.json" in files:
        return _adapt_codebuddy_dialect(files)
    if "SKILL.md" in files:
        return _adapt_single_skill_dialect(files)
    raise BizError(
        BizCode.PARAM_INVALID,
        "专家套件包根缺 expert.json（支持的套件格式：千问/WorkBuddy 导出包"
        "（expert.json）、assistant 导出包（agent.md + assistant.json）、"
        "CodeBuddy 插件包（.codebuddy-plugin/plugin.json + agents/）、"
        "纯技能包（仅 SKILL.md））",
        400,
    )


def _parse_meta(files: Dict[str, bytes]) -> dict:
    """expert.json 解析与必填校验（name/display_name 必填；skills 可空）。"""
    try:
        meta = json.loads(files["expert.json"].decode("utf-8", errors="replace"))
    except (ValueError, UnicodeDecodeError):
        raise BizError(BizCode.PARAM_INVALID, "expert.json 不是合法的 JSON 文件", 400)
    if not isinstance(meta, dict):
        raise BizError(BizCode.PARAM_INVALID, "expert.json 顶层须为 JSON 对象", 400)
    code = str(meta.get("name", "")).strip()
    if not _CODE_PATTERN.match(code):
        raise BizError(
            BizCode.PARAM_INVALID,
            "expert.json name 须为小写字母/数字/中划线（首位字母或数字，2-50 字符），"
            f"当前值：{code!r}",
            400,
        )
    display = str(meta.get("display_name", "")).strip()
    if not display:
        raise BizError(BizCode.PARAM_INVALID, "expert.json 缺 display_name", 400)
    if not isinstance(meta.get("skills", []), list):
        raise BizError(BizCode.PARAM_INVALID, "expert.json skills 须为列表", 400)
    return meta


def _suite_skill_dirs(files: Dict[str, bytes]) -> Dict[str, Dict[str, bytes]]:
    """联动技能子包提取：skills/{name}/ 下含 SKILL.md 的目录 → 剥前缀后的文件集。"""
    dirs: Dict[str, Dict[str, bytes]] = {}
    for rel, content in files.items():
        parts = rel.split("/")
        if len(parts) < 2 or parts[0] != "skills" or not parts[1]:
            continue
        dirs.setdefault(parts[1], {})["/".join(parts[2:])] = content
    return {name: sub for name, sub in dirs.items() if "SKILL.md" in sub}


def _split_text_files(sub_files: Dict[str, bytes]) -> Dict[str, str]:
    return {
        rel: content.decode("utf-8", errors="replace")
        for rel, content in sub_files.items()
    }


def install_suite(db: Session, data: bytes, filename: str, user_id: int, ip: str) -> dict:
    """安装专家套件：解析→全量扫描→联动技能落库启用→专家 upsert→审计，单事务。"""
    if not filename.lower().endswith(".zip"):
        raise BizError(BizCode.PARAM_INVALID, "仅支持 .zip 专家套件包", 400)
    max_bytes, max_entries = skill_package.load_upload_limits(db)
    files = skill_package.read_zip_files(data, max_bytes=max_bytes, max_entries=max_entries)
    files = _normalize_root(files)
    meta, files = _resolve_dialect(files)
    code = str(meta["name"]).strip()

    skill_md = files.get("SKILL.md")
    if skill_md is None:
        raise BizError(BizCode.PARAM_INVALID, "专家套件包根缺 SKILL.md（专家指令正文）", 400)
    system_prompt = _strip_frontmatter(skill_md.decode("utf-8", errors="replace"))
    if not system_prompt:
        raise BizError(BizCode.PARAM_INVALID, "SKILL.md 正文为空，专家指令不可为空", 400)

    # ---- 全量解析 + 扫描（硬禁则任一命中即整体拒装；软规则降级警告留痕） ----
    # 套件通道硬禁则边界（2026-09-17 项目管理套件批次收敛）：仅
    # SUITE_SOFT_RULES（URL/subprocess/shell 词面/盘符/script 标签/相对路径，
    # 五附件实证几乎全为文档模板内容）恒降级警告留痕；no-outbound-call 按
    # 命中文件类型分档（说明文档降级、代码文件硬拒）；no-sensitive-path
    # 恒硬。散包上传不受影响仍全硬。
    def _is_soft_hit(hit: dict) -> bool:
        if hit["rule"] in skill_scanner.SUITE_SOFT_RULES:
            return True
        return hit["rule"] in skill_scanner.SUITE_DOC_SOFT_RULES and hit["file"].lower().endswith(
            skill_scanner.SUITE_PROSE_EXTS
        )

    parsed: List[tuple[str, Any, dict]] = []
    for name, sub_files in sorted(_suite_skill_dirs(files).items()):
        package = skill_package.parse_skill_files(sub_files)
        scan = skill_scanner.scan_skill_files(_split_text_files(sub_files))
        soft_hits = [h for h in scan["hits"] if _is_soft_hit(h)]
        hard_hits = [h for h in scan["hits"] if not _is_soft_hit(h)]
        if hard_hits:
            top = "；".join(
                f"{hit['file']}:{hit['line_no']} 命中 {hit['rule']}"
                for hit in hard_hits[:3]
            )
            raise BizError(
                BizCode.PARAM_INVALID,
                f"联动技能 {package.code} 静态扫描未通过（命中 {len(hard_hits)} 处禁则）：{top}",
                400,
            )
        scan = dict(scan, verdict="pass", suite_soft_hits=soft_hits)
        parsed.append((name, package, scan))

    # ---- 联动技能落库（approved+enabled；同 code 版本递增） + 落盘切换 ----
    installed_skills: List[Dict[str, Any]] = []
    skill_id_by_code: Dict[str, int] = {}
    from app.models.skill import Skill

    for name, package, scan in parsed:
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
        row = Skill(
            tenant_id=1,
            code=package.code,
            name=str(package.frontmatter["name"]).strip(),
            version=version,
            description=package.description,
            triggers_json=json.dumps(package.triggers, ensure_ascii=False),
            source="suite",
            install_path=f"skills/{package.code}",
            has_scripts=package.has_scripts,
            scan_report_json=json.dumps(
                {
                    "checker": "expert_suite_install",
                    "skill_code": package.code,
                    "suite": code,
                    "frontmatter": package.frontmatter,
                    "has_scripts": package.has_scripts,
                    "scan": scan,
                    "verdict": scan["verdict"],
                    "suite_soft_hits": scan.get("suite_soft_hits", []),
                },
                ensure_ascii=False,
            ),
            review_status="approved",
            status="enabled",
            created_by=user_id,
        )
        db.add(row)
        db.flush()
        _write_package_to_staging(package.code, package.files)
        _promote_staging_to_install(package.code)
        _ensure_use_point(db, package.code)
        skill_id_by_code[package.code] = int(row.id)
        installed_skills.append({"code": package.code, "name": package.frontmatter["name"], "version": version})

    # ---- 专家 upsert（persona 扩展键携带套件溯源） ----
    persona = {
        "role": str(meta.get("description") or meta["display_name"]).strip(),
        "tone": str(meta.get("alias") or "").strip(),
        "boundary": "以专家套件指令（SKILL.md）为准",
        "alias": str(meta.get("alias") or "").strip(),
        "tags": [str(t) for t in (meta.get("tags") or []) if str(t).strip()],
        "suite_version": str(meta.get("version") or "1.0.0"),
        "suite_source": "expert-suite",
    }
    persona_json = json.dumps(persona, ensure_ascii=False)
    expert = db.scalar(select(Expert).where(Expert.tenant_id == 1, Expert.code == code))
    created = expert is None
    if expert is None:
        expert = Expert(
            tenant_id=1,
            code=code,
            name=str(meta["display_name"]).strip(),
            persona_json=persona_json,
            system_prompt=system_prompt,
            status="active",
            created_by=user_id,
        )
        db.add(expert)
        db.flush()
    else:
        expert.name = str(meta["display_name"]).strip()
        expert.persona_json = persona_json
        expert.system_prompt = system_prompt
        expert.status = "active"
    db.query(ExpertSkill).filter(ExpertSkill.expert_id == expert.id).delete()
    for skill_id in sorted(skill_id_by_code.values()):
        db.add(ExpertSkill(expert_id=int(expert.id), skill_id=skill_id))

    audit_service.write_audit(
        db,
        action="expert.suite_install",
        user_id=user_id,
        target=f"expert:{expert.id}",
        detail={
            "code": code,
            "display_name": meta["display_name"],
            "suite_version": persona["suite_version"],
            "op": "create" if created else "update",
            "skills": installed_skills,
            "file": filename,
        },
        ip=ip,
    )
    db.commit()
    db.refresh(expert)
    return {
        "expert": {
            "id": int(expert.id),
            "code": expert.code,
            "name": expert.name,
            "status": expert.status,
        },
        "skills_installed": installed_skills,
        "op": "create" if created else "update",
    }
