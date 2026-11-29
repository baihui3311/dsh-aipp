"""数据源组 + 视图组端点（迭代 3 / 契约 §7.2/§7.3）。

全部挂 require_perm("datasource:manage")（无点 → 40301）。
红线：任何响应永不输出 password / conn_json_encrypted（服务层序列化白名单保证）；
预览接口在 T03 接入（preview_executor + 全局并发护栏）。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, get_db, require_perm
from app.schemas.common import ok
from app.schemas.datasource import (
    DatasourceIn,
    DatasourceUpdateIn,
    GrantBindIn,
    PreviewIn,
    TablePreviewIn,
    TableRegSaveIn,
    ViewIn,
)
from app.schemas.template import TemplateIn, TemplateTestIn, TemplateUpdateIn
from app.services import (
    data_scope_service,
    datasource_service,
    preview_executor,
    template_service,
    view_service,
)

router = APIRouter(prefix="/datasources", tags=["datasources"])

_DsPerm = require_perm("datasource:manage")
# 采集任务绑定面（018，迭代 12）：datasource:read 即可读候选清单（非管理闸）
_DsReadPerm = require_perm("datasource:read")


def _ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


# ---------------------------------------------------------------------------
# 数据源组（6 接口 + options）
# ---------------------------------------------------------------------------


@router.get("/options", summary="数据源+视图候选（采集任务绑定面；挂 datasource:read，非管理闸）")
def datasource_options(
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_DsReadPerm),
) -> dict:
    return ok(datasource_service.datasource_options(db))


@router.get("/grant-users", summary="授权候选用户清单（启用状态；迭代 13 数据源用户授权）")
def list_grant_users(
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_DsPerm),
) -> dict:
    return ok(datasource_service.list_grant_users(db))


@router.get("", summary="数据源列表（纯读缓存列，不触发测试，D3-11）")
def list_datasources(
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_DsPerm),
) -> dict:
    return ok(datasource_service.list_datasources(db))


@router.post("", summary="新建数据源（凭据 DPAPI 加密入库；code 冲突 40001）")
def create_datasource(
    payload: DatasourceIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_DsPerm),
) -> dict:
    return ok(datasource_service.create_datasource(db, payload, user.id, user.username, _ip(request)))


@router.get("/{ds_id}", summary="数据源详情（40401）")
def get_datasource(
    ds_id: int,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_DsPerm),
) -> dict:
    return ok(datasource_service.get_datasource(db, ds_id))


@router.put("/{ds_id}", summary="编辑数据源（password 留空保持/非空重置；配置变更复位 untested）")
def update_datasource(
    ds_id: int,
    payload: DatasourceUpdateIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_DsPerm),
) -> dict:
    return ok(datasource_service.update_datasource(db, ds_id, payload, user.id, user.username, _ip(request)))


@router.delete("/{ds_id}", summary="删除数据源（同事务物理删除其下视图行，D3-8）")
def delete_datasource(
    ds_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_DsPerm),
) -> dict:
    datasource_service.delete_datasource(db, ds_id, user.id, user.username, _ip(request))
    return ok(None)


@router.post("/{ds_id}/test", summary="连接测试（5s 三分类 reason_code + 懒心跳回写，D3-4）")
def test_datasource(
    ds_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_DsPerm),
) -> dict:
    return ok(datasource_service.test_connection(db, ds_id, user.id, user.username, _ip(request)))


# ---------------------------------------------------------------------------
# 用户-数据源授权组（迭代 13 / 021 DDL；同挂 datasource:manage）
# ---------------------------------------------------------------------------


@router.get("/{ds_id}/grants", summary="数据源授权清单（用户维度）")
def list_grants(
    ds_id: int,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_DsPerm),
) -> dict:
    return ok(datasource_service.list_grants(db, ds_id))


@router.post("/{ds_id}/grants", summary="授权用户使用数据源（重复绑定 40901）")
def bind_grant(
    ds_id: int,
    payload: GrantBindIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_DsPerm),
) -> dict:
    return ok(datasource_service.bind_grant(db, ds_id, payload.user_id, user.id, user.username, _ip(request)))


@router.delete("/{ds_id}/grants/{grant_id}", summary="解除用户-数据源授权")
def unbind_grant(
    ds_id: int,
    grant_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_DsPerm),
) -> dict:
    datasource_service.unbind_grant(db, ds_id, grant_id, user.id, user.username, _ip(request))
    return ok(None)


# ---------------------------------------------------------------------------
# 视图组（5 接口；preview 第 6 接口 T03 接入）
# ---------------------------------------------------------------------------


@router.get("/{ds_id}/views", summary="已注册视图列表（?include_unregistered=1 含历史）")
def list_views(
    ds_id: int,
    include_unregistered: int = 0,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_DsPerm),
) -> dict:
    return ok(view_service.list_views(db, ds_id, include_unregistered == 1))


@router.post("/{ds_id}/views", summary="注册视图（两段式正则 → 重名 → IsView 核验 → 列快照）")
def register_view(
    ds_id: int,
    payload: ViewIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_DsPerm),
) -> dict:
    return ok(view_service.register_view(db, ds_id, payload, user.id, user.username, _ip(request)))


@router.delete("/{ds_id}/views/{vid}", summary="注销视图（软删可重注册，D3-8）")
def unregister_view(
    ds_id: int,
    vid: int,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_DsPerm),
) -> dict:
    view_service.unregister_view(db, ds_id, vid, user.id, user.username, _ip(request))
    return ok(None)


@router.get("/{ds_id}/views/{vid}/columns", summary="列元数据实时读（R3-06；库中已删 40401）")
def get_view_columns(
    ds_id: int,
    vid: int,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_DsPerm),
) -> dict:
    return ok(view_service.get_columns(db, ds_id, vid))


@router.post(
    "/{ds_id}/views/{vid}/preview",
    summary="数据预览（四道防线：白名单/IsView/TOP 100/15s 熔断；并发 3 + 限流 10/分）",
)
async def preview_view(
    ds_id: int,
    vid: int,
    payload: PreviewIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_DsPerm),
) -> dict:
    return ok(
        await preview_executor.preview(
            db, ds_id, vid, payload.limit, user.id, user.username, _ip(request)
        )
    )


@router.get("/{ds_id}/scan-views", summary="从库扫描视图名（失败 200 + scan_error，R3-15）")
def scan_views(
    ds_id: int,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_DsPerm),
) -> dict:
    return ok(view_service.scan_views(db, ds_id))


# ---------------------------------------------------------------------------
# 表直查组（2026-09-10 免视图直读：不用注册视图直接读表数据）
# ---------------------------------------------------------------------------


@router.get("/{ds_id}/tables", summary="表清单（sys.tables + 行数估计；免视图直读）")
async def list_tables(
    ds_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_DsPerm),
) -> dict:
    return ok(await preview_executor.list_tables(db, ds_id, user.id, user.username, _ip(request)))


@router.post(
    "/{ds_id}/tables/preview",
    summary="表直查预览（标识符白名单/OBJECT_ID 实名核验/TOP 强制/15s 熔断）",
)
async def preview_table(
    ds_id: int,
    payload: TablePreviewIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_DsPerm),
) -> dict:
    return ok(
        await preview_executor.preview_table(
            db, ds_id, payload.table, payload.limit, user.id, user.username, _ip(request)
        )
    )


@router.get("/{ds_id}/table-regs", summary="数据表局部注册清单（数据表页签「局部」模式）")
def list_table_regs(
    ds_id: int,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_DsPerm),
) -> dict:
    return ok(datasource_service.list_table_regs(db, ds_id))


@router.put("/{ds_id}/table-regs", summary="保存数据表局部注册（PUT 全量替换；表名白名单校验）")
def save_table_regs(
    ds_id: int,
    payload: TableRegSaveIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_DsPerm),
) -> dict:
    return ok(
        datasource_service.save_table_regs(
            db, ds_id, payload.table_names, user.id, user.username, _ip(request)
        )
    )


@router.get(
    "/{ds_id}/scope-options",
    summary="范围候选值（迭代 10 / R10-22：stock=已登记视图范围列 DISTINCT 值；dept=组织树）",
)
def scope_options(
    ds_id: int,
    type: str,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(require_perm("scope:manage")),
) -> dict:
    """契约 §7.3：用户编辑页「数据范围」Tab 绑定下拉素材（挂 scope:manage）。"""
    return ok(data_scope_service.scope_options(db, ds_id, type))


# ---------------------------------------------------------------------------
# SQL 模板组（5 接口，迭代 4 / T03，契约 §7.5；同挂 datasource:manage）
# ---------------------------------------------------------------------------


@router.get("/{ds_id}/templates", summary="SQL 模板列表（全状态，启停管理需要见 disabled 行）")
def list_templates(
    ds_id: int,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_DsPerm),
) -> dict:
    return ok(template_service.list_templates(db, ds_id))


@router.post("/{ds_id}/templates", summary="注册 SQL 模板（注册五道关 D4-9；code 冲突 40001）")
def create_template(
    ds_id: int,
    payload: TemplateIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_DsPerm),
) -> dict:
    """注册：code 同库唯一 → 五道关 → 落库 active；审计 template.create（不含 sql_text 全文）。"""
    return ok(template_service.create_template(db, ds_id, payload, user.id, user.username, _ip(request)))


@router.put("/{ds_id}/templates/{tid}", summary="编辑/启停模板（code 不可改；SQL/参数变更重跑五道关）")
def update_template(
    ds_id: int,
    tid: int,
    payload: TemplateUpdateIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_DsPerm),
) -> dict:
    """编辑/启停；审计 template.update（变更字段名清单；仅状态变更 detail={"status":..}）。"""
    return ok(template_service.update_template(db, ds_id, tid, payload, user.id, user.username, _ip(request)))


@router.delete("/{ds_id}/templates/{tid}", summary="删除模板（物理删除，D4-15）")
def delete_template(
    ds_id: int,
    tid: int,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_DsPerm),
) -> dict:
    """物理删除；审计 template.delete；此后 run_template 持旧 code → 结构化错误「模板不存在」。"""
    template_service.delete_template(db, ds_id, tid, user.id, user.username, _ip(request))
    return ok(None)


@router.post(
    "/{ds_id}/templates/{tid}/test",
    summary="测试执行模板（D4-10 管线全量：绑定/fetchmany 101/15s 熔断；入 rl:ds 桶）",
)
async def test_template(
    ds_id: int,
    tid: int,
    payload: TemplateTestIn,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(_DsPerm),
) -> dict:
    """测试执行：响应口径同 preview；参数校验失败 40001 内联；审计 template.test 七要素。"""
    return ok(
        await template_service.test_template(
            db, ds_id, tid, payload.params, user.id, user.username, _ip(request)
        )
    )
