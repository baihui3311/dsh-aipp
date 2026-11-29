"""技能包解析（迭代 10 / T05，规则 65 第一道闸：上传解析）。

职责：
- zipfile 解析（标准库，附录 A 零新依赖）；
- 大小/条目上限——sys_config 热读（skill.upload_max_mb / skill.zip_max_entries，
  D10-18：读取方每次经 get_config 取用，禁模块级固化；T04 sys_config_service
  并行建设窗口按 ORM 直读，契约 get_config(key, default=None) 就绪后自动切换）；
- 路径穿越防护（`..` 段/绝对路径/盘符/反斜杠规范化后复核，zip-slip 双保险）；
- SKILL.md frontmatter 自约束 YAML 子集解析器（附录 A：仅 key: value 单行标量 /
  key: [a, b] 行内列表 / key: 换行 - item 块列表三形态，~60 行标准库纯函数，
  严禁 PyYAML；规范蓝本=scripts/precheck_009_skill.py 同款函数）。

失败一律 BizError 40001（字段级错误文案，§7.4：缺 name/description/triggers/version
逐字段点名；对抗包文案明确，A2 素材）。
"""
from __future__ import annotations

import io
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import REPO_ROOT
from app.core.errors import BizCode, BizError
from app.models.config import SysConfig

# frontmatter 必填（name 即技能 code）；version/triggers 缺省注入（2026-09-08 标准技能包
# 兼容：MiniMax/Claude 等导出包 frontmatter 常仅 name+description，缺 version → 1.0.0、
# 缺 triggers → [code]，解析后 frontmatter dict 原地补全，scan_report/落库口径统一）
REQUIRED_KEYS = ["name", "description"]

# 技能 code 形态（install_path=skills/{code}/ 落盘目录名的安全前提）
_CODE_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{0,49}$")
_VERSION_PATTERN = re.compile(r"^\d+(\.\d+)*$")


def skills_root() -> Path:
    """技能落盘根（REPO_ROOT/skills；删除白名单前缀判定的基准）。"""
    return REPO_ROOT / "skills"


class FrontmatterError(ValueError):
    """frontmatter 不符合自约束子集或缺必填项。"""


def parse_frontmatter_subset(text: str) -> dict:
    """解析附录 A 自约束 YAML 子集 frontmatter（三形态），返回 dict。

    支持：① key: value 单行标量；② key: [a, b] 行内列表；③ key: 换行后 - item 块列表。
    除此之外的 YAML 特性（嵌套映射/多行标量/锚点等）一律报错——子集即全部。
    （precheck_009_skill.py 同款函数，T02 预检与 T05 上传同口径零漂移）
    """
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise FrontmatterError("frontmatter 缺失：首行必须为 ---")
    end = None
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            end = i
            break
    if end is None:
        raise FrontmatterError("frontmatter 缺失：未找到闭合 ---")

    result: dict = {}
    i = 1
    while i < end:
        raw = lines[i]
        line = raw.strip()
        i += 1
        if not line or line.startswith("#"):
            continue
        m = re.match(r"^([A-Za-z_][A-Za-z0-9_-]*)\s*:\s*(.*)$", line)
        if not m:
            raise FrontmatterError(
                f"frontmatter 第 {i} 行不符合子集形态（仅支持 key: value 与列表两种形态）：{line!r}"
            )
        key, value = m.group(1), m.group(2).strip()
        if value.startswith("[") and value.endswith("]"):
            inner = value[1:-1].strip()
            result[key] = [item.strip() for item in inner.split(",") if item.strip()] if inner else []
        elif value == "":
            # 块列表：后续连续的 - item 行
            items: list = []
            while i < end and lines[i].strip().startswith("- "):
                items.append(lines[i].strip()[2:].strip())
                i += 1
            if not items:
                raise FrontmatterError(f"frontmatter 键 {key!r} 为空值（子集不支持嵌套映射）")
            result[key] = items
        else:
            result[key] = value
    return result


