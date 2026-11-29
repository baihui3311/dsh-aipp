/**
 * 对话记忆接口封装（2.1.47，/memory 登录态自助面，owner=self）。
 */
import { apiRequest } from './http'

export interface MemoryItem {
  id: number
  content: string
  content_tokens: number
  usage_count: number
  last_used_at: string | null
  created_at: string | null
}

export function listMemories(page = 1, size = 100, keyword = ''): Promise<{ total: number; page: number; size: number; items: MemoryItem[] }> {
  const qs = new URLSearchParams({ page: String(page), size: String(size) })
  if (keyword) qs.set('keyword', keyword)
  return apiRequest(`/memory?${qs.toString()}`)
}

export function deleteMemory(id: number): Promise<{ deleted: boolean }> {
  return apiRequest(`/memory/${id}`, { method: 'DELETE' })
}

export function clearMemories(): Promise<{ removed: number }> {
  return apiRequest('/memory/clear', { method: 'POST' })
}

export function consolidateMemories(): Promise<{ scheduled: boolean; active_count?: number; message?: string }> {
  return apiRequest('/memory/consolidate', { method: 'POST' })
}
