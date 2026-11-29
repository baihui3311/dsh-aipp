"""专家中心服务（迭代 10 / T16，契约 §7.10，R10-16 管理半）。

口径要点：
- code 创建后锁定（PUT 传异值 → 40001；重复 → 40901）；规则由 schema 层保证
- persona=SOUL 卡三段（role/tone/boundary），schema 层必填校验，落库 persona_json
  （ISJSON 约束，应用层序列化保证）
- skill_ids 存在性校验：元素必须存在于 skill 表且 review_status='approved'
  （enabled 非前置——审核通过即可预绑定，D10-21 装配轮再判启用态）；不满足 40001
- kb_base_id 存在性校验：必须存在于 kb_base 表，否则 40001
- expert_skill 先清后绑（PUT 整体替换）；DELETE 物理删除（expert_skill 先删，
  FK 全 NO ACTION 无级联）；chat_session.expert_id 无 FK 引用不回溯（会话留痕口径）
- 写操作全部落审计 expert.create/expert.update/expert.delete（共享约定 3）；
  expert.bind 属对话半（T11 串行链），本服务不涉及
"""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.database import utcnow
from app.core.errors import BizCode, BizError
from app.models.expert import Expert, ExpertSkill
from app.models.kb import KbBase
from app.models.skill import Skill
from app.schemas.common import iso_z
from app.schemas.expert import ExpertCreateIn, ExpertUpdateIn
from app.services.audit_service import write_audit

__all__ = [
    "list_experts",
    "create_expert",
    "update_expert",
    "delete_expert",
    "list_options",
]


# ---------------------------------------------------------------------------
# 校验与装载
# ---------------------------------------------------------------------------

def _validate_skill_ids(db: Session, skill_ids: List[int]) -> List[int]:
    """skill_ids 存在性校验（去重保序；不存在或非 approved → 40001）。"""
    deduped = list(dict.fromkeys(skill_ids))
    if not deduped:
        return []
    rows = db.scalars(
        select(Skill).where(Skill.tenant_id == 1, Skill.id.in_(deduped))
    ).all()
    found = {int(row.id): row for row in rows}
    for skill_id in deduped:
        row = found.get(skill_id)
        if row is None:
            raise BizError(
                BizCode.PARAM_INVALID, f"技能不存在：skill_id={skill_id}", 400
            )
        if row.review_status != "approved":
            raise BizError(
                BizCode.PARAM_INVALID,
                f"技能未审核通过，不可绑定：{row.code}",
                400,
            )
    return deduped


def _validate_kb_base_id(db: Session, kb_base_id: Optional[int]) -> None:
    """kb_base_id 存在性校验（None 放行=不绑库；不存在 → 40001）。"""
    if kb_base_id is None:
        return
    base = db.get(KbBase, kb_base_id)
    if base is None or base.tenant_id != 1:
        raise BizError(BizCode.PARAM_INVALID, "知识库不存在，请重新选择", 400)


def _load_expert(db: Session, expert_id: int) -> Expert:
    """按 id 加载（tenant 恒 1）；不存在 → 40401（不暴露存在性细节）。"""
    expert = db.get(Expert, expert_id)
    if expert is None or expert.tenant_id != 1:
        raise BizError(BizCode.NOT_FOUND, "资源不存在或已被删除", 404)
    return expert


def _bind_skills(db: Session, expert_id: int, skill_ids: List[int]) -> None:
    """expert_skill 整体替换（先清后绑；入参须已过 _validate_skill_ids）。"""
    db.query(ExpertSkill).filter(ExpertSkill.expert_id == expert_id).delete()
    for skill_id in skill_ids:
        db.add(ExpertSkill(expert_id=expert_id, skill_id=skill_id))


def _skills_of(db: Session, expert_ids: List[int]) -> Dict[int, List[Dict[str, Any]]]:
    """批量取绑定技能（expert_id → [{id,code,name}]，按 skill.id 升序）。"""
    if not expert_ids:
        return {}
    stmt = (
        select(ExpertSkill.expert_id, Skill.id, Skill.code, Skill.name)
        .join(Skill, Skill.id == ExpertSkill.skill_id)
        .where(ExpertSkill.expert_id.in_(expert_ids))
        .order_by(ExpertSkill.expert_id, Skill.id)
    )
    result: Dict[int, List[Dict[str, Any]]] = {}
    for expert_id, skill_id, code, name in db.execute(stmt).all():
        result.setdefault(int(expert_id), []).append(
            {"id": int(skill_id), "code": code, "name": name}
        )
    return result


