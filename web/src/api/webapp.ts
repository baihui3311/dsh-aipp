/**
 * 网页小程序接口封装（迭代 11；列表/发布/改名/删除挂 webapp:manage，详情挂 agent:chat 登录即可看）。
 * 发布 = 快照语义：落库 html 为发布时产物快照，产物后续更新需重新发布。
 * 错误码：40001 仅 HTML 报告产物可发布、40401 产物/小程序不存在或不归属当前用户、40301 无 webapp:manage。
 */
import { apiRequest } from './http'
import type {
  Page,
  WebAppDetail,
  WebAppFileBrief,
  WebAppItem,
  WebAppLatest,
  WebAppListQuery,
  WebAppOption,
  WebAppPublishIn,
  WebAppUpdateIn,
} from '../types'

/** GET /webapps：分页列表（?keyword=&agent_code=） */
export function listWebapps(query: WebAppListQuery): Promise<Page<WebAppItem>> {
  const params = new URLSearchParams()
  if (query.keyword && query.keyword.trim() !== '') params.set('keyword', query.keyword.trim())
  if (query.agent_code && query.agent_code.trim() !== '') {
    params.set('agent_code', query.agent_code.trim())
  }
  params.set('page', String(query.page ?? 1))
  params.set('size', String(query.size ?? 20))
  return apiRequest<Page<WebAppItem>>(`/webapps?${params.toString()}`)
}

/** POST /webapps：将 HTML 报告产物发布为网页小程序（审计 webapp.publish） */
export function publishWebapp(payload: WebAppPublishIn): Promise<WebAppItem> {
  return apiRequest<WebAppItem>('/webapps', { method: 'POST', body: payload })
}

/** GET /webapps/{id}：详情（含 html 全文 + 数据文件摘要，供 iframe srcdoc 渲染） */
export function getWebapp(id: number): Promise<WebAppDetail> {
  return apiRequest<WebAppDetail>(`/webapps/${id}`)
}

/** GET /webapps/options：本人发布的小程序候选（018 采集任务绑定面；挂 agent:chat） */
export function getWebappOptions(): Promise<{ items: WebAppOption[] }> {
  return apiRequest<{ items: WebAppOption[] }>('/webapps/options')
}

/** GET /webapps/{id}/latest：轻量版本载荷（版本水位 + 文件时间戳映射；全屏页 30s 轮询） */
export function getWebappLatest(id: number): Promise<WebAppLatest> {
  return apiRequest<WebAppLatest>(`/webapps/${id}/latest`)
}

/** GET /webapps/{id}/files/{name}：单数据文件全文（JSONP 形态 .js；全屏页内联注入用） */
export function getWebappFile(id: number, name: string): Promise<WebAppFileBrief & { content: string }> {
  return apiRequest<WebAppFileBrief & { content: string }>(`/webapps/${id}/files/${encodeURIComponent(name)}`)
}

/** PUT /webapps/{id}：改名 / 描述（description null=不改、空串=清空；审计 webapp.update） */
export function updateWebapp(id: number, payload: WebAppUpdateIn): Promise<WebAppItem> {
  return apiRequest<WebAppItem>(`/webapps/${id}`, { method: 'PUT', body: payload })
}

/** DELETE /webapps/{id}：删除（审计 webapp.delete；成功载荷 {id}） */
export function deleteWebapp(id: number): Promise<{ id: number }> {
  return apiRequest<{ id: number }>(`/webapps/${id}`, { method: 'DELETE' })
}
