/**
 * 数据 API 接口封装（043，/data-apis 管理面 + /open/data 对外面；管理挂 dataapi:manage）。
 * 错误按 code 分支：40001 参数/未审核 / 40301 无权限或未授权 / 40901 code 冲突 / 40401 不存在。
 */
import { ApiError, apiRequest, devMockTransport, tokenStore } from './http'

export interface DataApiItem {
  id: number
  code: string
  name: string
  description: string | null
  source_type: 'view' | 'template'
  datasource_id: number
  datasource_name: string | null
  view_id: number | null
  view_name: string | null
  template_id: number | null
  template_code: string | null
  params: Array<{ name: string; type: string; required: boolean; desc?: string; from_column?: string }>
  method: string
  max_rows: number
  status: 'pending' | 'active' | 'disabled' | 'rejected'
  review_note: string | null
  created_source: string
  expire_at: string | null
  invoke_count: number
  last_invoked_at: string | null
  grant_count: number
  endpoint: string
  created_by: number | null
  updated_at: string | null
}

export interface DataApiDebugResult {
  api: { code: string; name: string; max_rows: number }
  columns: Array<{ name: string; data_type: string }>
  rows: unknown[][]
  row_count: number
  truncated: boolean
  scope_applied: boolean
  caller: string
}

export function listDataApis(): Promise<{ items: DataApiItem[] }> {
  return apiRequest('/data-apis')
}

export function createDataApi(payload: {
  name: string
  code: string
  description?: string | null
  source_type: 'view' | 'template'
  datasource_id: number
  view_id?: number | null
  template_code?: string | null
  params?: Array<{ name: string; type: string; required: boolean; desc?: string; from_column?: string }>
  method?: string
  max_rows?: number
}): Promise<DataApiItem> {
  return apiRequest('/data-apis', { method: 'POST', body: payload })
}

export function reviewDataApi(id: number, action: 'approve' | 'reject', note?: string): Promise<DataApiItem> {
  return apiRequest(`/data-apis/${id}/review`, { method: 'POST', body: { action, note: note ?? null } })
}

export function setDataApiEnabled(id: number, enabled: boolean): Promise<DataApiItem> {
  return apiRequest(`/data-apis/${id}/${enabled ? 'enable' : 'disable'}`, { method: 'POST' })
}

export function setDataApiGrants(id: number, userIds: number[]): Promise<{ granted: number }> {
  return apiRequest(`/data-apis/${id}/grants`, { method: 'PUT', body: { user_ids: userIds } })
}

export function listDataApiGrants(id: number): Promise<{ items: Array<{ id: number; user_id: number; username: string; name: string }> }> {
  return apiRequest(`/data-apis/${id}/grants`)
}

/** 就地调试：以当前登录用户身份真实调用（open 数据面同一核心） */
export async function debugDataApi(id: number, params: Record<string, unknown>): Promise<DataApiDebugResult> {
  const mocked = await devMockTransport(`/data-apis/${id}/debug`, { method: 'POST', body: { params }, accessToken: tokenStore.access })
  if (mocked !== null) {
    if (mocked.body.code !== 0) throw new ApiError(mocked.body.code, mocked.body.message, mocked.status, mocked.body.data)
    return mocked.body.data as DataApiDebugResult
  }
  return apiRequest(`/data-apis/${id}/debug`, { method: 'POST', body: { params } })
}
