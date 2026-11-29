"""智能体定义包（manifest v1）导出/导入服务——声明式装配落地（ADK 对照 #129）。

口径：
- manifest = {kind, manifest_version, exported_at?, agent{内容字段 + guardrails 对象 +
  skill_codes}}；skill_codes 按 code 引用（跨环境可移植句柄），导入时解析为 id，
  缺失 → 40001 fail-closed
- 通道绑定 / 网页小程序绑定不入包：环境本地配置（通道按环境建档、webapp 是 html
  快照本地产物，跨环境无语义）；导入不触碰既有 channel_code / webapp_ids
  （update 缺省=不调整语义顺延）
- 导入装配走 agent_service.create_agent / update_agent 原语义（code 锁定、标记段
  注入、内容变更升版本快照、绑定变更不升版本、零变更不产快照、审计
  agent.create/update）；另补 agent.import 审计留痕导入动作本身
- guardrails 导出为解析后对象（可读、可手改），导入 re-dump 紧凑序
  （separators=(",",":") + ensure_ascii=False，与 UI JSON.stringify 同约定）→
  导出→导入往返与库内存储串一致，零变更保存语义成立
- manifest schema extra="forbid"（ADK config_agent_utils blocked-keys 精神：未知
  字段一律拒绝 fail-closed；M10 定义包为纯数据无代码引用面，ADK 的反射加载与
  stdlib 黑名单在 M10 无对应物，取其「未知即拒」校验纪律）
"""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import utcnow
from app.core.errors import BizCode, BizError
from app.models.agent import Agent
from app.models.skill import Skill
from app.schemas.agent import (
    MANIFEST_KIND,
    MANIFEST_VERSION,
    AgentCreateIn,
    AgentManifestIn,
    AgentUpdateIn,
)
from app.services import agent_service
from app.services.audit_service import write_audit

# 导入侧变更备注（快照 change_note 与审计 change_note 同源）
_IMPORT_CHANGE_NOTE = "定义包导入"


def _dump_guardrails(guardrails: Optional[Dict[str, Any]]) -> Optional[str]:
    """guardrails 对象 → 库内存储串（紧凑序，UI JSON.stringify 同约定）。"""
    if guardrails is None:
        return None
    return json.dumps(guardrails, ensure_ascii=False, separators=(",", ":"))


def export_manifest(
    db: Session, agent_id: int, operator_id: int, ip: Optional[str]
) -> Tuple[Dict[str, Any], str]:
    """导出定义包（agent 内容字段 + skill codes）；落 agent.export 审计。

    返回 (manifest, filename)；agent 不存在 → 40401。
    """
    agent = agent_service._load_agent(db, agent_id)
    skill_refs = agent_service._agent_skills(db, agent.id)
    guardrails: Any = None
    if agent.guardrails_json is not None:
        try:
            guardrails = json.loads(agent.guardrails_json)
        except (json.JSONDecodeError, TypeError):
            guardrails = agent.guardrails_json
    manifest = {
        "kind": MANIFEST_KIND,
        "manifest_version": MANIFEST_VERSION,
        "exported_at": utcnow().isoformat(),
        "agent": {
            "code": agent.code,
            "name": agent.name,
            "category_code": agent.category_code,
            "model": agent.model,
            "system_prompt": agent.system_prompt,
            "welcome_prompt": agent.welcome_prompt,
            "guardrails": guardrails,
            "skill_codes": [ref["code"] for ref in skill_refs],
        },
    }
    write_audit(
        db,
        action="agent.export",
        user_id=operator_id,
        target=f"agent:{agent.id}",
        detail={"code": agent.code, "version": agent.version},
        ip=ip,
    )
    db.commit()
    return manifest, f"{agent.code}.agent.json"


def import_manifest(
    db: Session, payload: AgentManifestIn, operator_id: int, ip: Optional[str]
) -> Dict[str, Any]:
    """导入定义包：查 code → 新建走 create_agent（draft+v1 快照）/已存在走
    update_agent（全内容字段显式传=完整期望状态；零变更自然不升版本）。

    返回 {"mode": "create"|"update", "agent": AgentOut dict}。
    """
    m = payload.agent
    codes: List[str] = []
    for raw in m.skill_codes:
        code = raw.strip()
        if code and code not in codes:
            codes.append(code)
    skill_ids = _resolve_skill_codes(db, codes)

    existing = db.scalar(
        select(Agent).where(Agent.tenant_id == 1, Agent.code == m.code)
    )
    if existing is None:
        cin = AgentCreateIn(
            code=m.code,
            name=m.name,
            category_code=m.category_code,
            model=m.model,
            system_prompt=m.system_prompt,
            welcome_prompt=m.welcome_prompt,
            guardrails_json=_dump_guardrails(m.guardrails),
            skill_ids=skill_ids,
            change_note=_IMPORT_CHANGE_NOTE,
        )
        out = agent_service.create_agent(db, cin, operator_id, ip)
        mode = "create"
    else:
        uin = AgentUpdateIn(
            name=m.name,
            category_code=m.category_code,
            model=m.model,
            system_prompt=m.system_prompt,
            welcome_prompt=m.welcome_prompt,
            guardrails_json=_dump_guardrails(m.guardrails),
            skill_ids=skill_ids,
            change_note=_IMPORT_CHANGE_NOTE,
        )
        out = agent_service.update_agent(db, existing.id, uin, operator_id, ip)
        mode = "update"
    write_audit(
        db,
        action="agent.import",
        user_id=operator_id,
        target=f"agent:{out['id']}",
        detail={
            "mode": mode,
            "code": m.code,
            "manifest_version": payload.manifest_version,
            "skill_codes": codes,
        },
        ip=ip,
    )
    db.commit()
    return {"mode": mode, "agent": out}


def _resolve_skill_codes(db: Session, codes: List[str]) -> List[int]:
    """skill code → id（保序去重后存在性解析；缺失 → 40001 列出首个缺失 code）。"""
    if not codes:
        return []
    found = {
        code: sid
        for code, sid in db.execute(
            select(Skill.code, Skill.id).where(Skill.tenant_id == 1, Skill.code.in_(codes))
        ).all()
    }
    missing = [code for code in codes if code not in found]
    if missing:
        raise BizError(
            BizCode.PARAM_INVALID, f"定义包引用的技能不存在：{missing[0]}", 400
        )
    return [found[code] for code in codes]