def _expert_out(expert: Expert, skills: List[Dict[str, Any]]) -> Dict[str, Any]:
    """专家列表元素（契约 §7.10 items 结构）。"""
    return {
        "id": int(expert.id),
        "code": expert.code,
        "name": expert.name,
        "status": expert.status,
        "skills": skills,
        "kb_base_id": expert.kb_base_id,
        "model_name": expert.model_name,
    }


def _expert_detail_out(expert: Expert, skills: List[Dict[str, Any]]) -> Dict[str, Any]:
    """专家行出参（POST/PUT 返回；persona/model_params 回显解析后 JSON 对象）。"""
    out = _expert_out(expert, skills)
    out["persona"] = json.loads(expert.persona_json)
    out["system_prompt"] = expert.system_prompt
    out["model_params"] = (
        json.loads(expert.model_params_json) if expert.model_params_json else None
    )
    out["created_by"] = expert.created_by
    out["created_at"] = iso_z(expert.created_at)
    out["updated_at"] = iso_z(expert.updated_at)
    return out


# ---------------------------------------------------------------------------
# 查询
# ---------------------------------------------------------------------------

def list_experts(db: Session, keyword: Optional[str]) -> List[Dict[str, Any]]:
    """列表查询（keyword 命中 code/name 模糊；契约 §7.10 无分页，全量返回）。"""
    stmt = select(Expert).where(Expert.tenant_id == 1)
    if keyword:
        like = f"%{keyword}%"
        stmt = stmt.where(or_(Expert.code.like(like), Expert.name.like(like)))
    rows = db.scalars(stmt.order_by(Expert.updated_at.desc(), Expert.id)).all()
    skills_map = _skills_of(db, [int(row.id) for row in rows])
    # 列表即出全量字段（persona/system_prompt/model_params/时间戳）：契约 §7.10 本就不分页，
    # 2026-10-16 能力目录改版要卡片描述槽与只读详情能直接读到人设，不再需要前端自造缓存
    return [_expert_detail_out(row, skills_map.get(int(row.id), [])) for row in rows]


def list_options(db: Session) -> List[Dict[str, Any]]:
    """对话专家选择器（仅 active；契约 §7.10 options：[{id,code,name}]）。"""
    rows = db.scalars(
        select(Expert)
        .where(Expert.tenant_id == 1, Expert.status == "active")
        .order_by(Expert.id)
    ).all()
    return [{"id": int(row.id), "code": row.code, "name": row.name} for row in rows]


# ---------------------------------------------------------------------------
# 写操作（同事务：业务行 + expert_skill + 审计一并 commit）
# ---------------------------------------------------------------------------

def create_expert(db: Session, payload: ExpertCreateIn, operator_id: int, ip: str) -> Dict[str, Any]:
    """新建专家：code 唯一（40901）→ skill/kb 存在性校验（40001）→ 绑定落库。"""
    exists = db.scalar(
        select(Expert).where(Expert.tenant_id == 1, Expert.code == payload.code)
    )
    if exists is not None:
        raise BizError(BizCode.UNIQUE_CONFLICT, "该标识已被占用，请更换", 409)
    skill_ids = _validate_skill_ids(db, payload.skill_ids)
    _validate_kb_base_id(db, payload.kb_base_id)

    expert = Expert(
        code=payload.code,
        name=payload.name,
        persona_json=json.dumps(payload.persona.model_dump(), ensure_ascii=False),
        system_prompt=payload.system_prompt,
        model_name=payload.model_name,
        model_params_json=(
            json.dumps(payload.model_params, ensure_ascii=False)
            if payload.model_params is not None
            else None
        ),
        kb_base_id=payload.kb_base_id,
        status="active",
        created_by=operator_id,
    )
    db.add(expert)
    db.flush()  # 取 expert.id 供 expert_skill 外键（同事务）
    _bind_skills(db, int(expert.id), skill_ids)
    write_audit(
        db,
        action="expert.create",
        user_id=operator_id,
        target=f"expert:{expert.id}",
        detail={"code": expert.code, "name": expert.name, "skill_ids": skill_ids},
        ip=ip,
    )
    db.commit()
    db.refresh(expert)
    return _expert_detail_out(expert, _skills_of(db, [int(expert.id)]).get(int(expert.id), []))


