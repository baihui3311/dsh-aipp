/**
 * 多语言接口封装（042，/i18n；bundle 免鉴权，管理端点挂 i18n:manage）。
 * 错误按 code 分支（禁按 message）。
 */
import { apiRequest, devMockTransport, tokenStore, ApiError, BIZ } from './http'

/** 单条目（中/英聚合展示用） */
export interface I18nEntryItem {
  ns: string
  key: string
  texts: Record<string, string>
  source: string
}

/** bundle：{ns: {key: text}} */
export function fetchI18nBundle(locale: string): Promise<Record<string, Record<string, string>>> {
  return apiRequest<Record<string, Record<string, string>>>(`/i18n/bundle?locale=${encodeURIComponent(locale)}`)
}

export function listI18nNamespaces(): Promise<{ items: Array<{ ns: string; count: number }> }> {
  return apiRequest('/i18n/namespaces')
}

export function listI18nEntries(params: {
  ns?: string
  q?: string
  missing_locale?: string
  page?: number
  size?: number
}): Promise<{ items: I18nEntryItem[]; total: number; page: number; size: number }> {
  const qs = new URLSearchParams()
  if (params.ns) qs.set('ns', params.ns)
  if (params.q) qs.set('q', params.q)
  if (params.missing_locale) qs.set('missing_locale', params.missing_locale)
  qs.set('page', String(params.page ?? 1))
  qs.set('size', String(params.size ?? 50))
  return apiRequest(`/i18n/entries?${qs.toString()}`)
}

export function upsertI18nEntry(payload: {
  ns: string
  key: string
  locale: string
  text: string
}): Promise<{ ns: string; key: string; locale: string; text: string; source: string }> {
  return apiRequest('/i18n/entry', { method: 'PUT', body: payload })
}

export function seedI18nMenus(): Promise<{ added: number }> {
  return apiRequest('/i18n/seed', { method: 'POST' })
}

/** POST /i18n/import：xlsx 批量导入（multipart，同 sysCatalog 先例） */
export async function importI18n(file: File): Promise<{ imported: number; failed: Array<{ row: number; error: string }> }> {
  const mocked = await devMockTransport('/i18n/import', {
    method: 'POST',
    body: { file_name: file.name, file_size_bytes: file.size },
    accessToken: tokenStore.access,
  })
  if (mocked !== null) {
    if (mocked.body.code !== 0) {
      throw new ApiError(mocked.body.code, mocked.body.message, mocked.status, mocked.body.data)
    }
    return mocked.body.data as { imported: number; failed: Array<{ row: number; error: string }> }
  }
  const form = new FormData()
  form.append('file', file)
  let res: Response
  try {
    res = await fetch('/api/v1/i18n/import', {
      method: 'POST',
      headers: tokenStore.access ? { Authorization: `Bearer ${tokenStore.access}` } : {},
      body: form,
    })
  } catch {
    throw new ApiError(-1, '网络异常，请检查连接后重试', 0)
  }
  const body = (await res.json()) as { code?: number; message?: string; data?: { imported: number; failed: Array<{ row: number; error: string }> } }
  if (body.code !== 0) throw new ApiError(body.code ?? BIZ.INTERNAL, body.message ?? '', res.status)
  return body.data ?? { imported: 0, failed: [] }
}
