/**
 * MCP 连接模块共享（2026-10-16 流水页目录改版批二·模块2）：文案入口 + 按 code 分支的错误文案
 * （禁按 message 分支，同 mcpShared 先例）+ 状态/来源枚举标签派生 + 时间短格式。
 * 凭据红线：本文件只处理展示文案，任何密钥明文都不经由此处（明文只在轮换响应面板就地渲染）。
 */
import { ApiError } from '../../api/http'
import { fmtDateTime } from '../../utils/format'
import type { CatalogTone } from '../catalog/CatalogCard.vue'
import texts from './texts.json'

export const connTexts = texts

/** {占位} 填充（同 apis/agent 口径，避免在 .vue 里拼中文） */
export function connFill(tpl: string, kv: Record<string, string>): string {
  return Object.entries(kv).reduce((acc, [k, v]) => acc.replace(`{${k}}`, v), tpl)
}

/** 通用错误文案（40301/40401/40901/40001/-1；未收录 code → fallback） */
export function connErrorText(code: number): string {
  const map = texts.errors as Record<string, string>
  return map[String(code)] ?? map.fallback
}

/** 操作类异常 → toast 文案（40001 服务端明细直显，同 mcpShared 先例） */
export function connToastText(e: unknown): string {
  if (e instanceof ApiError) {
    if (e.code === 40001) return e.message
    return connErrorText(e.code)
  }
  return connErrorText(-1)
}

/** status 三态标签（沿用现网字面量：启用 / 停用 / 已过期） */
export function connStatusText(status: string): string {
  const l = texts.list
  if (status === 'active') return l.status_active
  if (status === 'expired') return l.status_expired
  return l.status_disabled
}

/** status 三态配色（语义色由 CatalogCard/CatalogDetail 的 tone 表落成现网字面量类） */
export function connStatusTone(status: string): CatalogTone {
  if (status === 'active') return 'ok'
  if (status === 'expired') return 'err'
  return 'muted'
}

/** created_source 标签（self→自助创建 / chat→对话生成 / manual→管理员代开；未知原值照实显示） */
export function connSourceText(source: string): string {
  const map = texts.catalog.source_map as Record<string, string>
  return map[source] ?? connFill(texts.catalog.source_other, { v: source })
}

/** ISO 时间 → 本地「年-月-日 时:分」（列表尾行/表格用；秒对读者无信息量） */
export function connDateTime(iso: string | null): string {
  return trimTo(fmtDateTime(iso), 16)
}

/** ISO 时间 → 本地「年-月-日」（到期只看天） */
export function connDate(iso: string | null): string {
  return trimTo(fmtDateTime(iso), 10)
}

function trimTo(text: string, len: number): string {
  return text.length > len ? text.slice(0, len) : text
}
