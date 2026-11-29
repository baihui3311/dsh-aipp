/**
 * 系统设置接口封装（迭代 10，契约 §7.6；全挂 config:manage，R10-09）。
 * T21 实装（D10-25⑧ 骨架填充）：写后即失效缓存热生效（D10-18）；
 * 种子管控 4 键禁删 40001；类型校验失败 40001 误值不进库；UQ 冲突 40901；不存在 40401。
 */
import type { ConfigCreateIn, ConfigGroup, ConfigItem, ConfigUpdateIn } from '../types'
import { apiRequest } from './http'

/** GET /configs：分组展示（PRD §7.4 UI 契约） */
export function listConfigs(): Promise<ConfigGroup[]> {
  return apiRequest<ConfigGroup[]>('/configs')
}

/** PUT /configs/{group}/{key}：改值（int/bool/json 解析失败 40001；审计 config.update 含旧值→新值） */
export function updateConfig(group: string, key: string, payload: ConfigUpdateIn): Promise<ConfigItem> {
  return apiRequest<ConfigItem>(
    `/configs/${encodeURIComponent(group)}/${encodeURIComponent(key)}`,
    { method: 'PUT', body: payload },
  )
}

/** POST /configs：新键创建（UQ 冲突 40901；审计 config.create） */
export function createConfig(payload: ConfigCreateIn): Promise<ConfigItem> {
  return apiRequest<ConfigItem>('/configs', { method: 'POST', body: payload })
}

/** DELETE /configs/{group}/{key}：删除（种子管控 4 键禁删 40001；审计 config.delete） */
export function deleteConfig(group: string, key: string): Promise<{ deleted: boolean }> {
  return apiRequest<{ deleted: boolean }>(
    `/configs/${encodeURIComponent(group)}/${encodeURIComponent(key)}`,
    { method: 'DELETE' },
  )
}
