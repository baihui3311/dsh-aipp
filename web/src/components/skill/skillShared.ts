/**
 * 技能模块共享（迭代 10）：文案入口 + 按 code 分支的错误文案（禁按 message 分支）+
 * 扫描报告字段守卫（scan_report 结构随扫描器版本演进，前端按字段守卫渲染，契约 §7.4）。
 */
import { ApiError } from '../../api/http'
import texts from './texts.json'

export const skillTexts = texts

/** 通用错误文案（40301/40401/40901/42901/-1；未收录 code → fallback） */
export function skillErrorText(code: number): string {
  const map = texts.errors as Record<string, string>
  return map[String(code)] ?? map.fallback
}

/** 操作类异常 → toast 文案（40001 服务端场景明细直显，同 kbToastText 先例） */
export function skillToastText(e: unknown): string {
  if (e instanceof ApiError) {
    if (e.code === 40001) return e.message
    return skillErrorText(e.code)
  }
  return skillErrorText(-1)
}

// ---------- 扫描报告字段守卫（契约 §7.4：结构随扫描器版本演进，按字段守卫渲染） ----------

export interface ScanRuleView {
  name: string
  desc: string
}

export interface ScanHitView {
  rule: string
  file: string
  line_no: number
  snippet: string
}

export interface ScanFileView {
  path: string
  bytes: number
  sha256: string
}

export interface ScanReportView {
  verdict: string
  hasScripts: boolean
  rules: ScanRuleView[]
  hits: ScanHitView[]
  files: ScanFileView[]
  errors: string[]
}

function asRecord(x: unknown): Record<string, unknown> | null {
  return typeof x === 'object' && x !== null ? (x as Record<string, unknown>) : null
}

function asStr(x: unknown): string {
  return typeof x === 'string' ? x : ''
}

function asNum(x: unknown): number {
  return typeof x === 'number' && Number.isFinite(x) ? x : 0
}

/** scan_report JSON → 视图模型（缺字段给空值，绝不抛异常） */
export function parseScanReport(report: Record<string, unknown> | null): ScanReportView | null {
  if (report === null) return null
  const scan = asRecord(report.scan)
  const rulesRaw = Array.isArray(scan?.rules) ? scan.rules : []
  const hitsRaw = Array.isArray(scan?.hits) ? scan.hits : []
  const filesRaw = Array.isArray(report.files) ? report.files : []
  const errorsRaw = Array.isArray(report.errors) ? report.errors : []
  return {
    verdict: asStr(report.verdict),
    hasScripts: report.has_scripts === true,
    rules: rulesRaw
      .map(asRecord)
      .filter((r): r is Record<string, unknown> => r !== null)
      .map((r) => ({ name: asStr(r.name), desc: asStr(r.desc) })),
    hits: hitsRaw
      .map(asRecord)
      .filter((h): h is Record<string, unknown> => h !== null)
      .map((h) => ({
        rule: asStr(h.rule),
        file: asStr(h.file),
        line_no: asNum(h.line_no),
        snippet: asStr(h.snippet),
      })),
    files: filesRaw
      .map(asRecord)
      .filter((f): f is Record<string, unknown> => f !== null)
      .map((f) => ({
        path: asStr(f.path),
        bytes: asNum(f.bytes),
        sha256: asStr(f.sha256),
      })),
    errors: errorsRaw.filter((e): e is string => typeof e === 'string'),
  }
}