def validate_frontmatter(frontmatter: dict) -> str:
    """必填校验 + 缺省注入（字段级 40001），通过返回技能 code（=name）。

    name/description 必填；version 缺省 → "1.0.0"（给了须数字点分）；triggers 缺省
    或清洗后为空 → [code]（给了须为列表）。补全发生在传入的 frontmatter dict 上
    （原地），调用方（parse_skill_zip）据此构建 ParsedPackage，口径统一。
    """
    for key in REQUIRED_KEYS:
        if key not in frontmatter:
            raise BizError(
                BizCode.PARAM_INVALID, f"SKILL.md frontmatter 缺必填项：{key}", 400
            )
    code = str(frontmatter["name"]).strip()
    if not _CODE_PATTERN.match(code):
        raise BizError(
            BizCode.PARAM_INVALID,
            "frontmatter name 须为小写字母/数字/中划线（首位字母或数字，≤50 字符），"
            f"当前值：{code!r}",
            400,
        )
    if not str(frontmatter["description"]).strip():
        raise BizError(BizCode.PARAM_INVALID, "frontmatter description 不能为空", 400)
    version = str(frontmatter.get("version", "")).strip() or "1.0.0"
    if not _VERSION_PATTERN.match(version):
        raise BizError(
            BizCode.PARAM_INVALID,
            f"frontmatter version 须为数字点分格式（如 1.0.0），当前值：{version!r}",
            400,
        )
    frontmatter["version"] = version
    triggers = frontmatter.get("triggers")
    if triggers is not None and not isinstance(triggers, list):
        raise BizError(
            BizCode.PARAM_INVALID, "frontmatter triggers 必须为列表", 400
        )
    cleaned = [str(item).strip() for item in (triggers or []) if str(item).strip()]
    frontmatter["triggers"] = cleaned or [code]
    return code


def get_config_value(db: Session, key: str, default=None):
    """sys_config 热读（D10-18：每次经 get_config 取用，禁模块级固化）。

    T04 sys_config_service.get_config 契约已冻结：get_config(key, default=None, db=None)
    （缓存+写路径即时失效）；导入失败（并行建设窗口）按 ORM 直读兜底。
    """
    try:
        from app.services import sys_config_service  # type: ignore

        return sys_config_service.get_config(key, default, db=db)
    except ImportError:
        pass
    row = db.execute(
        select(SysConfig).where(SysConfig.tenant_id == 1, SysConfig.cfg_key == key)
    ).scalar_one_or_none()
    if row is None:
        return default
    if row.value_type == "int":
        return int(row.cfg_value)
    if row.value_type == "bool":
        return row.cfg_value.strip().lower() in ("1", "true", "yes", "on")
    return row.cfg_value


def load_upload_limits(db: Session) -> tuple[int, int]:
    """上传上限（max_bytes, max_entries），sys_config 热读；缺键回落 20MB/200。"""
    max_mb = int(get_config_value(db, "skill.upload_max_mb", 20))
    max_entries = int(get_config_value(db, "skill.zip_max_entries", 200))
    return max_mb * 1024 * 1024, max_entries


@dataclass
class ParsedPackage:
    """解析产物（内存态，不落盘；落盘归 skill_service）。"""

    code: str
    frontmatter: dict
    version: str
    description: str
    triggers: List[str]
    files: Dict[str, bytes] = field(default_factory=dict)  # {相对路径(正斜杠): 原文}
    has_scripts: bool = False
    skill_md: str = ""


def _check_entry_name(raw_name: str) -> str:
    """条目名校验（zip-slip 第一闸）：返回正斜杠规范化相对路径，非法即 40001。

    拒绝：`..` 段、绝对路径（/ 或 \\ 开头）、盘符（C:）、空段、反斜杠规范化后穿越。
    """
    name = raw_name.replace("\\", "/")
    if not name or name.startswith("/"):
        raise BizError(
            BizCode.PARAM_INVALID, f"技能包条目含非法绝对路径：{raw_name!r}", 400
        )
    if re.match(r"^[A-Za-z]:", name):
        raise BizError(
            BizCode.PARAM_INVALID, f"技能包条目含盘符路径：{raw_name!r}", 400
        )
    segments = [seg for seg in name.split("/")]
    if any(seg == ".." for seg in segments):
        raise BizError(
            BizCode.PARAM_INVALID, f"技能包条目含路径穿越（..）：{raw_name!r}", 400
        )
    if any(seg in ("", ".") for seg in segments[:-1]) or segments[-1] in ("", "."):
        # 空段（a//b）/单点段（a/./b）属异常形态（目录条目由调用方 is_dir 先行剔除）
        raise BizError(
            BizCode.PARAM_INVALID, f"技能包条目路径形态非法：{raw_name!r}", 400
        )
    return name


