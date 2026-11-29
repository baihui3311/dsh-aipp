/**
 * 同步模块共享（迭代 15 / 029）：文案入口 + 按 code 分支的错误文案（同 mcpShared 先例）。
 * 40001 场景（未配置星空接入程序等）直显服务端 message。
 */
import { ApiError } from '../../api/http'
import texts from './texts.json'

export const syncTexts = texts

export function syncErrorText(code: number): string {
  const map = texts.errors as Record<string, string>
  return map[String(code)] ?? map.fallback
}

export function syncToastText(e: unknown): string {
  if (e instanceof ApiError) {
    if (e.code === 40001) return e.message
    return syncErrorText(e.code)
  }
  return syncErrorText(-1)
}
