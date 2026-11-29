/**
 * 知识库接口封装（迭代 7，契约 §7.2~§7.5 逐字段对齐；全部挂 kb:manage，无点一律 40301）。
 * - 本期零新增 HTTP 错误码（§7.1）：40001 按场景文案分支（见 components/kb/texts.json errors）、
 *   40901 重名 / 40902 绑定中删库（含绑定数）/ 40903 重解析冲突，前端按 code 分支禁按 message
 * - 上传走 multipart FormData 不序列化（§7.3），真实模式单独 fetch 链路（同 exportAuditCsv 先例）；
 *   mock 模式经 http.devMockTransport 桥传可序列化文件摘要（file_name/file_size_bytes）
 * - 错误信封消费方：列表页首接口失败走 loadErrorCode 统一错误面板；操作类错误 toast 按 code 分支
 *
 * P1：mock 层已移出生产包——mock 分支经 http 层 dev 桥懒载（devMockTransport/devMockOrg），
 * 生产构建 DEV 静态替换后整棵 mock 依赖树摇树剔除，本文件生产路径纯走后端。
 */
import { ApiError, BIZ, apiRequest, devMockTransport, tokenStore } from './http'
import type {
  KbAccess,
  KbAgentBaseItem,
  KbAgentOption,
  KbBase,
  KbBaseCreateIn,
  KbBaseToggleIn,
  KbBaseUpdateIn,
  KbBindOut,
  KbBinding,
  KbChunk,
  KbDoc,
  KbDocUploadOut,
  KbSearchIn,
  KbSearchOut,
  Page,
} from '../types'

/** 单库文档数上限（§7.3 校验链；前端仅作提示文案展示，校验以服务端为准） */
export const KB_DOC_LIMIT = 200
/** 单文件大小上限 20MB（§7.3；前端预校验提示，服务端为准） */
export const KB_FILE_MAX_BYTES = 20 * 1024 * 1024
/** 扩展名白名单（§7.3） */
export const KB_FILE_EXTS = ['pdf', 'docx', 'xlsx', 'md'] as const

// ---------- 知识库管理（§7.2，5 接口） ----------

/** GET /kb/bases：列表（keyword 模糊；page/size 分页；deleted=1 回收站仅 kb:manage） */
export function listKbBases(
  keyword: string, page: number, size: number, deleted = false,
): Promise<Page<KbBase>> {
  const query = new URLSearchParams()
  if (keyword.trim() !== '') query.set('keyword', keyword.trim())
  if (deleted) query.set('deleted', '1')
  query.set('page', String(page))
  query.set('size', String(size))
  return apiRequest<Page<KbBase>>(`/kb/bases?${query.toString()}`)
}

/** POST /kb/bases/{id}/restore：恢复软删库（同名冲突 40901；审计落账） */
export function restoreKbBase(id: number): Promise<KbBase> {
  return apiRequest<KbBase>(`/kb/bases/${id}/restore`, { method: 'POST' })
}

/** POST /kb/bases/{id}/purge：物理清理（仅软删库；删行+授权+磁盘目录） */
export function purgeKbBase(id: number): Promise<{ purged: boolean }> {
  return apiRequest<{ purged: boolean }>(`/kb/bases/${id}/purge`, { method: 'POST' })
}

/** POST /kb/bases：新建（重名 40901；embedding_model 服务端固定 bge-m3 只读预留） */
export function createKbBase(payload: KbBaseCreateIn): Promise<KbBase> {
  return apiRequest<KbBase>('/kb/bases', { method: 'POST', body: payload })
}

/** PUT /kb/bases/{id}：编辑（全量替换；重名 40901；disabled 库可改基本信息） */
export function updateKbBase(id: number, payload: KbBaseUpdateIn): Promise<KbBase> {
  return apiRequest<KbBase>(`/kb/bases/${id}`, { method: 'PUT', body: payload })
}

/** POST /kb/bases/{id}/toggle：启停（disabled 后检索/注入跳过、绑定保留、文档操作 40001） */
export function toggleKbBase(id: number, payload: KbBaseToggleIn): Promise<KbBase> {
  return apiRequest<KbBase>(`/kb/bases/${id}/toggle`, { method: 'POST', body: payload })
}

