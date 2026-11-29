/**
 * 技能接口封装（迭代 10，契约 §7.4；管理挂 skill:manage，candidates 闸=agent:chat，R10-03~06/R10-18）。
 * T17 空壳先行（D10-25⑧）：函数签名+类型一次落盘，实现归 T19（SkillManageView + @唤起 + 保存为技能）。
 * 上传走 multipart FormData（真实模式单独 fetch 链路，同 uploadKbDoc 先例；mock 模式传文件摘要）。
 * 错误码：40001 frontmatter 缺项/zip 超限/路径穿越/enable 前置违反、40902 删除有绑定、40901 code 冲突。
 */
import { ApiError, BIZ, apiRequest, devMockTransport, tokenStore } from './http'
import type {
  Page,
  SkillCandidate,
  SkillDetail,
  SkillDraftIn,
  SkillDraftOut,
  SkillItem,
  SkillListQuery,
  SkillReviewIn,
  SkillUploadOut,
} from '../types'

/** GET /skills：分页列表（?status=&source=&keyword=） */
export function listSkills(query: SkillListQuery): Promise<Page<SkillItem>> {
  const params = new URLSearchParams()
  if (query.status) params.set('status', query.status)
  if (query.source) params.set('source', query.source)
  if (query.keyword && query.keyword.trim() !== '') params.set('keyword', query.keyword.trim())
  params.set('page', String(query.page ?? 1))
  params.set('size', String(query.size ?? 20))
  return apiRequest<Page<SkillItem>>(`/skills?${params.toString()}`)
}

/**
 * POST /skills/upload：multipart zip（解析→扫描→落库一步完成；status=disabled/review_status=pending）。
 * 真实模式：FormData 单独 fetch（http.realTransport 固定 JSON Content-Type 不适用）；
 * mock 模式：devMockTransport 桥传文件摘要（File 不可穿 mock 层；生产构建桥恒 null 不入包）。
 */
export async function uploadSkill(file: File): Promise<SkillUploadOut> {
  const mocked = await devMockTransport('/skills/upload', {
    method: 'POST',
    body: { file_name: file.name, file_size_bytes: file.size },
    accessToken: tokenStore.access,
  })
  if (mocked !== null) {
    if (mocked.body.code !== 0) {
      throw new ApiError(mocked.body.code, mocked.body.message, mocked.status, mocked.body.data)
    }
    return mocked.body.data as SkillUploadOut
  }
  const form = new FormData()
  form.append('file', file)
  let res: Response
  try {
    res = await fetch(`/api/v1/skills/upload`, {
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
  return body.data as SkillUploadOut
}

/** GET /skills/{id}：详情（SKILL.md 渲染素材+扫描报告+绑定/授权清单） */
export function getSkillDetail(id: number): Promise<SkillDetail> {
  return apiRequest<SkillDetail>(`/skills/${id}`)
}

/** POST /skills/{id}/review：审核（含 scripts 包强制人工确认，拍板⑧；审计 skill.review） */
export function reviewSkill(id: number, payload: SkillReviewIn): Promise<SkillItem> {
  return apiRequest<SkillItem>(`/skills/${id}/review`, { method: 'POST', body: payload })
}

/** POST /skills/{id}/enable：启用（前置 review_status='approved'，违反 40001；审计 skill.enable） */
export function enableSkill(id: number): Promise<SkillItem> {
  return apiRequest<SkillItem>(`/skills/${id}/enable`, { method: 'POST' })
}

/** POST /skills/{id}/disable：停用（停用即 @候选不可见；审计 skill.disable） */
export function disableSkill(id: number): Promise<SkillItem> {
  return apiRequest<SkillItem>(`/skills/${id}/disable`, { method: 'POST' })
}

/** DELETE /skills/{id}：删除（有 agent_skill_binding/expert_skill 引用 → 40902；审计 skill.delete） */
export function deleteSkill(id: number): Promise<{ deleted: boolean }> {
  return apiRequest<{ deleted: boolean }>(`/skills/${id}`, { method: 'DELETE' })
}

/** GET /skills/candidates?keyword=：@唤起候选（持 skill:{code}:use 且 enabled 且 approved；闸=agent:chat） */
export function listSkillCandidates(keyword?: string): Promise<SkillCandidate[]> {
  const params = new URLSearchParams()
  if (keyword && keyword.trim() !== '') params.set('keyword', keyword.trim())
  const qs = params.toString()
  return apiRequest<SkillCandidate[]>(`/skills/candidates${qs === '' ? '' : `?${qs}`}`)
}

/** POST /skills/draft-from-message：P1 R10-18 保存为技能草稿（frontmatter 预填，另存后走 upload 流） */
export function draftSkillFromMessage(payload: SkillDraftIn): Promise<SkillDraftOut> {
  return apiRequest<SkillDraftOut>('/skills/draft-from-message', { method: 'POST', body: payload })
}
