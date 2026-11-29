/**
 * 智能体管理 + 应用发布接口（任务分解-迭代6.md 契约 §7.2/§7.3，挂 agent:manage 权限点）。
 * - 智能体：CRUD（禁 DELETE，仅下线）+ publish/offline + 版本快照列表；
 *   编辑表单全量内容取自最新版本 definition_json（契约未提供 GET /agents/{id} 详情）。
 * - 应用：CRUD + publish/offline；可见性 role_ids 由服务端翻译为 role_codes（D6-13）。
 * - publish/offline 返回体契约未约定，统一按 null 处理并由调用方刷新列表（T05 联调零依赖返回体）。
 */
import { apiRequest, ApiError, BIZ, tokenStore } from './http'
import type {
  AgentCreateIn,
  AgentDefinition,
  AgentItem,
  AgentOption,
  AgentUpdateIn,
  AgentVersionItem,
  AppCategoryOption,
  AppItem,
  AppUpsertIn,
  Page,
} from '../types'

/** GET /agents 查询参数（keyword 名称/code 模糊；status=draft/published/offline） */
export interface AgentListParams {
  keyword?: string
  status?: string
  page?: number
  size?: number
}

function agentQuery(params: AgentListParams): string {
  const q = new URLSearchParams()
  if (params.keyword) q.set('keyword', params.keyword)
  if (params.status) q.set('status', params.status)
  q.set('page', String(params.page ?? 1))
  q.set('size', String(params.size ?? 20))
  return q.toString()
}

/** GET /agents：智能体分页列表（无 agent:manage → 40301 统一错误面板） */
export function listAgents(params: AgentListParams = {}): Promise<Page<AgentItem>> {
  return apiRequest<Page<AgentItem>>(`/agents?${agentQuery(params)}`)
}

/** GET /agents/options：对话智能体选择器（仅 published；闸 agent:chat 非管理点） */
export function listAgentOptions(): Promise<AgentOption[]> {
  return apiRequest<AgentOption[]>('/agents/options')
}

/** POST /agents：新建（status=draft，version=1，标记段服务端自动注入；code 重复 40901） */
export function createAgent(payload: AgentCreateIn): Promise<AgentItem> {
  return apiRequest<AgentItem>('/agents', { method: 'POST', body: payload })
}

/** PUT /agents/{id}：内容编辑（保存即 version+1 写快照；code 传异值 40001） */
export function updateAgent(id: number, payload: AgentUpdateIn): Promise<AgentItem> {
  return apiRequest<AgentItem>(`/agents/${id}`, { method: 'PUT', body: payload })
}

/** POST /agents/{id}/publish：发布（幂等） */
export function publishAgent(id: number): Promise<null> {
  return apiRequest<null>(`/agents/${id}/publish`, { method: 'POST' })
}

/** POST /agents/{id}/offline：下线（general-agent 内置保护 40303） */
export function offlineAgent(id: number): Promise<null> {
  return apiRequest<null>(`/agents/${id}/offline`, { method: 'POST' })
}

// ---------- 智能体定义包（manifest v1，ADK 对照 #129：声明式装配） ----------

export interface AgentImportResult {
  mode: 'create' | 'update'
  agent: AgentItem
}

/** 触发浏览器下载（同 chat.ts downloadFile 口径，JSON 附件） */
function downloadFile(buf: BlobPart, contentType: string, filename: string): void {
  const blob = new Blob([buf], { type: contentType })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  document.body.appendChild(a)
  a.click()
  document.body.removeChild(a)
  URL.revokeObjectURL(url)
}

/**
 * GET /agents/{id}/export：定义包导出下载（附件 JSON；仅 real 模式，裸 fetch 不经 mock 桥）。
 * 成功与错误响应同为 application/json，分支依据 res.ok 而非 Content-Type；
 * 文件名优先 RFC 5987 filename*=UTF-8''（code 为 ASCII，filename 兜底 .agent.json）。
 */
