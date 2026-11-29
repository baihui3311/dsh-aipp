/**
 * MCP 服务模块共享（迭代 10 T21）：文案入口 + 按 code 分支的错误文案（禁按 message 分支，同 kbShared 先例）。
 * 40001 场景（tools 拉取失败等）直显服务端 message（契约 §7.7 口径）。
 */
import { ApiError } from '../../api/http'
import texts from './texts.json'

export const mcpTexts = texts

/** 通用错误文案（40301/40401/40901/-1；未收录 code → fallback） */
export function mcpErrorText(code: number): string {
  const map = texts.errors as Record<string, string>
  return map[String(code)] ?? map.fallback
}

/** 操作类异常 → toast 文案（40001 服务端明细直显，同 DatasourceFormDrawer 先例） */
export function mcpToastText(e: unknown): string {
  if (e instanceof ApiError) {
    if (e.code === 40001) return e.message
    return mcpErrorText(e.code)
  }
  return mcpErrorText(-1)
}
