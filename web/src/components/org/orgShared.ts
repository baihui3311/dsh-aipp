/**
 * 组织树/数据范围模块共享（迭代 10 T18）：文案入口 + 按 code 分支的错误文案（禁按 message 分支）。
 * 40001 场景明细（删除保护数量/移动成环/范围值非法/dept 非法）在服务端 message 内，直显（同 kbToastText 先例）。
 */
import { ApiError } from '../../api/http'
import texts from './texts.json'

export const orgTexts = texts

/** 通用错误文案（40301/40401/40901/42901/-1；未收录 code → fallback） */
export function orgErrorText(code: number): string {
  const map = texts.errors as Record<string, string>
  return map[String(code)] ?? map.fallback
}

/** 操作类异常 → toast 文案（40001 服务端场景明细直显） */
export function orgToastText(e: unknown): string {
  if (e instanceof ApiError) {
    if (e.code === 40001) return e.message
    return orgErrorText(e.code)
  }
  return orgErrorText(-1)
}
