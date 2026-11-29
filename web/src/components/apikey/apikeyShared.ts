/**
 * API 密钥模块共享（迭代 10 T22）：文案入口 + 按 code 分支的错误文案（禁按 message 分支，同 mcpShared 先例）。
 * 40001 场景（scope 越权勾选等）直显服务端 message（契约 §7.8 口径）。
 */
import { ApiError } from '../../api/http'
import texts from './texts.json'

export const apikeyTexts = texts

/** 通用错误文案（40301/40401/40901/-1；未收录 code → fallback） */
export function apikeyErrorText(code: number): string {
  const map = texts.errors as Record<string, string>
  return map[String(code)] ?? map.fallback
}

/** 操作类异常 → toast 文案（40001 服务端明细直显） */
export function apikeyToastText(e: unknown): string {
  if (e instanceof ApiError) {
    if (e.code === 40001) return e.message
    return apikeyErrorText(e.code)
  }
  return apikeyErrorText(-1)
}
