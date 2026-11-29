/**
 * DS 管理接口封装（任务分解-迭代3.md 契约 7.2/7.3；全部挂 datasource:manage，无点一律 40301）。
 * - 连接测试不走错误码：200 + {success, latency_ms, reason_code} 三分类（D3-4）
 * - preview 支持 AbortController（弹窗「取消」语义，PRD 5.3；abort 抛 AbortError 而非 ApiError）
 * - 视图注销为软删（D3-8），注销后预览/列接口 40401
 */
import { apiRequest } from './http'
import type {
  DatasourceCreateIn,
  DatasourceGrantItem,
  DatasourceItem,
  DatasourceListOut,
  DatasourceOptionsOut,
  DatasourceUpdateIn,
  DsPreviewOut,
  DsScanViewsOut,
  DsTableListOut,
  DsTablePreviewOut,
  DsTableRegItem,
  DsTestOut,
  DsViewColumnsOut,
  DsViewItem,
  DsViewListOut,
  DsViewRegisterIn,
  GrantUserItem,
  SqlTemplate,
  TemplateCreateIn,
  TemplateListOut,
  TemplateTestIn,
  TemplateTestOut,
  TemplateUpdateIn,
} from '../types'

// ---------- DS 组（7.2，6 接口） ----------

/** GET /datasources/options：数据源+active 视图候选（018 采集任务绑定面；挂 datasource:read） */
export function getDatasourceOptions(): Promise<DatasourceOptionsOut> {
  return apiRequest<DatasourceOptionsOut>('/datasources/options')
}

/** GET /datasources：列表（纯读懒心跳缓存列，不触发测试，D3-11） */
export function listDatasources(): Promise<DatasourceListOut> {
  return apiRequest<DatasourceListOut>('/datasources')
}

/** GET /datasources/{id}：详情（40401 不存在） */
export function getDatasource(id: number): Promise<DatasourceItem> {
  return apiRequest<DatasourceItem>(`/datasources/${id}`)
}

/** POST /datasources：新建（code 正则+唯一；type 仅 mssql；windows 认证拒选 40001） */
export function createDatasource(payload: DatasourceCreateIn): Promise<DatasourceItem> {
  return apiRequest<DatasourceItem>('/datasources', { method: 'POST', body: payload })
}

/** PUT /datasources/{id}：编辑（无 code；password 留空=保持不变，非空=整体重置；变更即复位 untested） */
export function updateDatasource(id: number, payload: DatasourceUpdateIn): Promise<DatasourceItem> {
  return apiRequest<DatasourceItem>(`/datasources/${id}`, { method: 'PUT', body: payload })
}

/** DELETE /datasources/{id}：删除（同事务级联删除其下视图注册行，D3-8） */
export function deleteDatasource(id: number): Promise<null> {
  return apiRequest<null>(`/datasources/${id}`, { method: 'DELETE' })
}

/** POST /datasources/{id}/test：连接测试（5s 三分类；成功/失败均回写懒心跳列；限流 10 次/分） */
export function testDatasource(id: number): Promise<DsTestOut> {
  return apiRequest<DsTestOut>(`/datasources/${id}/test`, { method: 'POST' })
}

// ---------- 视图组（7.3，6 接口） ----------

/** GET /datasources/{id}/views：已注册列表（默认仅 active；includeUnregistered=1 含历史，供审计对照） */
export function listViews(id: number, includeUnregistered = false): Promise<DsViewListOut> {
  const query = includeUnregistered ? '?include_unregistered=1' : ''
  return apiRequest<DsViewListOut>(`/datasources/${id}/views${query}`)
}

/** POST /datasources/{id}/views：注册（两段式正则 → 重名 → 库内 IsView 核验 → 列元数据快照） */
export function registerView(id: number, payload: DsViewRegisterIn): Promise<DsViewItem> {
  return apiRequest<DsViewItem>(`/datasources/${id}/views`, { method: 'POST', body: payload })
}

/** DELETE /datasources/{id}/views/{vid}：注销（软删 status=unregistered；此后预览/列接口 40401） */
export function unregisterView(id: number, vid: number): Promise<null> {
  return apiRequest<null>(`/datasources/${id}/views/${vid}`, { method: 'DELETE' })
}

/** GET /datasources/{id}/views/{vid}/columns：列元数据实时读（INFORMATION_SCHEMA 现查，不读快照） */
export function getViewColumns(id: number, vid: number): Promise<DsViewColumnsOut> {
  return apiRequest<DsViewColumnsOut>(`/datasources/${id}/views/${vid}/columns`)
}

/**
 * POST /datasources/{id}/views/{vid}/preview：数据预览（服务端强制 TOP min(limit,100)；
 * 15s 熔断 50401；限流/并发超限 42901；signal 承载「取消」语义）。
 */
export function previewView(
  id: number,
  vid: number,
  limit: number,
  signal?: AbortSignal,
): Promise<DsPreviewOut> {
  return apiRequest<DsPreviewOut>(`/datasources/${id}/views/${vid}/preview`, {
    method: 'POST',
    body: { limit },
    signal,
  })
}

