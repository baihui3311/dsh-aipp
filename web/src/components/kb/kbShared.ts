/**
 * 知识库模块共享（迭代 7）：文案入口 + 按 code 分支的错误文案（禁按 message 分支，PRD §7.5）。
 * 40902（删除有绑定的库）为动态文案：优先取 envelope data.bound_count 插值（mock 提供），
 * 缺失时回退服务端 detail 文案（契约 §7.1 明确该 detail 文案含绑定数 N）——分支依据始终是 code。
 */
import { ApiError } from '../../api/http'
import texts from './texts.json'

export const kbTexts = texts

/** 通用错误文案（40301/40401/40901/40903/42901/-1；未收录 code → fallback） */
export function kbErrorText(code: number): string {
  const map = texts.errors as Record<string, string>
  return map[String(code)] ?? map.fallback
}

/** 操作类异常 → toast 文案（40001 服务端场景明细直显，同 DatasourceFormDrawer 先例） */
export function kbToastText(e: unknown): string {
  if (e instanceof ApiError) {
    if (e.code === 40001) return e.message
    return kbErrorText(e.code)
  }
  return kbErrorText(-1)
}

/** 40902 绑定中删库：绑定数插值（data.bound_count 优先，契约 detail 文案兜底） */
export function kbDeleteBoundText(e: ApiError): string {
  const data = e.data as { bound_count?: unknown } | null
  const n = data && typeof data.bound_count === 'number' ? data.bound_count : null
  if (n !== null) return `${texts.list.delete_bound_prefix}${n}${texts.list.delete_bound_suffix}`
  return e.message
}

/** chunk 来源定位（D7-11：pdf 页码 / docx 段落 / xlsx Sheet+行；NULL → —） */
export function kbChunkMetaText(meta: {
  page?: number
  para_start?: number
  sheet?: string
  row_start?: number
} | null): string {
  const t = texts.chunks
  if (!meta) return t.meta_empty
  if (typeof meta.page === 'number') return `${t.meta_page_prefix}${meta.page}${t.meta_page_suffix}`
  if (typeof meta.para_start === 'number') return `${t.meta_para_prefix}${meta.para_start}`
  if (meta.sheet !== undefined && typeof meta.row_start === 'number') {
    return `${meta.sheet}${t.meta_sheet_row_sep}${meta.row_start}${t.meta_sheet_row_suffix}`
  }
  return t.meta_empty
}

/** 文件大小展示（KB/MB 一位小数） */
export function kbFileSizeText(bytes: number): string {
  const t = texts.docs
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)}${t.size_unit_mb}`
  return `${Math.max(1, Math.round(bytes / 1024))}${t.size_unit_kb}`
}
