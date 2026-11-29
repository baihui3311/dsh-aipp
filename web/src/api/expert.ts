/**
 * 专家接口封装（迭代 10，契约 §7.10；管理挂 expert:manage，/experts/options 闸=agent:chat，R10-16 P1）。
 * T17 空壳先行（D10-25⑧）：函数签名+类型一次落盘，实现归 T22（ExpertCenterView + chat 专家选择器）。
 * persona 三段必填 40001；skill_ids 存在性校验；对话绑定走 ChatSendIn +expert_id（D10-22，见 api/chat.ts）。
 */
import { ApiError, BIZ, apiRequest, tokenStore } from './http'
import type {
  ExpertCreateIn,
  ExpertItem,
  ExpertOption,
  ExpertSuiteInstallOut,
  ExpertUpdateIn,
} from '../types'

/** GET /experts?keyword=：列表 */
export function listExperts(keyword?: string): Promise<ExpertItem[]> {
  const q = keyword !== undefined && keyword.trim() !== '' ? `?keyword=${encodeURIComponent(keyword.trim())}` : ''
  return apiRequest<ExpertItem[]>(`/experts${q}`)
}

/** POST /experts：新建（UQ code 40901；审计 expert.create） */
export function createExpert(payload: ExpertCreateIn): Promise<ExpertItem> {
  return apiRequest<ExpertItem>('/experts', { method: 'POST', body: payload })
}

/** PUT /experts/{id}：编辑（同上可选；审计 expert.update） */
export function updateExpert(id: number, payload: ExpertUpdateIn): Promise<ExpertItem> {
  return apiRequest<ExpertItem>(`/experts/${id}`, { method: 'PUT', body: payload })
}

/** DELETE /experts/{id}：删除（审计 expert.delete） */
export function deleteExpert(id: number): Promise<{ deleted: boolean }> {
  return apiRequest<{ deleted: boolean }>(`/experts/${id}`, { method: 'DELETE' })
}

/** GET /experts/options：对话专家选择器（闸=agent:chat；仅 active 专家出候选） */
export function listExpertOptions(): Promise<ExpertOption[]> {
  return apiRequest<ExpertOption[]>('/experts/options')
}

/**
 * POST /experts/suite/install：安装专家套件（multipart zip，同 uploadSkill fetch 链路先例）。
 * 套件=expert.json + SKILL.md + skills/ 联动技能；扫描 pass 即装齐（专家 upsert + 技能 approved+enabled）。
 */
export async function installExpertSuite(file: File): Promise<ExpertSuiteInstallOut> {
  const form = new FormData()
  form.append('file', file)
  let res: Response
  try {
    res = await fetch(`/api/v1/experts/suite/install`, {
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
  return body.data as ExpertSuiteInstallOut
}
