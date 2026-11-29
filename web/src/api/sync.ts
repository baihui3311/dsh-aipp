/**
 * 同步接口封装（迭代 15 / 029+030 改版；全挂 sync:manage）。
 * 方案制：GET/POST/PUT/DELETE /sync/schemes（列表/新建/编辑/删除）；
 * 两步流：GET /sync/schemes/{id}/preview（第一步取数标注 exists/skip）→
 *         POST /sync/schemes/{id}/sync（第二步仅同步勾选账号）；
 * 名单：GET /sync/schemes/{id}/users（source=方案编码）。
 * 029 兼容端点保留：POST/GET /sync/k3/users（内置方案全量口径）。
 */
import type {
  DataPermGenerateOut,
  DataPermOut,
  DataPermSchemeCreateIn,
  DataPermSchemeItem,
  DataPermSchemeListOut,
  DataPermPreviewOut,
  SyncK3RunOut,
  SyncK3UserListOut,
  SyncSchemeCreateIn,
  SyncSchemeListOut,
  SyncSchemePreviewOut,
  SyncSchemeUpdateIn,
} from '../types'
import { apiRequest } from './http'

/** GET /sync/schemes：同步方案列表（含各方案已同步人数） */
export function listSyncSchemes(): Promise<SyncSchemeListOut> {
  return apiRequest<SyncSchemeListOut>('/sync/schemes')
}

/** POST /sync/schemes：新建同步方案（k3cloud 内置或数据源方案；编码唯一） */
export function createSyncScheme(payload: SyncSchemeCreateIn): Promise<SyncSchemeListOut['items'][number]> {
  return apiRequest('/sync/schemes', { method: 'POST', body: payload })
}

/** PUT /sync/schemes/{id}：编辑同步方案（编码不可改；内置方案不可删） */
export function updateSyncScheme(id: number, payload: SyncSchemeUpdateIn) {
  return apiRequest(`/sync/schemes/${id}`, { method: 'PUT', body: payload })
}

/** DELETE /sync/schemes/{id}：删除同步方案（内置方案 40001 拒绝） */
export function deleteSyncScheme(id: number): Promise<{ deleted: number }> {
  return apiRequest(`/sync/schemes/${id}`, { method: 'DELETE' })
}

/** GET /sync/schemes/{id}/preview：第一步按方案拉源用户（标注 exists/skip） */
export function previewSyncScheme(id: number): Promise<SyncSchemePreviewOut> {
  return apiRequest<SyncSchemePreviewOut>(`/sync/schemes/${id}/preview`)
}

/** POST /sync/schemes/{id}/sync：第二步同步所选账号（source=方案编码） */
export function runSyncScheme(id: number, usernames: string[]): Promise<SyncK3RunOut> {
  return apiRequest<SyncK3RunOut>(`/sync/schemes/${id}/sync`, { method: 'POST', body: { usernames } })
}

/** GET /sync/schemes/{id}/users：方案已同步名单（source=方案编码） */
export function listSyncSchemeUsers(id: number): Promise<SyncK3UserListOut> {
  return apiRequest<SyncK3UserListOut>(`/sync/schemes/${id}/users`)
}

/** GET /sync/dataperm：数据权限同步主数据（星空同步用户 × 授权派生；032 前兼容端点） */
export function listDataPerm(): Promise<DataPermOut> {
  return apiRequest<DataPermOut>('/sync/dataperm')
}

/** POST /sync/dataperm/{username}/generate：生成用户数据源（code=k3perm-<星空内码>；032 前兼容端点） */
export function generateDataPerm(username: string): Promise<DataPermGenerateOut> {
  return apiRequest<DataPermGenerateOut>(`/sync/dataperm/${encodeURIComponent(username)}/generate`, {
    method: 'POST',
    body: {},
  })
}

/* ==================== 数据权限同步方案（032 方案制） ==================== */

/** GET /sync/dataperm/schemes：数据权限同步方案列表（含用户数/已生成数据源数） */
export function listDataPermSchemes(): Promise<DataPermSchemeListOut> {
  return apiRequest<DataPermSchemeListOut>('/sync/dataperm/schemes')
}

/** POST /sync/dataperm/schemes：新建数据权限同步方案（datasource 型须先有同编码用户同步方案） */
export function createDataPermScheme(
  payload: DataPermSchemeCreateIn,
): Promise<DataPermSchemeItem> {
  return apiRequest('/sync/dataperm/schemes', { method: 'POST', body: payload })
}

/** PUT /sync/dataperm/schemes/{id}：编辑数据权限同步方案（编码不可改；内置方案不可删） */
export function updateDataPermScheme(
  id: number,
  payload: Partial<Pick<DataPermSchemeCreateIn, 'name' | 'description' | 'datasource_id' | 'enabled'>>,
): Promise<DataPermSchemeItem> {
  return apiRequest(`/sync/dataperm/schemes/${id}`, { method: 'PUT', body: payload })
}

/** DELETE /sync/dataperm/schemes/{id}：删除数据权限同步方案（内置方案 40001 拒绝） */
export function deleteDataPermScheme(id: number): Promise<{ deleted: number }> {
  return apiRequest(`/sync/dataperm/schemes/${id}`, { method: 'DELETE' })
}

/** GET /sync/dataperm/schemes/{id}/preview：按方案派生授权明细（缺安全表=尚未分析接入） */
export function previewDataPermScheme(id: number): Promise<DataPermPreviewOut> {
  return apiRequest<DataPermPreviewOut>(`/sync/dataperm/schemes/${id}/preview`)
}

/** POST /sync/dataperm/schemes/{id}/generate/{username}：按方案生成用户数据源 */
export function generateDataPermForScheme(id: number, username: string): Promise<DataPermGenerateOut> {
  return apiRequest(
    `/sync/dataperm/schemes/${id}/generate/${encodeURIComponent(username)}`,
    { method: 'POST', body: {} },
  )
}
