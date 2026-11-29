/**
 * MCP 连接接口封装（043，/mcp-connections 管理 + /me/mcp-connections 自助）。
 * 红线：明文 Key 仅签发/轮换响应 api_key_once 一次；config 片段零 Key。
 */
import { apiRequest } from './http'

export interface McpConnItem {
  id: number
  code: string
  name: string
  owner_user_id: number
  owner_name: string | null
  scope: { datasource_ids: number[]; view_ids: number[]; template_codes: string[]; allow_table_direct: boolean }
  effective_view_count: number
  effective_template_count?: number
  max_rows: number
  allow_table_direct: boolean
  status: 'active' | 'disabled' | 'expired'
  expire_at: string | null
  created_source: string
  call_count: number
  last_used_at: string | null
  note: string | null
  has_key: boolean
  endpoint: string
  updated_at: string | null
}

export interface McpConnCreated extends McpConnItem {
  api_key_once?: string
  removed_scope?: string[]
}

export function listMcpConns(): Promise<{ items: McpConnItem[] }> {
  return apiRequest('/mcp-connections')
}

export function createMcpConn(payload: {
  name: string
  code: string
  owner_user_id: number
  scope: { datasource_ids: number[]; view_ids: number[]; template_codes: string[]; allow_table_direct: boolean }
  max_rows?: number
  expire_days?: number | null
  note?: string | null
}): Promise<McpConnCreated> {
  return apiRequest('/mcp-connections', { method: 'POST', body: payload })
}

export function updateMcpConn(id: number, payload: {
  name?: string
  scope?: { datasource_ids: number[]; view_ids: number[]; template_codes: string[]; allow_table_direct: boolean }
  max_rows?: number
  expire_days?: number | null
  note?: string | null
}): Promise<McpConnItem> {
  return apiRequest(`/mcp-connections/${id}`, { method: 'PUT', body: payload })
}

export function setMcpConnEnabled(id: number, enabled: boolean): Promise<McpConnItem> {
  return apiRequest(`/mcp-connections/${id}/${enabled ? 'enable' : 'disable'}`, { method: 'POST' })
}

export function deleteMcpConn(id: number): Promise<{ deleted: boolean; code: string }> {
  return apiRequest(`/mcp-connections/${id}`, { method: 'DELETE' })
}

export function rotateMcpConnKey(id: number): Promise<{ id: number; code: string; api_key_once: string }> {
  return apiRequest(`/mcp-connections/${id}/rotate-key`, { method: 'POST' })
}

export function getMcpConnConfig(id: number, client: string): Promise<{ client: string; endpoint: string; config: Record<string, unknown> }> {
  return apiRequest(`/mcp-connections/${id}/config?client=${encodeURIComponent(client)}`)
}

// ---------------- 自助面（登录态；owner=self） ----------------

export function listMyMcpConns(): Promise<{ items: McpConnItem[] }> {
  return apiRequest('/me/mcp-connections')
}

export function createMyMcpConn(payload: { name?: string; expire_days?: number | null }): Promise<McpConnCreated> {
  return apiRequest('/me/mcp-connections', { method: 'POST', body: payload })
}

export function revokeMyMcpConn(id: number): Promise<McpConnItem> {
  return apiRequest(`/me/mcp-connections/${id}/revoke`, { method: 'POST' })
}