def update_expert(
    db: Session, expert_id: int, payload: ExpertUpdateIn, operator_id: int, ip: str
) -> Dict[str, Any]:
    """修改专家：code 传异值 → 40001；persona/skill_ids 传入即整体替换；审计记变更集。"""
    expert = _load_expert(db, expert_id)
    if payload.code is not None and payload.code != expert.code:
        raise BizError(BizCode.PARAM_INVALID, "code 创建后不可修改", 400)

    provided = payload.model_dump(exclude_unset=True)
    changes: Dict[str, Dict[str, Any]] = {}

    if "name" in provided and provided["name"] != expert.name:
        changes["name"] = {"before": expert.name, "after": provided["name"]}
        expert.name = provided["name"]
    if "persona" in provided and provided["persona"] is not None:
        new_persona_json = json.dumps(provided["persona"], ensure_ascii=False)
        if new_persona_json != expert.persona_json:
            changes["persona"] = {
                "before": json.loads(expert.persona_json),
                "after": provided["persona"],
            }
            expert.persona_json = new_persona_json
    if "system_prompt" in provided and provided["system_prompt"] != expert.system_prompt:
        changes["system_prompt"] = {"before": "<略>", "after": "<略>"}
        expert.system_prompt = provided["system_prompt"]
    if "model_name" in provided and provided["model_name"] != expert.model_name:
        changes["model_name"] = {"before": expert.model_name, "after": provided["model_name"]}
        expert.model_name = provided["model_name"]
    if "model_params" in provided:
        new_params_json = (
            json.dumps(provided["model_params"], ensure_ascii=False)
            if provided["model_params"] is not None
            else None
        )
        if new_params_json != expert.model_params_json:
            changes["model_params"] = {"before": expert.model_params_json, "after": new_params_json}
            expert.model_params_json = new_params_json
    if "kb_base_id" in provided and provided["kb_base_id"] != expert.kb_base_id:
        _validate_kb_base_id(db, provided["kb_base_id"])
        changes["kb_base_id"] = {"before": expert.kb_base_id, "after": provided["kb_base_id"]}
        expert.kb_base_id = provided["kb_base_id"]
    if "status" in provided and provided["status"] is not None and provided["status"] != expert.status:
        changes["status"] = {"before": expert.status, "after": provided["status"]}
        expert.status = provided["status"]

    if "skill_ids" in provided and provided["skill_ids"] is not None:
        skill_ids = _validate_skill_ids(db, provided["skill_ids"])
        current = sorted(
            row.skill_id
            for row in db.query(ExpertSkill).filter(ExpertSkill.expert_id == expert.id).all()
        )
        if sorted(skill_ids) != current:
            changes["skill_ids"] = {"before": current, "after": sorted(skill_ids)}
            _bind_skills(db, int(expert.id), skill_ids)

    if changes:
        expert.updated_at = utcnow()
    write_audit(
        db,
        action="expert.update",
        user_id=operator_id,
        target=f"expert:{expert.id}",
        detail={"changes": changes},
        ip=ip,
    )
    db.commit()
    db.refresh(expert)
    return _expert_detail_out(expert, _skills_of(db, [int(expert.id)]).get(int(expert.id), []))


def delete_expert(db: Session, expert_id: int, operator_id: int, ip: str) -> Dict[str, Any]:
    """删除专家：物理删除（expert_skill 先删，FK NO ACTION）；审计 expert.delete。"""
    expert = _load_expert(db, expert_id)
    detail = {"code": expert.code, "name": expert.name}
    db.query(ExpertSkill).filter(ExpertSkill.expert_id == expert.id).delete()
    db.delete(expert)
    write_audit(
        db,
        action="expert.delete",
        user_id=operator_id,
        target=f"expert:{expert_id}",
        detail=detail,
        ip=ip,
    )
    db.commit()
    return {"deleted": True}