/** GET /datasources/{id}/scan-views：从库扫描现有 VIEW 对象名（仅名字段不取数据；失败 scan_error=true） */
export function scanViews(id: number): Promise<DsScanViewsOut> {
  return apiRequest<DsScanViewsOut>(`/datasources/${id}/scan-views`)
}

// ---------- 表直查组（2026-09-10 免视图直读；挂 datasource:manage） ----------

/** GET /datasources/{id}/tables：表清单（sys.tables + 行数估计；实连目标库，42901/50402 可能） */
export function listTables(id: number): Promise<DsTableListOut> {
  return apiRequest<DsTableListOut>(`/datasources/${id}/tables`)
}

/** POST /datasources/{id}/tables/preview：表直查预览（OBJECT_ID 实名核验/TOP 强制/15s 熔断） */
export function previewTable(
  id: number,
  table: string,
  limit: number,
  signal?: AbortSignal,
): Promise<DsTablePreviewOut> {
  return apiRequest<DsTablePreviewOut>(`/datasources/${id}/tables/preview`, {
    method: 'POST',
    body: { table, limit },
    signal,
  })
}

/** GET /datasources/{id}/table-regs：数据表局部注册清单（数据表页签「局部」模式） */
export function listTableRegs(id: number): Promise<DsTableRegItem[]> {
  return apiRequest<DsTableRegItem[]>(`/datasources/${id}/table-regs`)
}

/** PUT /datasources/{id}/table-regs：保存局部注册（PUT 全量替换；表名白名单校验 40001） */
export function saveTableRegs(id: number, tableNames: string[]): Promise<DsTableRegItem[]> {
  return apiRequest<DsTableRegItem[]>(`/datasources/${id}/table-regs`, {
    method: 'PUT',
    body: { table_names: tableNames },
  })
}

// ---------- SQL 模板组（迭代 4 契约 7.5，5 接口；挂 datasource:manage 与视图管理同权限） ----------

/** GET /datasources/{id}/templates：模板列表（含全状态，启停管理需要见 disabled 行） */
export function listTemplates(id: number): Promise<TemplateListOut> {
  return apiRequest<TemplateListOut>(`/datasources/${id}/templates`)
}

/** POST /datasources/{id}/templates：注册（code 正则+唯一 → 注册五道关；各关失败 40001 内联明细） */
export function createTemplate(id: number, payload: TemplateCreateIn): Promise<SqlTemplate> {
  return apiRequest<SqlTemplate>(`/datasources/${id}/templates`, { method: 'POST', body: payload })
}

/** PUT /datasources/{id}/templates/{tid}：编辑/启停（无 code 字段；sql_text/params 变更重跑五道关） */
export function updateTemplate(id: number, tid: number, payload: TemplateUpdateIn): Promise<SqlTemplate> {
  return apiRequest<SqlTemplate>(`/datasources/${id}/templates/${tid}`, {
    method: 'PUT',
    body: payload,
  })
}

/** DELETE /datasources/{id}/templates/{tid}：物理删除（D4-15；此后 run_template 持旧 code 得「模板不存在」） */
export function deleteTemplate(id: number, tid: number): Promise<null> {
  return apiRequest<null>(`/datasources/${id}/templates/${tid}`, { method: 'DELETE' })
}

/** POST /datasources/{id}/templates/{tid}/test：测试执行（同一管线全量护栏；入 rl:ds 桶，42901） */
export function testTemplate(id: number, tid: number, params: TemplateTestIn['params']): Promise<TemplateTestOut> {
  return apiRequest<TemplateTestOut>(`/datasources/${id}/templates/${tid}/test`, {
    method: 'POST',
    body: { params } satisfies TemplateTestIn,
  })
}

// ---------- 用户-数据源授权组（迭代 13；挂 datasource:manage） ----------

/** GET /datasources/grant-users：授权候选用户清单（启用状态） */
export function listGrantUsers(): Promise<GrantUserItem[]> {
  return apiRequest<GrantUserItem[]>('/datasources/grant-users')
}

/** GET /datasources/{id}/grants：数据源授权清单（用户维度） */
export function listGrants(id: number): Promise<DatasourceGrantItem[]> {
  return apiRequest<DatasourceGrantItem[]>(`/datasources/${id}/grants`)
}

/** POST /datasources/{id}/grants：授权用户使用数据源（重复绑定 40901） */
export function bindGrant(id: number, userId: number): Promise<DatasourceGrantItem> {
  return apiRequest<DatasourceGrantItem>(`/datasources/${id}/grants`, {
    method: 'POST',
    body: { user_id: userId },
  })
}

/** DELETE /datasources/{id}/grants/{grantId}：解除授权 */
export function unbindGrant(id: number, grantId: number): Promise<null> {
  return apiRequest<null>(`/datasources/${id}/grants/${grantId}`, { method: 'DELETE' })
}
