/**
 * 调度任务共享（迭代 6）：调度友好文案 / 客户端下次执行时间预览 / 错误文案按 code 分支 /
 * 运行记录家族（中心页·单任务历史页·单条运行详情）展示辅助。
 * - computeNextRun 为 D6-14 服务端纯函数的客户端镜像（预览用途，真值以服务端回写 next_run_at 为准）：
 *   interval_hours → now+N 小时；daily → 当日 HH:mm（已过则次日）；weekly → 下一个周几 HH:mm
 *   （weekday 1=周一 ISO 口径；HH:mm=本地时间，与调度器进程本地时区口径一致）。
 * - 文案片段（前缀/单位/星期名）全部来自 texts.json，本文件不含业务文案。
 */
import texts from './texts.json'
import { fmtDateTime, fmtInt } from '../../utils/format'
import type { ScheduleType, TaskRunItem, TaskSchedule } from '../../types'

const ERROR_TEXTS = texts.errors as Record<string, string>

/** 统一错误文案（按 code 分支禁按 message；未知码走 fallback） */
export function taskErrorText(code: number): string {
  return ERROR_TEXTS[String(code)] ?? ERROR_TEXTS.fallback
}

const TIME_RE = /^([01]\d|2[0-3]):([0-5]\d)$/

/** HH:mm 合法性（调度三模式 daily/weekly 共用） */
export function isValidTime(time: string | undefined): time is string {
  return typeof time === 'string' && TIME_RE.test(time)
}

/** 调度参数完整性校验（预览与提交共用；合法返回 true） */
export function isScheduleComplete(type: ScheduleType, schedule: TaskSchedule): boolean {
  if (type === 'interval_hours') {
    return Number.isInteger(schedule.hours) && (schedule.hours as number) >= 1 && (schedule.hours as number) <= 168
  }
  if (type === 'daily') return isValidTime(schedule.time)
  return (
    isValidTime(schedule.time) &&
    Number.isInteger(schedule.weekday) &&
    (schedule.weekday as number) >= 1 &&
    (schedule.weekday as number) <= 7
  )
}

/**
 * 客户端下次执行时间预览（D6-14 镜像；now 默认当前）。
 * 参数不完整返回 null（表单显示「完善调度参数后显示」）。
 */
export function computeNextRun(type: ScheduleType, schedule: TaskSchedule, now: Date = new Date()): Date | null {
  if (!isScheduleComplete(type, schedule)) return null
  if (type === 'interval_hours') {
    return new Date(now.getTime() + (schedule.hours as number) * 3600 * 1000)
  }
  const [hh, mm] = (schedule.time as string).split(':').map(Number)
  const candidate = new Date(now.getFullYear(), now.getMonth(), now.getDate(), hh, mm, 0, 0)
  if (type === 'daily') {
    return candidate.getTime() > now.getTime() ? candidate : new Date(candidate.getTime() + 86400 * 1000)
  }
  // weekly：weekday 1=周一 … 7=周日（ISO；JS getDay() 0=周日）
  const targetJsDay = (schedule.weekday as number) % 7
  let delta = (targetJsDay - now.getDay() + 7) % 7
  if (delta === 0 && candidate.getTime() <= now.getTime()) delta = 7
  return new Date(candidate.getTime() + delta * 86400 * 1000)
}

/** 调度友好文案（PRD 5.4：「每天 08:00」「每周一 08:00」「每 4 小时」；数据驱动零硬编码） */
export function scheduleText(type: ScheduleType, schedule: TaskSchedule): string {
  const s = texts.schedule
  if (type === 'interval_hours') {
    return `${s.interval_prefix}${schedule.hours ?? '?'}${s.interval_suffix}`
  }
  if (type === 'daily') {
    return `${s.daily_prefix}${schedule.time ?? ''}`
  }
  // PRD 5.4 形态「每周一 08:00」：weekdays 选项为「周一…周日」，此处剥前缀与 weekly_prefix 拼接
  const wd = schedule.weekday !== undefined ? weekdayName(schedule.weekday).replace(/^\u5468/, '') : ''
  return `${s.weekly_prefix}${wd} ${schedule.time ?? ''}`
}

/** 星期名（1=周一 … 7=周日） */
export function weekdayName(weekday: number): string {
  return (texts.schedule.weekdays as string[])[weekday - 1] ?? ''
}

/** 运行状态徽标文案（success/error/timeout/missed/running） */
export function runStatusText(status: string): string {
  const map = texts.status as Record<string, string>
  return map[status] ?? status
}

// ---------------------------------------------------------------------------
// 运行记录家族展示辅助（2026-10-16 流水页目录改版）
// 中心页 / 单任务历史页 / 单条运行详情三处共用。改版前这两个列表页各写了一份同名函数
// （statusBadgeClass / latencyText / tokensText / artifactsText / errorSummaryOf），
// 同一状态在两页底色不同（timeout 现网 #fffbeb vs 目录语义色 #fffaeb）——这里收口为唯一实现。
// 文案片段仍全部来自 texts.json（runs 段＝运行家族共用源，catalog 段＝改版新增），本文件不含业务文案。
// ---------------------------------------------------------------------------

/** 徽标语义档位（CatalogCard/CatalogDetail 的 tone 子集，可直接传给它们的 props） */
export type RunTone = 'muted' | 'ok' | 'warn' | 'err' | 'info'

