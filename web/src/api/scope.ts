/**
 * 行级数据范围接口封装（迭代 10，契约 §7.3；挂 scope:manage，R10-22）。
 * T17 空壳 → T18 实装（UsersView「数据范围」Tab，PRD §7.1b）。
 * 覆盖式绑定（同 ds+type 唯一，UQ_user_scope）；空数组=解绑；解绑即恢复不过滤（D10-4）。
 * 注意：bind 空数组时服务端返回 {"deleted": true} 而非绑定行（T15 data_scope_service.bind_scope 口径）。
 */
import { apiRequest } from './http'
import type {
  DataScopeBindIn,
  DataScopeBinding,
  ScopeOptionsOut,
  ScopeType,
} from '../types'

/** GET /users/{id}/data-scopes：用户「数据范围」Tab 绑定列表 */
export function listUserDataScopes(userId: number): Promise<DataScopeBinding[]> {
  return apiRequest<DataScopeBinding[]>(`/users/${userId}/data-scopes`)
}

/**
 * PUT /users/{id}/data-scopes：覆盖式绑定（值集非法 40001；审计 scope.bind 新旧值集）。
 * 返回绑定行；scope_values 为空数组时等价解绑，服务端返回 {"deleted": true}（联合类型如实声明）。
 */
export function bindUserDataScope(
  userId: number,
  payload: DataScopeBindIn,
): Promise<DataScopeBinding | { deleted: boolean }> {
  return apiRequest<DataScopeBinding | { deleted: boolean }>(`/users/${userId}/data-scopes`, {
    method: 'PUT',
    body: payload,
  })
}

/** DELETE /users/{id}/data-scopes/{scope_id}：解绑（审计 scope.unbind） */
export function unbindUserDataScope(userId: number, scopeId: number): Promise<{ deleted: boolean }> {
  return apiRequest<{ deleted: boolean }>(`/users/${userId}/data-scopes/${scopeId}`, {
    method: 'DELETE',
  })
}

/** GET /datasources/{id}/scope-options?type=stock|dept：范围值候选（≤500 截断；dept=组织树） */
export function listScopeOptions(datasourceId: number, type: ScopeType): Promise<ScopeOptionsOut> {
  return apiRequest<ScopeOptionsOut>(`/datasources/${datasourceId}/scope-options?type=${type}`)
}
