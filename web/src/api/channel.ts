/**
 * 模型通道接口封装（迭代 10，契约 §7.11；全挂 model:manage，R10-23 P1）。
 * T17 空壳先行（D10-25⑧）：函数签名+类型一次落盘，实现归 T23（ModelChannelView）。
 * 密钥零回显（仅 has_key 布尔）；默认通道唯一（事务内清旧置新，D10-20）；默认通道禁删 40001；
 * 指定通道不可用 50301 不静默换路（N11）；测试失败 50402。
 */
import { apiRequest } from './http'
import type {
  ModelChannelCreateIn,
  ModelChannelItem,
  ModelChannelOption,
  ModelChannelTestOut,
  ModelChannelUpdateIn,
} from '../types'

/** GET /model-channels：列表 */
export function listModelChannels(): Promise<ModelChannelItem[]> {
  return apiRequest<ModelChannelItem[]>('/model-channels')
}

/** GET /model-channels/options：用户级通道选项（2026-09-12 会话级通道选择器；
 *  仅 active、默认通道置顶；闸 agent:chat；零 base_url/零密钥回显） */
export function listModelChannelOptions(): Promise<ModelChannelOption[]> {
  return apiRequest<ModelChannelOption[]>('/model-channels/options')
}

/** POST /model-channels：新建（api_key→DPAPI 信封；UQ code 40901；审计 model.create） */
export function createModelChannel(payload: ModelChannelCreateIn): Promise<ModelChannelItem> {
  return apiRequest<ModelChannelItem>('/model-channels', { method: 'POST', body: payload })
}

/** PUT /model-channels/{id}：编辑（api_key 缺省=不变；审计 model.update） */
export function updateModelChannel(id: number, payload: ModelChannelUpdateIn): Promise<ModelChannelItem> {
  return apiRequest<ModelChannelItem>(`/model-channels/${id}`, { method: 'PUT', body: payload })
}

/** POST /model-channels/{id}/test：轻量连通（10s 护栏；回写 status/last_*；审计 model.test） */
export function testModelChannel(id: number): Promise<ModelChannelTestOut> {
  return apiRequest<ModelChannelTestOut>(`/model-channels/${id}/test`, { method: 'POST' })
}

/** POST /model-channels/{id}/set-default：设为默认（事务内清旧置新；审计 model.set_default） */
export function setDefaultModelChannel(id: number): Promise<ModelChannelItem> {
  return apiRequest<ModelChannelItem>(`/model-channels/${id}/set-default`, { method: 'POST' })
}

/** DELETE /model-channels/{id}：删除（默认通道禁删 40001；被 agent 引用 40902；审计 model.delete） */
export function deleteModelChannel(id: number): Promise<{ deleted: boolean }> {
  return apiRequest<{ deleted: boolean }>(`/model-channels/${id}`, { method: 'DELETE' })
}