def read_zip_files(data: bytes, *, max_bytes: int, max_entries: int) -> Dict[str, bytes]:
    """zip 解包到内存 dict（技能包/专家套件共用）：大小→zip 可读→条目数→条目名
    （穿越/绝对/盘符）逐条校验，非法即 BizError 40001。"""
    if len(data) > max_bytes:
        raise BizError(
            BizCode.PARAM_INVALID,
            f"包大小 {len(data) / 1024 / 1024:.1f}MB 超过上限 "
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
                f"包条目数 {len(infos)} 超过上限 {max_entries}（skill.zip_max_entries）",
                400,
            )
        files: Dict[str, bytes] = {}
        for info in infos:
            rel = _check_entry_name(info.filename)
            files[rel] = archive.read(info)
    return files


def parse_skill_files(files: Dict[str, bytes]) -> ParsedPackage:
    """从内存文件集解析技能包（parse_skill_zip 的文件级核心，专家套件联动技能复用）。

    根级 SKILL.md；整包条目恰好全部位于单一顶层目录下（如 MiniMax/Claude 导出包
    digital-hunter/SKILL.md）视为包根剥前缀——两种布局皆不满足 → 40001。
    """
    if "SKILL.md" not in files:
        tops = sorted({rel.split("/")[0] for rel in files})
        if len(tops) == 1 and f"{tops[0]}/SKILL.md" in files:
            shift = f"{tops[0]}/"
            files = {rel[len(shift):]: content for rel, content in files.items()}
        else:
            raise BizError(
                BizCode.PARAM_INVALID,
                "技能包根目录缺 SKILL.md（须位于 zip 根级，或全部条目位于"
                "含 SKILL.md 的单一顶层目录内）",
                400,
            )
    skill_md = files["SKILL.md"].decode("utf-8", errors="replace")
    try:
        frontmatter = parse_frontmatter_subset(skill_md)
    except FrontmatterError as exc:
        raise BizError(BizCode.PARAM_INVALID, f"SKILL.md {exc}", 400)
    code = validate_frontmatter(frontmatter)

    triggers = [str(item).strip() for item in frontmatter["triggers"] if str(item).strip()]
    package = ParsedPackage(
        code=code,
        frontmatter=frontmatter,
        version=str(frontmatter["version"]).strip(),
        description=str(frontmatter["description"]).strip(),
        triggers=triggers,
        files=files,
        has_scripts=any(rel.split("/")[0] == "scripts" for rel in files),
        skill_md=skill_md,
    )
    return package


def parse_skill_zip(data: bytes, *, max_bytes: int, max_entries: int) -> ParsedPackage:
    """解析技能 zip 包（纯函数式，上限由调用方热读后传入），非法即 BizError 40001。

    校验链：大小 → zip 可读 → 条目数 → 条目名（穿越/绝对/盘符）→ 根级 SKILL.md →
    frontmatter 子集解析与必填校验。通过返回 ParsedPackage（files 为内存原文，
    相对路径以 SKILL.md 所在层为根）。
    """
    files = read_zip_files(data, max_bytes=max_bytes, max_entries=max_entries)
    return parse_skill_files(files)


def bump_version(versions: List[str]) -> str:
    """既有版本集合的下一版本（§7.4：同 code 已有 → version 递增一行）。

    数字点分段末位 +1（max 按数值元组比较）；空集/全不可解析 → "0.1"。
    """
    best: tuple = (0,)
    parsed_any = False
    for ver in versions:
        try:
            parts = tuple(int(seg) for seg in str(ver).split("."))
        except ValueError:
            continue
        parsed_any = True
        if parts > best:
            best = parts
    if not parsed_any:
        return "0.1"
    return ".".join(str(seg) for seg in (*best[:-1], best[-1] + 1))