/** DELETE /kb/bases/{id}：删除（有绑定 → 40902 detail 含绑定数 N；否则级联删 chunk/doc/磁盘目录） */
export function deleteKbBase(id: number): Promise<null> {
  return apiRequest<null>(`/kb/bases/${id}`, { method: 'DELETE' })
}

// ---------- 文档与分块（§7.3，5 接口） ----------

/** GET /kb/bases/{id}/docs：文档列表（page/size 分页） */
export function listKbDocs(baseId: number, page: number, size: number): Promise<Page<KbDoc>> {
  return apiRequest<Page<KbDoc>>(`/kb/bases/${baseId}/docs?page=${page}&size=${size}`)
}

/**
 * POST /kb/bases/{id}/docs：上传（multipart 单文件字段 file）。
 * 校验链（服务端）：库存在 40401 → 库 active 40001 → 扩展名白名单 40001 → ≤20MB 40001 → 库内 <200 40001。
 * 同名文件=替换（replaced:true）；接口即返回不等管道（parse_status='pending'）。
 * 真实模式：FormData 单独 fetch（http.realTransport 固定 JSON Content-Type 不适用）；
 * mock 模式：devMockTransport 桥传文件摘要（File 不可穿 mock 层；生产构建桥恒 null 不入包）。
 */
export async function uploadKbDoc(baseId: number, file: File): Promise<KbDocUploadOut> {
  const mocked = await devMockTransport(`/kb/bases/${baseId}/docs`, {
    method: 'POST',
    body: { file_name: file.name, file_size_bytes: file.size },
    accessToken: tokenStore.access,
  })
  if (mocked !== null) {
    if (mocked.body.code !== 0) {
      throw new ApiError(mocked.body.code, mocked.body.message, mocked.status, mocked.body.data)
    }
    return mocked.body.data as KbDocUploadOut
  }
  const form = new FormData()
  form.append('file', file)
  let res: Response
  try {
    res = await fetch(`/api/v1/kb/bases/${baseId}/docs`, {
      method: 'POST',
      headers: tokenStore.access ? { Authorization: `Bearer ${tokenStore.access}` } : {},
      body: form,
    })
  } catch {
    throw new ApiError(-1, '网络异常，请检查连接后重试', 0)
  }
  let body: { code?: number; message?: string; data?: unknown }
  try {
    body = (await res.json()) as { code?: number; message?: string; data?: unknown }
  } catch {
    const message = res.status >= 500 ? '服务暂不可用，请稍后重试' : '服务响应格式异常'
    throw new ApiError(BIZ.INTERNAL, message, res.status)
  }
  if (typeof body.code !== 'number') {
    throw new ApiError(BIZ.INTERNAL, '服务响应格式异常', res.status)
  }
  if (body.code !== 0) {
    throw new ApiError(body.code, body.message ?? '', res.status, body.data ?? null)
  }
  return body.data as KbDocUploadOut
}

/** DELETE /kb/docs/{docId}：删除文档（chunk 级联删 + 磁盘文件删） */
export function deleteKbDoc(docId: number): Promise<null> {
  return apiRequest<null>(`/kb/docs/${docId}`, { method: 'DELETE' })
}

/** POST /kb/docs/{docId}/reparse：重新解析（done/failed/blocked_model 可点；parsing 中 → 40903） */
export function reparseKbDoc(docId: number): Promise<KbDoc> {
  return apiRequest<KbDoc>(`/kb/docs/${docId}/reparse`, { method: 'POST' })
}

/** GET /kb/docs/{docId}/chunks：分块列表（按 seq 正序；page=1、size=50 ≤200） */
export function listKbChunks(docId: number, page: number, size: number): Promise<Page<KbChunk>> {
  return apiRequest<Page<KbChunk>>(`/kb/docs/${docId}/chunks?page=${page}&size=${size}`)
}

// ---------- 检索测试台（§7.4；查询类不落审计） ----------

/** POST /kb/search：混合检索（base_ids 非空且全 active 否则 40001；degraded=true 出降级提示条） */
export function searchKb(payload: KbSearchIn): Promise<KbSearchOut> {
  return apiRequest<KbSearchOut>('/kb/search', { method: 'POST', body: payload })
}

// ---------- 智能体绑定（§7.5，4 接口） ----------

/** GET /kb/bases/{id}/bindings：已绑定列表 */
export function listKbBindings(baseId: number): Promise<{ items: KbBinding[] }> {
  return apiRequest<{ items: KbBinding[] }>(`/kb/bases/${baseId}/bindings`)
}

