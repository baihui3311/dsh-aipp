/**
 * 工作项与准入接口（2.1.74，dsh 对照 P1；挂 task:manage 权限点）。
 * - 工单：一事件一单（kind+source_ref 唯一），状态 open→in_progress→ended；
 * - 准入规则：observe=影子决策只记不执行，auto=接单（PUT mode 显式开闸）；
 * - 判定留痕：影子决策「本来会接」的观测面。
 */
import { apiRequest } from './http'

export interface WorkItemOut {
  id: number
  kind: string
  source_ref: number
  title: string
  status: 'open' | 'in_progress' | 'ended'
  outcome: 'completed' | 'closed' | 'dropped' | 'failed' | null
  agent_code: string | null
  owner_user_id: number | null
  session_id: number | null
  summary: string | null
  created_at: string | null
  ended_at: string | null
}

export interface AdmissionRuleOut {
  id: number
  kind: string
  name: string
  match_json: string | null
  mode: 'observe' | 'auto' | 'off'
  priority: number
  enabled: boolean
}

export interface AdmissionLogOut {
  id: number
  kind: string
  source_ref: number
  decision: 'accept' | 'ignore'
  would_accept: boolean
  rule_id: number | null
  reason: string | null
  created_at: string | null
}

/** GET /work-items：工单清单（kind/status 过滤，id 倒序 ≤200） */
export function listWorkItems(params?: { kind?: string; status?: string; limit?: number }): Promise<WorkItemOut[]> {
  const q = new URLSearchParams()
  if (params?.kind) q.set('kind', params.kind)
  if (params?.status) q.set('status', params.status)
  if (params?.limit) q.set('limit', String(params.limit))
  const qs = q.toString()
  return apiRequest<WorkItemOut[]>(`/work-items${qs ? `?${qs}` : ''}`)
}

/** GET /work-items/{id}：工单详情 */
export function getWorkItem(id: number): Promise<WorkItemOut> {
  return apiRequest<WorkItemOut>(`/work-items/${id}`)
}

/** GET /admission/rules：准入规则清单 */
export function listAdmissionRules(kind?: string): Promise<AdmissionRuleOut[]> {
  return apiRequest<AdmissionRuleOut[]>(`/admission/rules${kind ? `?kind=${encodeURIComponent(kind)}` : ''}`)
}

/** PUT /admission/rules/{id}/mode：切换规则模式（observe→auto=显式开闸，落审计） */
export function setRuleMode(id: number, mode: 'observe' | 'auto' | 'off'): Promise<{ id: number; mode: string }> {
  return apiRequest<{ id: number; mode: string }>(`/admission/rules/${id}/mode`, { method: 'PUT', body: { mode } })
}

/** GET /admission/log：准入判定留痕（影子决策观测面） */
export function listAdmissionLog(params?: { kind?: string; limit?: number }): Promise<AdmissionLogOut[]> {
  const q = new URLSearchParams()
  if (params?.kind) q.set('kind', params.kind)
  if (params?.limit) q.set('limit', String(params.limit))
  const qs = q.toString()
  return apiRequest<AdmissionLogOut[]>(`/admission/log${qs ? `?${qs}` : ''}`)
}
