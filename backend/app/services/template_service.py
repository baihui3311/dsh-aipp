"""SQL 模板管理服务（迭代 4 / T03，契约 §7.5，D4-9/D4-15）。

口径：
- code ^[a-z0-9-]{2,64}$ 且同数据源内唯一（冲突 40001「编码已存在」），保存后不可改
- 注册/变更 sql_text 或 params → 重跑注册五道关（template_executor.validate_template_sql）
- 删除=物理删除（D4-15）；此后 run_template 持旧 code → 结构化错误「模板不存在」
- 审计红线（共享约定 26）：template.create/update 审计 detail 不含 sql_text 全文
  （create 记 code/name/参数个数；update 记变更字段名清单，仅状态变更 detail={"status":..}）；
  template.test 审计七要素同 preview 口径（不含行内容不含参数值进 SQL 文本）
- 测试执行走 D4-10 执行管线全量（参数强校验 → 绑定 → fetchmany(101) → 15s 熔断），
  响应口径同迭代 3 preview
"""
from __future__ import annotations

import json
import logging
import time
from typing import Any, Dict, List

from sqlalchemy.orm import Session

from app.core.database import utcnow
from app.core.errors import BizCode, BizError
from app.models.datasource import Datasource
from app.models.template import SqlTemplate
from app.schemas.common import iso_z
from app.schemas.template import TemplateIn, TemplateUpdateIn
from app.services import data_scope_service, template_executor
from app.services.audit_service import write_audit

logger = logging.getLogger(__name__)

__all__ = [
    "create_template",
    "delete_template",
    "list_templates",
    "template_out",
    "test_template",
    "update_template",
]


def template_out(template: SqlTemplate) -> Dict[str, Any]:
    """模板序列化（params_json 解析失败按空数组兜底，防御）。"""
    try:
        params = json.loads(template.params_json)
        if not isinstance(params, list):
            params = []
    except (json.JSONDecodeError, TypeError):
        logger.warning("模板 params_json 解析失败，按空数组输出：id=%s", template.id)
        params = []
    return {
        "id": int(template.id),
        "code": template.code,
        "name": template.name,
        "description": template.description,
        "sql_text": template.sql_text,
        "params": params,
        "status": template.status,
        "created_at": iso_z(template.created_at),
        "updated_at": iso_z(template.updated_at),
    }


def _get_ds_or_404(db: Session, ds_id: int) -> Datasource:
    ds = db.get(Datasource, ds_id)
    if ds is None or ds.tenant_id != 1:
        raise BizError(BizCode.NOT_FOUND, "数据源不存在", 404)
    return ds


def _get_template_or_404(db: Session, ds_id: int, tid: int) -> SqlTemplate:
    template = db.get(SqlTemplate, tid)
    if template is None or template.datasource_id != ds_id:
        raise BizError(BizCode.NOT_FOUND, "模板不存在", 404)
    return template


def list_templates(db: Session, ds_id: int) -> Dict[str, Any]:
    """模板列表（全状态，启停管理需要见 disabled 行，契约 §7.5）。"""
    _get_ds_or_404(db, ds_id)
    templates = (
        db.query(SqlTemplate)
        .filter(SqlTemplate.datasource_id == ds_id)
        .order_by(SqlTemplate.id.asc())
        .all()
    )
    return {"items": [template_out(t) for t in templates]}


def create_template(
    db: Session, ds_id: int, payload: TemplateIn, user_id: int, operator: str, ip: str
) -> Dict[str, Any]:
    """注册模板：code 同库唯一 → 注册五道关 → 落库 active → 审计 template.create。"""
    _get_ds_or_404(db, ds_id)
    exists = (
        db.query(SqlTemplate)
        .filter(SqlTemplate.datasource_id == ds_id, SqlTemplate.code == payload.code)
        .first()
    )
    if exists is not None:
        raise BizError(BizCode.PARAM_INVALID, f"编码已存在：{payload.code}", 400)
    # 注册五道关（D4-9；任何拒绝发生在执行之前，SET PARSEONLY 零执行痕迹）
    normalized_sql = template_executor.validate_template_sql(
        db, ds_id, payload.sql_text, payload.params
    )
    template = SqlTemplate(
        datasource_id=ds_id,
        code=payload.code,
        name=payload.name,
        description=payload.description,
        sql_text=normalized_sql,
        params_json=json.dumps(
            [decl.model_dump() for decl in payload.params], ensure_ascii=False
        ),
        status="active",
        created_by=user_id,
    )
    db.add(template)
    # 审计红线：detail 不含 sql_text 全文（不复制 SQL 资产，共享约定 26）
    write_audit(
        db,
        action="template.create",
        user_id=user_id,
        target=f"template:{payload.code}",
        detail={"code": payload.code, "name": payload.name,
                "param_count": len(payload.params), "operator": operator},
        ip=ip,
    )
    db.commit()
    return template_out(template)