/** POST /kb/bases/{id}/bindings：绑定（agent 不存在 40401 / offline 40001；重复绑定 200 幂等 bound:false） */
export function bindKbAgent(baseId: number, agentCode: string): Promise<KbBindOut> {
  return apiRequest<KbBindOut>(`/kb/bases/${baseId}/bindings`, {
    method: 'POST',
    body: { agent_code: agentCode },
  })
}

/** DELETE /kb/bases/{id}/bindings/{agentCode}：解绑（不存在按幂等成功；生效范围=新会话） */
export function unbindKbAgent(baseId: number, agentCode: string): Promise<null> {
  return apiRequest<null>(`/kb/bases/${baseId}/bindings/${encodeURIComponent(agentCode)}`, {
    method: 'DELETE',
  })
}

/** GET /kb/agent-options：绑定候选（status IN draft/published，含 general-agent，按 name 排序） */
export function listKbAgentOptions(): Promise<{ items: KbAgentOption[] }> {
  return apiRequest<{ items: KbAgentOption[] }>('/kb/agent-options')
}

/** GET /agents/{code}/knowledge-bases：智能体视角只读绑定库（挂 kb:manage 单接口独立挂点） */
export function listAgentKnowledgeBases(agentCode: string): Promise<{ items: KbAgentBaseItem[] }> {
  return apiRequest<{ items: KbAgentBaseItem[] }>(
    `/agents/${encodeURIComponent(agentCode)}/knowledge-bases`,
  )
}

// ---------- 权限配置（052：库级可见性 + 点状授权） ----------

/** GET /kb/bases/{id}/access：权限配置读面（visibility + 授权清单 + 拥有者） */
export function getKbAccess(baseId: number): Promise<KbAccess> {
  return apiRequest<KbAccess>(`/kb/bases/${baseId}/access`)
}

/** PUT /kb/bases/{id}/access：库级默认可见性全量替换（visibility=null 恢复全员） */
export function putKbAccess(
  baseId: number,
  payload: { visibility: { mode: 'all' | 'roles'; role_ids: number[] } | null },
): Promise<KbAccess> {
  return apiRequest<KbAccess>(`/kb/bases/${baseId}/access`, { method: 'PUT', body: payload })
}

/** POST /kb/grants：新增点状授权（UQ 幂等 added:false；主体合法性 40001） */
export function addKbGrant(payload: {
  base_id: number
  subject_type: 'user' | 'role'
  subject_id: number
  perm: 'read' | 'write' | 'manage'
  expire_at?: string | null
}): Promise<{ added: boolean; id: number }> {
  return apiRequest<{ added: boolean; id: number }>('/kb/grants', { method: 'POST', body: payload })
}

/** DELETE /kb/grants/{grantId}：撤销点状授权（幂等成功） */
export function deleteKbGrant(grantId: number): Promise<{ deleted: boolean }> {
  return apiRequest<{ deleted: boolean }>(`/kb/grants/${grantId}`, { method: 'DELETE' })
}

// ---------- 文档级权限（054） ----------

/** GET /kb/docs/{docId}/access：文档级权限配置（visibility + scope=doc 授权 + 拥有者） */
export function getKbDocAccess(docId: number): Promise<KbAccess> {
  return apiRequest<KbAccess>(`/kb/docs/${docId}/access`)
}

/** PUT /kb/docs/{docId}/access：文档级可见性（null=继承库级）+ 拥有者转移 */
export function putKbDocAccess(
  docId: number,
  payload: {
    visibility: { mode: 'all' | 'roles'; role_ids: number[] } | null
    owner_user_id?: number | null
  },
): Promise<KbAccess> {
  return apiRequest<KbAccess>(`/kb/docs/${docId}/access`, { method: 'PUT', body: payload })
}

/** POST /kb/grants（scope=doc）：文档级点状授权 */
export function addKbDocGrant(payload: {
  base_id: number
  doc_id: number
  subject_type: 'user' | 'role'
  subject_id: number
  perm: 'read' | 'write' | 'manage'
  expire_at?: string | null
}): Promise<{ added: boolean; id: number }> {
  return apiRequest<{ added: boolean; id: number }>('/kb/grants', { method: 'POST', body: payload })
}
