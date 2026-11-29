r"""技能 @唤起与运行时注入（迭代 10 / T06，D10-21 全量，串行链 S1，R10-05）；
渐进披露改造（ADK 对照收口 #128）：SKILL_CONTEXT 段改为清单注入（code/名称/
一句话描述），SKILL.md 正文改由 read_skill 工具按需拉取（见 tool_service），
多技能多轮场景不再为每轮整篇注入全文。

职责（挂 chat_service.prepare_chat 既有管线，DS_TOOLS/KB_CONTEXT 同位，零新管线）：
- @code 唤起解析：用户消息文本中 `@code` 形态（词边界，邮箱形态排除），
  首匹配 1 个 + 智能体预绑定 agent_skill_binding 全量 → 本轮技能集（D10-21②）；
- 逐点授权校验：技能不存在/未启用/未审核通过 → 静默忽略（视同未 @，防试探
  存在性）；可用但未持 skill:{code}:use 使用点 → 40301（使用点即授权，装配闸，
  规则 66，授权只进种子/管理操作不进代码）；
- SKILL_CONTEXT 清单段装配：build_system_prompt 裁剪后追加
  `<!--SKILL_CONTEXT:BEGIN-->…<!--SKILL_CONTEXT:END-->` 标记段，每技能一行
  `- \`{code}\` {名称}：{一句话描述}`（描述取库列截 ≤100 字符，经
  tool_service._filter_injection 同款清洗，规则 65，D10-21③）；落盘文件缺失/
  损坏的技能从清单剔除（WARN），全剔除 → segment=None（降级无技能回答不
  crash，A3②）；正文不再随段注入——模型按清单调 read_skill 工具拉取全文；
- SKILL.md 按需读取：load_skill_body 从 skills/{code}/SKILL.md 落盘读取 +
  进程内 LRU 缓存（键含 mtime+size，改文件即失效）；文件缺失/损坏 → None
  （read_skill 执行侧结构化回填，对话不中断）；路径白名单复核防越界；
- scripts 本期只登记不执行（N6）；SKILL.md 解析口径=T05 自研 frontmatter
  子集解析器（skill_package.parse_frontmatter_subset，零 PyYAML 零新依赖）。
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import List, Optional, Sequence, Set, Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.deps import CurrentUser
from app.core.errors import BizCode, BizError
from app.models.agent import Agent
from app.models.skill import AgentSkillBinding, Skill
from app.services import skill_package, tool_service

logger = logging.getLogger(__name__)

__all__ = [
    "SKILL_CONTEXT_BEGIN",
    "SKILL_CONTEXT_END",
    "ResolvedSkill",
    "parse_invoke_code",
    "resolve_skill_set",
    "build_skill_context",
    "load_skill_body",
]

# SKILL_CONTEXT 清单段标记与声明文案（D10-21③；#128 渐进披露：正文不随段注入，
# 模型按清单调 read_skill 工具拉取全文；与 DS_TOOLS/KB_CONTEXT 同为 HTML 注释隔离机制）
SKILL_CONTEXT_BEGIN = "<!--SKILL_CONTEXT:BEGIN-->"
SKILL_CONTEXT_END = "<!--SKILL_CONTEXT:END-->"
SKILL_CONTEXT_DECLARATION = (
    "以下为本轮激活的技能清单（code/名称/一句话描述）。技能完整指令未直接注入："
    "需要执行某技能的指令时，调用 read_skill 工具传入其 code 获取指令全文，"
    "再严格按指令执行；未获取指令前不得臆测技能行为。"
    "各技能指令相互独立，不得跨技能混用口径。"
)

# 清单行描述截断（一句话口径；超长截断防清单段膨胀）
_MANIFEST_DESC_MAX_CHARS = 100

# @code 唤起形态（D10-21② 词边界）：@ 前不得为词字符/另一 @（排除邮箱 user@host 形态），
# code 本体同 skill_package._CODE_PATTERN（小写字母/数字/中划线，≤50），
# 后随字符不得为 code 字符（防长 token 截前缀误命中）。
_INVOKE_RE = re.compile(r"(?<![\w@])@([a-z0-9][a-z0-9-]{0,49})(?![a-z0-9-])")


@dataclass
class ResolvedSkill:
    """本轮激活技能（已过存在/启用/审核/授权四道校验）。

    description 取库列（安装期自 frontmatter description 同步），供 #128
    渐进披露清单行「一句话描述」用。
    """

    code: str
    name: str
    description: str = ""


def parse_invoke_code(text: str) -> Optional[str]:
    """从用户消息文本解析 @唤起 code（首匹配 1 个，D10-21②）；无 → None。"""
    match = _INVOKE_RE.search(text or "")
    return match.group(1) if match else None


def _latest_usable(db: Session, code: str) -> Optional[Skill]:
    """同 code 最新一行 enabled+approved 技能（与 skill_service.list_candidates 同口径：
    id 倒序首行）；不存在/未启用/未审核通过 → None（调用方静默忽略）。"""
    return db.execute(
        select(Skill)
        .where(
            Skill.tenant_id == 1,
            Skill.code == code,
            Skill.status == "enabled",
            Skill.review_status == "approved",
        )
        .order_by(Skill.id.desc())
    ).scalars().first()


def resolve_skill_set(
    db: Session,
    agent: Agent,
    input_text: str,
    permissions: Set[str],
) -> List[ResolvedSkill]:
    """解析本轮技能集：@唤起（首匹配 1 个）+ agent_skill_binding 预绑定全量。

    按 code 去重升序（多技能段排序口径同源）。逐点校验（D10-21②）：
    不存在/未启用/未审核 → 静默忽略；可用但未持 skill:{code}:use → 40301
    （@唤起与预绑定同闸——装配闸不区分来源，规则 66「使用点即授权」）。
    """
    codes: Set[str] = set()
    invoked = parse_invoke_code(input_text)
    if invoked:
        codes.add(invoked)
    bound_ids = [
        row[0]
        for row in db.execute(
            select(AgentSkillBinding.skill_id).where(
                AgentSkillBinding.tenant_id == 1,
                AgentSkillBinding.agent_id == agent.id,
            )
        ).all()
    ]
    if bound_ids:
        codes.update(
            row[0]
            for row in db.execute(
                select(Skill.code).where(Skill.tenant_id == 1, Skill.id.in_(bound_ids))
            ).all()
        )

    resolved: List[ResolvedSkill] = []
    for code in sorted(codes):
        row = _latest_usable(db, code)
        if row is None:
            continue  # 静默忽略（视同未 @，不报错——防试探存在性）
        if f"skill:{row.code}:use" not in permissions:
            raise BizError(
                BizCode.PERMISSION_DENIED,
                f"当前账号未开通技能「{row.name}」，请联系管理员",
                403,
            )
        resolved.append(ResolvedSkill(
            code=row.code, name=row.name, description=(row.description or "").strip(),
        ))
    return resolved


# ---------------------------------------------------------------------------
# SKILL.md 落盘读取 + LRU 缓存（D10-21④）
# ---------------------------------------------------------------------------


def _skill_md_path(code: str) -> Optional[Path]:
    """skills/{code}/SKILL.md 安全解析（白名单复核；越界 → None 走降级不 raise）。"""
    root = skill_package.skills_root().resolve()
    path = (root / code / "SKILL.md").resolve()
    if root not in path.parents:
        logger.error("技能 code 解析路径越出 skills/ 白名单：%r", code)
        return None
    return path


@lru_cache(maxsize=64)
def _read_skill_body(path_str: str, mtime_ns: int, size: int) -> Optional[str]:
    """读 SKILL.md 并剥离 frontmatter 返回正文指令。

    LRU 键含 (路径, mtime_ns, size)——文件变更即新键自然失效，无需显式清缓存。
    frontmatter 形态校验走 T05 同款子集解析器（口径一致，零 PyYAML）；
    损坏（解析失败/正文为空）→ None（调用方降级跳过）。
    """
    try:
        text = Path(path_str).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    try:
        skill_package.parse_frontmatter_subset(text)
    except skill_package.FrontmatterError:
        return None
    lines = text.splitlines()
    end = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
    body = "\n".join(lines[end + 1 :]).strip()
    return body or None


def load_skill_body(code: str) -> Optional[str]:
    """按 code 读 skills/{code}/SKILL.md 正文；缺失/损坏/越界 → WARN + None（降级不 crash）。"""
    path = _skill_md_path(code)
    if path is None or not path.is_file():
        logger.warning("技能文件缺失，本轮降级跳过：code=%s", code)
        return None
    try:
        stat = path.stat()
    except OSError:
        logger.warning("技能文件 stat 失败，本轮降级跳过：code=%s", code, exc_info=True)
        return None
    body = _read_skill_body(str(path), stat.st_mtime_ns, stat.st_size)
    if body is None:
        logger.warning("技能文件损坏或正文为空，本轮降级跳过：code=%s", code)
    return body


# ---------------------------------------------------------------------------
# SKILL_CONTEXT 段装配（D10-21③⑤）
# ---------------------------------------------------------------------------


def build_skill_context(
    db: Session,
    user: CurrentUser,
    session_id: int,
    skills: Sequence[ResolvedSkill],
) -> Tuple[Optional[str], List[dict], List[dict]]:
    r"""装配 SKILL_CONTEXT 清单段（#128 渐进披露）+ skill_hits 留痕。

    - 每技能一行 `- \`{code}\` {name}：{描述}`（描述取库列截 ≤100 字符，经
      tool_service._filter_injection 同款清洗——规则 65；正文不再注入，模型
      按清单调 read_skill 工具拉取，段标记串扰防御随正文移出 system prompt）；
    - 清单总额预算（codex 对照 B-4）：entries 累计超 settings.skill_catalog_max_chars
      即截断，段尾附提示行（不撒谎——被截技能本轮真实不可用，M10 无检索机制）；
      readable 同步截断（chat_service 派生 skill_codes 零改动自动同源）；首条
      恒收录（预算再小清单也不得为空，空集语义留给「全部剔除」分支）；
    - 落盘文件缺失/损坏的技能从清单剔除（WARN，降级口径同 D10-21④——清单
      只列 read_skill 真正可取到全文的技能）；全部剔除 → segment=None
      （对话降级无技能回答不 crash，A3②）；
    - 返回 (segment, hits, readable)：hits=本轮已授权激活技能 [{code,name}]
      （含降级轮——「有 @或预绑定才落」观测口径，D10-21⑤；空技能集调用方不落）；
      readable=清单实际收录技能 [{code,name}]（chat_service 转 PreparedChat
      .skill_codes，read_skill 工具下发闸与执行闸同源单点）。
    """
    hits = [{"code": skill.code, "name": skill.name} for skill in skills]
    entries: List[str] = []
    readable: List[dict] = []
    budget = max(int(settings.skill_catalog_max_chars), 1)
    used = 0
    truncated = False
    for skill in skills:
        path = _skill_md_path(skill.code)
        if path is None or not path.is_file():
            logger.warning("技能文件缺失或路径越界，本轮清单剔除：code=%s", skill.code)
            continue
        description = (skill.description or "")[:_MANIFEST_DESC_MAX_CHARS]
        if description:
            cleaned = tool_service._filter_injection(
                db,
                user=user,
                session_id=session_id,
                tool=f"skill:{skill.code}",
                target=f"skill:{skill.code}",
                text=description,
            )
            line = f"- `{skill.code}` {skill.name}：{cleaned}"
        else:
            line = f"- `{skill.code}` {skill.name}"
        if entries and used + len(line) + 1 > budget:
            truncated = True
            break
        entries.append(line)
        readable.append({"code": skill.code, "name": skill.name})
        used += len(line) + 1
    if not entries:
        return None, hits, []
    tail = (
        f"\n（技能清单已达上限（{budget} 字符），仅列前 {len(readable)} 个技能，"
        "其余本轮不可用）" if truncated else ""
    )
    segment = (
        f"{SKILL_CONTEXT_BEGIN}\n{SKILL_CONTEXT_DECLARATION}\n"
        + "\n".join(entries)
        + tail
        + f"\n{SKILL_CONTEXT_END}"
    )
    return segment, hits, readable
