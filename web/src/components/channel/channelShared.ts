/**
 * 模型通道模块共享（迭代 10 T23）：文案入口 + 按 code 分支的错误文案（禁按 message 分支，同 mcpShared 先例）。
 * 40001/40902 场景（默认禁删/被引用/服务端校验）直显服务端 message（契约 §7.11 口径）。
 */
import { ApiError } from '../../api/http'
import texts from './texts.json'

export const channelTexts = texts

/** 通用错误文案（40301/40401/40901/-1；未收录 code → fallback） */
export function channelErrorText(code: number): string {
  const map = texts.errors as Record<string, string>
  return map[String(code)] ?? map.fallback
}

/** 操作类异常 → toast 文案（40001/40902 服务端明细直显，同 mcpShared 先例） */
export function channelToastText(e: unknown): string {
  if (e instanceof ApiError) {
    if (e.code === 40001 || e.code === 40902) return e.message
    return channelErrorText(e.code)
  }
  return channelErrorText(-1)
}

/** provider 值 → 展示名（未收录值原样透传） */
export function providerLabel(value: string): string {
  const hit = texts.providers.find((p) => p.value === value)
  return hit ? hit.label : value
}
