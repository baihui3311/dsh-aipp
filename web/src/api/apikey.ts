/**
 * API 密钥接口封装（迭代 10，契约 §7.8；全挂 apikey:manage，R10-14 P1）。
 * T17 空壳先行（D10-25⑧）：函数签名+类型一次落盘，实现归 T22（ApiKeyManageView）。
 * 明文仅签发响应唯一一次返回（列表/详情零回显）；吊销即失效（调用方 40102）。
 */
import { apiRequest } from './http'
import type { ApiKeyCreateIn, ApiKeyCreatedOut, ApiKeyItem } from '../types'

/** GET /api-keys：列表（哈希/明文零回显） */
export function listApiKeys(): Promise<ApiKeyItem[]> {
  return apiRequest<ApiKeyItem[]>('/api-keys')
}

/** POST /api-keys：签发（scope 元素⊆创建人实时权限且须为存在权限点，越权 40001；审计 apikey.create） */
export function createApiKey(payload: ApiKeyCreateIn): Promise<ApiKeyCreatedOut> {
  return apiRequest<ApiKeyCreatedOut>('/api-keys', { method: 'POST', body: payload })
}

/** POST /api-keys/{id}/revoke：吊销（审计 apikey.revoke） */
export function revokeApiKey(id: number): Promise<ApiKeyItem> {
  return apiRequest<ApiKeyItem>(`/api-keys/${id}/revoke`, { method: 'POST' })
}
