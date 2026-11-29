/**
 * 插件接口封装（迭代 10，契约 §7.9；全挂 plugin:manage，R10-15 P1）。
 * T17 空壳先行（D10-25⑧）：函数签名+类型一次落盘，实现归 T22（PluginManageView，页面从简口径 PRD §12）。
 * 上传走 multipart FormData（同 uploadKbDoc 先例）；安装即解包注册内含技能包；停用联动内含技能停用。
 */
import { ApiError, BIZ, apiRequest, devMockTransport, tokenStore } from './http'
import type { PluginItem, PluginUploadOut } from '../types'

/** GET /plugins：列表（manifest 摘要） */
export function listPlugins(): Promise<PluginItem[]> {
  return apiRequest<PluginItem[]>('/plugins')
}

/**
 * POST /plugins/upload：multipart zip 含 plugin.json（manifest 校验缺项 40001；审计 plugin.install）。
 * 真实模式：FormData 单独 fetch（http.realTransport 固定 JSON Content-Type 不适用，同 uploadKbDoc）；
 * mock 模式：devMockTransport 桥传文件摘要（File 不可穿 mock 层；生产构建桥恒 null 不入包）。
 */
export async function uploadPlugin(file: File): Promise<PluginUploadOut> {
  const mocked = await devMockTransport('/plugins/upload', {
    method: 'POST',
    body: { file_name: file.name, file_size_bytes: file.size },
    accessToken: tokenStore.access,
  })
  if (mocked !== null) {
    if (mocked.body.code !== 0) {
      throw new ApiError(mocked.body.code, mocked.body.message, mocked.status, mocked.body.data)
    }
    return mocked.body.data as PluginUploadOut
  }
  const form = new FormData()
  form.append('file', file)
  let res: Response
  try {
    res = await fetch('/api/v1/plugins/upload', {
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
  return body.data as PluginUploadOut
}

/** POST /plugins/{id}/enable：启用（审计 plugin.enable） */
export function enablePlugin(id: number): Promise<PluginItem> {
  return apiRequest<PluginItem>(`/plugins/${id}/enable`, { method: 'POST' })
}

/** POST /plugins/{id}/disable：停用（联动内含技能停用；审计 plugin.disable） */
export function disablePlugin(id: number): Promise<PluginItem> {
  return apiRequest<PluginItem>(`/plugins/${id}/disable`, { method: 'POST' })
}

/** DELETE /plugins/{id}：卸载（状态 uninstall+内含技能停用，不删技能行留痕；审计 plugin.uninstall） */
export function uninstallPlugin(id: number): Promise<{ deleted: boolean }> {
  return apiRequest<{ deleted: boolean }>(`/plugins/${id}`, { method: 'DELETE' })
}
