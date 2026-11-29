/**
 * 管理后台通用格式化（迭代 5；纯展示层机械变换，零业务文案）。
 * 文案片段（单位/连接符）由调用方从 texts.json 传入，本文件不含业务文案。
 */

/** 千分位整数（tokens/行数等） */
export function fmtInt(n: number): string {
  return n.toLocaleString('en-US')
}

/** 比率 → 百分比文本（0.116 → "11.6%"）；输入为 0~1 小数 */
export function fmtPercent(ratio: number): string {
  return `${(ratio * 100).toFixed(1)}%`
}

function pad2(n: number): string {
  return String(n).padStart(2, '0')
}

/** ISO 时间 → 本地 "YYYY-MM-DD HH:mm:ss"（非法输入原样返回） */
export function fmtDateTime(iso: string | null): string {
  if (!iso) return ''
  const ts = new Date(iso).getTime()
  if (Number.isNaN(ts)) return iso
  const d = new Date(ts)
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())} ${pad2(d.getHours())}:${pad2(d.getMinutes())}:${pad2(d.getSeconds())}`
}

/** 秒数 → [天数, 小时数, 分钟数]（运行时长展示；单位文案由 texts.json 提供） */
export function splitUptime(seconds: number): { days: number; hours: number; minutes: number } {
  const total = Math.max(0, Math.floor(seconds))
  const days = Math.floor(total / 86400)
  const hours = Math.floor((total % 86400) / 3600)
  const minutes = Math.floor((total % 3600) / 60)
  return { days, hours, minutes }
}