export async function exportAgentManifest(id: number): Promise<void> {
  let res: Response
  try {
    res = await fetch(`/api/v1/agents/${id}/export`, {
      headers: tokenStore.access ? { Authorization: `Bearer ${tokenStore.access}` } : {},
    })
  } catch {
    throw new ApiError(-1, '网络异常，请检查连接后重试', 0)
  }
  if (res.ok) {
    const buf = await res.arrayBuffer()
    const disposition = res.headers.get('Content-Disposition') ?? ''
    const star = /filename\*=UTF-8''([^;]+)/i.exec(disposition)
    const plain = /filename="?([^";]+)"?/i.exec(disposition)
    const filename = star ? decodeURIComponent(star[1]) : (plain?.[1] ?? 'agent.json')
    downloadFile(buf, res.headers.get('Content-Type') ?? 'application/json', filename)
    return
  }
  let code: number = BIZ.INTERNAL
  let message = '导出失败，请稍后重试'
  try {
    const body = (await res.json()) as { code?: number; message?: string }
    if (typeof body.code === 'number') {
      code = body.code
      message = typeof body.message === 'string' ? body.message : message
    }
  } catch {
    // 非 JSON 错误页：按通用内部错误处理
  }
  throw new ApiError(code, message, res.status)
}

/** POST /agents/import：定义包导入（走 create/update 原语义装配；mode 告知新建或更新） */
export function importAgentManifest(manifest: unknown): Promise<AgentImportResult> {
  return apiRequest<AgentImportResult>('/agents/import', { method: 'POST', body: manifest })
}

/** 后端 definition_json 列为 JSON 文本（schema str），统一还原为对象供表单/历史直接消费 */
function normalizeDefinition(raw: unknown): AgentDefinition {
  if (typeof raw === 'string') {
    try {
      return JSON.parse(raw) as AgentDefinition
    } catch {
      return { code: '', name: '', category_code: null, model: null, system_prompt: '', welcome_prompt: null, guardrails_json: null }
    }
  }
  return (raw ?? {}) as AgentDefinition
}

/** GET /agents/{id}/versions：版本快照列表（倒序；编辑预取最新 definition_json 同接口） */
export function getAgentVersions(id: number): Promise<{ items: AgentVersionItem[] }> {
  return apiRequest<{ items: AgentVersionItem[] }>(`/agents/${id}/versions`).then((data) => ({
    items: data.items.map((it) => ({ ...it, definition_json: normalizeDefinition(it.definition_json) })),
  }))
}

/** GET /apps 查询参数 */
export interface AppListParams {
  agent_code?: string
  publish_status?: string
  page?: number
  size?: number
}

/** GET /apps：应用条目分页列表（发布向导「已发布条目」管理数据来源） */
export function listApps(params: AppListParams = {}): Promise<Page<AppItem>> {
  const q = new URLSearchParams()
  if (params.agent_code) q.set('agent_code', params.agent_code)
  if (params.publish_status) q.set('publish_status', params.publish_status)
  q.set('page', String(params.page ?? 1))
  q.set('size', String(params.size ?? 50))
  return apiRequest<Page<AppItem>>(`/apps?${q.toString()}`)
}

/** POST /apps：创建应用条目（即 draft；preset ≤4 条每条 ≤50 字、非法 role_id → 40001） */
export function createApp(payload: AppUpsertIn): Promise<AppItem> {
  return apiRequest<AppItem>('/apps', { method: 'POST', body: payload })
}

/** PUT /apps/{id}：全量替换（draft/published 均可编辑，状态不变） */
export function updateApp(id: number, payload: AppUpsertIn): Promise<AppItem> {
  return apiRequest<AppItem>(`/apps/${id}`, { method: 'PUT', body: payload })
}

/** POST /apps/{id}/publish：上架（前置 agent 已发布，否则 40001） */
export function publishApp(id: number): Promise<null> {
  return apiRequest<null>(`/apps/${id}/publish`, { method: 'POST' })
}

/** POST /apps/{id}/offline：下线（目录卡片即时消失，新会话 40304 口径顺延） */
export function offlineApp(id: number): Promise<null> {
  return apiRequest<null>(`/apps/${id}/offline`, { method: 'POST' })
}

/** GET /apps/categories：上架分类下拉（7 类；发布向导分类选项） */
export function listAppCategories(): Promise<{ items: AppCategoryOption[] }> {
  return apiRequest<{ items: AppCategoryOption[] }>('/apps/categories')
}