def update_template(
    db: Session, ds_id: int, tid: int, payload: TemplateUpdateIn,
    user_id: int, operator: str, ip: str,
) -> Dict[str, Any]:
    """编辑/启停：sql_text/params 变更重跑五道关；审计 template.update（变更字段名清单）。"""
    template = _get_template_or_404(db, ds_id, tid)
    changed: List[str] = []

    if payload.name is not None and payload.name != template.name:
        template.name = payload.name
        changed.append("name")
    if payload.description is not None and payload.description != template.description:
        template.description = payload.description
        changed.append("description")

    new_sql = payload.sql_text if payload.sql_text is not None else template.sql_text
    new_params = (
        payload.params
        if payload.params is not None
        else template_executor._parse_params_decl(template.params_json)
    )
    if payload.sql_text is not None or payload.params is not None:
        # sql_text/params 任一变更 → 以合并后口径重跑注册五道关
        normalized_sql = template_executor.validate_template_sql(db, ds_id, new_sql, new_params)
        if payload.sql_text is not None:
            template.sql_text = normalized_sql
            changed.append("sql_text")
        if payload.params is not None:
            template.params_json = json.dumps(
                [decl.model_dump() for decl in payload.params], ensure_ascii=False
            )
            changed.append("params")

    if payload.status is not None and payload.status != template.status:
        template.status = payload.status
        changed.append("status")

    if changed:
        template.updated_at = utcnow()
        detail: Dict[str, Any]
        if changed == ["status"]:
            detail = {"status": payload.status, "operator": operator}
        else:
            detail = {"changed": changed, "operator": operator}
        write_audit(
            db,
            action="template.update",
            user_id=user_id,
            target=f"template:{template.code}",
            detail=detail,
            ip=ip,
        )
        db.commit()
    return template_out(template)


def delete_template(
    db: Session, ds_id: int, tid: int, user_id: int, operator: str, ip: str
) -> None:
    """物理删除（D4-15）；审计 template.delete（detail={code,name}）。"""
    template = _get_template_or_404(db, ds_id, tid)
    code, name = template.code, template.name
    db.delete(template)
    write_audit(
        db,
        action="template.delete",
        user_id=user_id,
        target=f"template:{code}",
        detail={"code": code, "name": name, "operator": operator},
        ip=ip,
    )
    db.commit()


async def test_template(
    db: Session, ds_id: int, tid: int, params: Dict[str, Any],
    user_id: int, operator: str, ip: str,
) -> Dict[str, Any]:
    """测试执行（PRD 5.3 测试按钮）：D4-10 管线全量，响应口径同 preview；
    审计 template.test 七要素（不含行内容；参数只记键名不记值，共享约定 24 顺延）。

    迭代 10（D10-11，§8.2）：admin 不豁免——管理面测试同样携带操作者本人的
    数据范围（所见=数据面真实过滤结果，防「admin 看不见却以为看得见」认知偏差）；
    操作者无绑定 → scope_ctx=None（零改写零开销）。
    """
    template = _get_template_or_404(db, ds_id, tid)
    started = time.monotonic()
    try:
        scope_ctx = data_scope_service.resolve_scope(db, user_id, ds_id)
        data = await template_executor.execute_template(
            db, ds_id, tid, params, scope_ctx=scope_ctx
        )
    except BizError as exc:
        latency_ms = int((time.monotonic() - started) * 1000)
        write_audit(
            db,
            action="template.test",
            user_id=user_id,
            target=f"template:{template.code}",
            detail={"ds_id": ds_id, "template_code": template.code,
                    "param_keys": sorted(params.keys()), "row_count": 0,
                    "truncated": False, "latency_ms": latency_ms,
                    "result": exc.code, "operator": operator},
            ip=ip,
        )
        db.commit()
        raise
    write_audit(
        db,
        action="template.test",
        user_id=user_id,
        target=f"template:{template.code}",
        detail={"ds_id": ds_id, "template_code": template.code,
                "param_keys": sorted(params.keys()), "row_count": int(data["row_count"]),
                "truncated": bool(data["truncated"]), "latency_ms": int(data["latency_ms"]),
                "result": "ok", "operator": operator},
        ip=ip,
    )
    db.commit()
    return data
