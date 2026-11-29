/**
 * 业务预警接口封装（036；全挂 bizalert:manage）。
 * 单据模式：biz_alert 表头 + biz_alert_item 表体；审核 unaudited→audited 单向一次性
 * （重复 40901）；关闭须已审核（未审核先关 40901 / 已关闭再关 40901）。
 */
import type { BizAlertCreateIn, BizAlertItem, BizAlertListOut, BizAlertRemarkIn } from '../types'
import { apiRequest } from './http'

/** GET /bizalerts：分页列表（审核/关闭状态过滤 + keyword 命中单号/标题/摘要） */
export function listBizAlerts(params: {
  audit_status?: string | null
  close_status?: string | null
  keyword?: string | null
  page?: number
  size?: number
}): Promise<BizAlertListOut> {
  const qs = new URLSearchParams()
  if (params.audit_status) qs.set('audit_status', params.audit_status)
  if (params.close_status) qs.set('close_status', params.close_status)
  if (params.keyword && params.keyword.trim()) qs.set('keyword', params.keyword.trim())
  qs.set('page', String(params.page ?? 1))
  qs.set('size', String(params.size ?? 20))
  const q = qs.toString()
  return apiRequest<BizAlertListOut>(`/bizalerts${q ? `?${q}` : ''}`)
}

/** GET /bizalerts/{id}：详情（表头 + 表体明细行 seq 正序） */
export function getBizAlert(id: number): Promise<BizAlertItem> {
  return apiRequest<BizAlertItem>(`/bizalerts/${id}`)
}

/** POST /bizalerts：手工新建（source_type=manual；单号自动生成；默认未审核/未关闭） */
export function createBizAlert(payload: BizAlertCreateIn): Promise<BizAlertItem> {
  return apiRequest<BizAlertItem>('/bizalerts', { method: 'POST', body: payload })
}

/** POST /bizalerts/{id}/audit：审核（未审核→已审核，单向一次性；重复 40901） */
export function auditBizAlert(id: number, payload: BizAlertRemarkIn = {}): Promise<BizAlertItem> {
  return apiRequest<BizAlertItem>(`/bizalerts/${id}/audit`, { method: 'POST', body: payload })
}

/** POST /bizalerts/{id}/close：关闭（须已审核；open→closed；重复 40901） */
export function closeBizAlert(id: number, payload: BizAlertRemarkIn = {}): Promise<BizAlertItem> {
  return apiRequest<BizAlertItem>(`/bizalerts/${id}/close`, { method: 'POST', body: payload })
}