const RUN_TONE_BY_STATUS: Record<string, RunTone> = {
  success: 'ok',
  error: 'err',
  timeout: 'warn',
  running: 'info',
}

/** 状态 → 语义档（missed 与未知状态一律 muted：灰） */
export function runStatusTone(status: string): RunTone {
  return RUN_TONE_BY_STATUS[status] ?? 'muted'
}

/** 语义色沿用现网字面量（禁自造色值；深色皮由既有重定向块兜） */
const RUN_TONE_CLASS: Record<RunTone, string> = {
  ok: 'bg-[#ecfdf3] text-[#12805c]',
  err: 'bg-[#fef2f2] text-[#c0342b]',
  warn: 'bg-[#fffaeb] text-[#b25e09]',
  info: 'bg-[#eff6ff] text-[#157eec]',
  muted: 'bg-muted text-ink-faint',
}

/** 状态徽标类名（表格徽标用；卡片走 CatalogCard 的 statusTone，同一档位同一色） */
export function statusBadgeClass(status: string): string {
  return RUN_TONE_CLASS[runStatusTone(status)]
}

/** 触发方式文案（schedule=自动、manual=手动） */
export function triggerText(trigger: string): string {
  return trigger === 'manual' ? texts.runs.trigger_manual : texts.runs.trigger_schedule
}

/** 耗时：毫秒 → 秒一位小数（后端已算好 latency_ms，前端不再拿时间戳相减） */
export function latencyText(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return texts.runs.latency_none
  return `${(ms / 1000).toFixed(1)}${texts.runs.latency_unit}`
}

/** 行内耗时（missed 行不补耗时——本次根本没执行，沿用现网口径） */
export function runLatencyText(run: TaskRunItem): string {
  return run.status === 'missed' ? texts.runs.latency_none : latencyText(run.latency_ms)
}

/** tokens 入/出：采集链路不调模型，task_run 6360 行里 6358 行为 NULL——故列表撤列、只留详情 */
export function tokensText(run: Pick<TaskRunItem, 'tokens_in' | 'tokens_out'>): string {
  if (run.tokens_in === null || run.tokens_out === null) return texts.runs.tokens_none
  return `${fmtInt(run.tokens_in)} / ${fmtInt(run.tokens_out)}`
}

/** 产物数：现网 artifact_count > 0 的行 0 条——故列表撤列、只留详情 */
export function artifactsText(run: Pick<TaskRunItem, 'artifact_count'>): string {
  if (run.artifact_count === null) return texts.runs.artifact_none
  return `${run.artifact_count}${texts.runs.artifact_unit}`
}

/**
 * 「开始 · 结束」合并格（CG09 第 4 列）：只有 running 行需要单独表达「还没结束」；
 * 同日只补时分秒（05:58:08 → 05:59:27），跨日回全长，避免「→ 09:26:30」被读成同一天。
 */
export function timeRangeText(startedAt: string, finishedAt: string | null): string {
  const sep = texts.catalog.runs_time_sep
  const start = fmtDateTime(startedAt)
  if (!finishedAt) return `${start}${sep}${texts.catalog.runs_time_ongoing}`
  const end = fmtDateTime(finishedAt)
  return `${start}${sep}${end.slice(0, 10) === start.slice(0, 10) ? end.slice(11) : end}`
}

/** 卡片视图（CG10）六槽映射结果：与表格同一份数据，切换只换渲染器 */
export interface RunCardFields {
  name: string
  sub: string
  desc: string
  tags: { text: string; tone?: RunTone; mono?: boolean }[]
  meta: string[]
  status: string
  statusTone: RunTone
}

/** 卡片槽位：名称=任务名 / 副行=运行号+触发 / 描述=时间·耗时（失败行显错误摘要全文，CSS line-clamp-2 收） */
export function runCardFields(run: TaskRunItem, taskName: string): RunCardFields {
  const c = texts.catalog
  const time = timeRangeText(run.started_at, run.finished_at)
  const latency = runLatencyText(run)
  const failed = run.status === 'error' || run.status === 'timeout'
  const desc =
    run.status === 'missed'
      ? c.runs_card_missed
      : run.status === 'running'
        ? c.runs_card_running
        : failed
          ? run.error_summary || c.runs_card_no_summary
          : run.session_id === null
            ? c.runs_card_ok.replace('{time}', time).replace('{latency}', latency)
            : c.runs_card_ok_session.replace('{time}', time).replace('{latency}', latency)
  const tags: RunCardFields['tags'] = []
  if (run.error_summary) tags.push({ text: c.runs_tag_error, tone: 'err' })
  tags.push(
    run.session_id === null
      ? { text: c.runs_no_session, tone: 'warn' }
      : { text: c.runs_card_tag_session.replace('{id}', String(run.session_id)), tone: 'warn', mono: true },
  )
  tags.push({ text: c.runs_card_tag_artifacts.replace('{n}', String(run.artifact_count ?? 0)) })
  const started =
    run.status === 'missed'
      ? c.runs_card_meta_missed.replace('{time}', fmtDateTime(run.started_at))
      : fmtDateTime(run.started_at)
  return {
    name: taskName,
    sub: c.runs_card_sub.replace('{id}', String(run.id)).replace('{trigger}', triggerText(run.trigger)),
    desc,
    tags,
    meta: [started, latency],
    status: runStatusText(run.status),
    statusTone: runStatusTone(run.status),
  }
}
