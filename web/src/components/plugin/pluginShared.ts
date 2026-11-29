/**
 * 插件模块共享（迭代 10 T22）：文案入口 + 按 code 分支的错误文案（禁按 message 分支，同 mcpShared 先例）。
 * 40001（manifest 校验/超量/已卸载启停）与 40901（版本重复）场景直显服务端 message。
 */
import { ApiError } from '../../api/http'
import texts from './texts.json'

export const pluginTexts = texts

/** 通用错误文案（40301/40401/-1；未收录 code → fallback） */
export function pluginErrorText(code: number): string {
  const map = texts.errors as Record<string, string>
  return map[String(code)] ?? map.fallback
}

/** 操作类异常 → toast 文案（40001/40901 服务端明细直显） */
export function pluginToastText(e: unknown): string {
  if (e instanceof ApiError) {
    if (e.code === 40001 || e.code === 40901) return e.message
    return pluginErrorText(e.code)
  }
  return pluginErrorText(-1)
}
