<script setup lang="ts">
/**
 * 确认卡片（迭代 10，契约 §7.12 R10-08；T17 空壳先行 D10-25⑧，T20 实装）：
 * - 待确认卡片：scene 标题 + params + preview（action/table/rows 表格化）+ expire_at 倒计时（PRD §7.3 UI 契约）
 * - 确认/取消：X-Confirm-Token 头调 api/command.ts（confirm_token 仅会话发起人可见，永不渲染到 DOM）
 * - 回执就地更新：确认/取消后 PUT command-receipt，服务端按库内事实派生终态 status/result
 *   合并进卡片并剥离 confirm_token（D10-17 用后作废）；重复点击禁用（服务端幂等兜底）
 * - 批准固化（codex 对照 C-3）：pending 卡勾选「记住本会话」→ confirm?remember=session，
 *   服务端落会话 allow 规则，本会话内同类命令后续免卡自动执行（global 档预留不做）
 * - 终态：confirmed(executed 绿/failed 红)/cancelled 灰/expired 灰（本地时钟派生，服务端归约为准）
 * 渲染接线：经 ./messageRenderers.ts MESSAGE_CARD_RENDERERS['confirm'] 注册位挂入消息流（msg_type='confirm'）。
 * preview 形态守卫：types 封盘标注 string，T10 实测帧为对象 {action,table,rows}——两形并容（偏差已上报）。
 * 文案全部来自 ./texts-confirm.json（独立文件不动 chat/texts.json，串行链避让同 T19 先例）。
 */
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { ApiError } from '../../api/http'
import { cancelCommand, confirmCommand } from '../../api/command'
import { updateCommandReceipt } from '../../api/chat'
import { useToast } from '../../composables/useToast'
import type { CommandStatus, ConfirmMessageContent } from '../../types'
import texts from './texts-confirm.json'

const props = defineProps<{ content: ConfirmMessageContent; messageId?: number | null }>()

const toast = useToast()
const acting = ref<'confirm' | 'cancel' | null>(null)
const rememberChoice = ref(false)
// confirm/cancel 路由参数 = 写命令整数主键（command_pk）；旧回放消息无 pk 字段，
// 回落 Number(command_id)——业务号为 cmd- 字符串时必 NaN（iter10 遗留缺陷，E2E 实证）
const commandPk = props.content.command_pk ?? Number(props.content.command_id)
const nowTick = ref(Date.now())
let tickTimer: number | null = null

onMounted(() => {
  tickTimer = window.setInterval(() => {
    nowTick.value = Date.now()
  }, 30000)
})
onBeforeUnmount(() => {
  if (tickTimer !== null) window.clearInterval(tickTimer)
})

// ---------- 终态派生：服务端 status 优先；pending + 本地时钟超期 → expired（服务端归约为准） ----------
const isExpired = computed(
  () =>
    !props.content.status &&
    props.content.expire_at !== null &&
    Date.parse(props.content.expire_at) <= nowTick.value,
)
const terminalStatus = computed<CommandStatus | 'expired' | null>(() => {
  if (props.content.status) return props.content.status
  if (isExpired.value) return 'expired'
  return null
})

// ---------- 倒计时文本（分钟级，30s tick 足够；PRD「（24h 内有效）」口径） ----------
const remainText = computed(() => {
  if (props.content.expire_at === null) return ''
  const ms = Date.parse(props.content.expire_at) - nowTick.value
  if (ms <= 0) return ''
  const minutes = Math.ceil(ms / 60000)
  const t = texts.pending
  if (minutes >= 60) {
    const h = Math.floor(minutes / 60)
    const m = minutes % 60
    return `${t.expire_prefix}${h}${t.expire_hours_sep}${m}${t.expire_minutes}${t.expire_suffix}`
  }
  if (minutes <= 1) return `${t.expire_imminent}`
  return `${t.expire_prefix}${minutes}${t.expire_minutes}${t.expire_suffix}`
})

// ---------- params 键值行 ----------
const paramEntries = computed(() =>
  Object.entries(props.content.params ?? {}).map(([k, v]) => ({
    key: k,
    value: v === null || v === undefined ? texts.receipt.null_text : typeof v === 'object' ? JSON.stringify(v) : String(v),
  })),
)

// ---------- preview 守卫解析（string JSON / 对象 / 纯文本 三形并容） ----------
interface PreviewTable {
  kind: 'table'
  action: string | null
  table: string | null
  columns: string[]
  rows: Array<Record<string, unknown>>
}
interface PreviewText {
  kind: 'text'
  text: string
}
type PreviewView = PreviewTable | PreviewText | null

function asRecord(x: unknown): Record<string, unknown> | null {
  return typeof x === 'object' && x !== null && !Array.isArray(x) ? (x as Record<string, unknown>) : null
}

const previewView = computed<PreviewView>(() => {
  let raw: unknown = props.content.preview
  if (typeof raw === 'string') {
    const s = raw.trim()
    if (s === '') return null
    try {
      raw = JSON.parse(s)
    } catch {
      return { kind: 'text', text: s }
    }
  }
  const obj = asRecord(raw)
  if (!obj) return null
  const rowsRaw = Array.isArray(obj.rows) ? obj.rows : []
  const rows = rowsRaw.map((r) => asRecord(r) ?? { value: r })
  const columns: string[] = []
  for (const r of rows) {
    for (const k of Object.keys(r)) {
      if (!columns.includes(k)) columns.push(k)
    }
  }
  return {
    kind: 'table',
    action: typeof obj.action === 'string' ? obj.action : null,
    table: typeof obj.table === 'string' ? obj.table : null,
    columns,
    rows,
  }
})

function cellText(v: unknown): string {
  if (v === null || v === undefined) return texts.receipt.null_text
  if (typeof v === 'object') return JSON.stringify(v)
  return String(v)
}

// ---------- 回执（result 键值行；结构随执行器演进，守卫渲染） ----------
const resultEntries = computed(() => {
  const obj = asRecord(props.content.result)
  if (!obj) return []
  return Object.entries(obj).map(([k, v]) => ({ key: k, value: cellText(v) }))
})

// ---------- 终态应用：就地更新卡片（剥离 confirm_token，D10-17 用后作废） ----------
// 就地更新是有意设计：content 即 chat.messages 内的共享响应式对象（MessageList 直渲染该数组），
// 改它即改单一数据源；经 emit 改道 store 反而复制出第二份数据（vue/no-mutating-props 豁免）
function applyTerminal(status: CommandStatus, result: Record<string, unknown> | null): void {
  // eslint-disable-next-line vue/no-mutating-props
  props.content.status = status
  // eslint-disable-next-line vue/no-mutating-props
  props.content.result = result
  delete (props.content as { confirm_token?: string }).confirm_token
}

/** 拉服务端回执（事实派生终态）；失败静默——本地终态已先行应用，刷新后服务端消息行为准 */
async function pullReceipt(): Promise<void> {
  if (props.messageId == null) return
  try {
    const res = await updateCommandReceipt(props.messageId)
    // eslint-disable-next-line vue/no-mutating-props
    props.content.status = res.content.status
    // eslint-disable-next-line vue/no-mutating-props
    props.content.result = res.content.result ?? null
    delete (props.content as { confirm_token?: string }).confirm_token
  } catch {
    // 回执失败不覆盖本地终态（texts.errors.err_receipt 口径：刷新后以服务端为准）
  }
}

function toastError(e: unknown): void {
  if (e instanceof ApiError) {
    if (e.code === 40301) {
      toast.show(texts.errors.err_40301, 'error')
      return
    }
    if (e.code === 40001 || e.code === 40901) {
      toast.show(e.message || texts.errors.err_fallback, 'error')
      return
    }
    if (e.code === 40401) {
      toast.show(texts.errors.err_40401, 'error')
      return
    }
    if (e.code === -1) {
      toast.show(texts.errors.err_network, 'error')
      return
    }
  }
  toast.show(texts.errors.err_fallback, 'error')
}

async function onConfirm(): Promise<void> {
  if (acting.value !== null || terminalStatus.value !== null) return
  acting.value = 'confirm'
  try {
    // C-3 批准固化：勾选「记住」→ remember=session，服务端落会话 allow 规则，
    // 本会话内同类命令后续自动执行（confirm_token 用后即废，勾选状态不持久）
    const out = await confirmCommand(
      commandPk,
      props.content.confirm_token ?? '',
      rememberChoice.value ? 'session' : undefined,
    )
    applyTerminal(out.status, out.result)
    await pullReceipt()
  } catch (e) {
    toastError(e)
    // 40901（已取消/已超时）：服务端已归约终态——拉回执就地同步卡片
    if (e instanceof ApiError && e.code === 40901) await pullReceipt()
  } finally {
    acting.value = null
  }
}

async function onCancel(): Promise<void> {
  if (acting.value !== null || terminalStatus.value !== null) return
  acting.value = 'cancel'
  try {
    await cancelCommand(commandPk, props.content.confirm_token ?? '')
    applyTerminal('cancelled', null)
    await pullReceipt()
  } catch (e) {
    toastError(e)
    if (e instanceof ApiError && e.code === 40901) await pullReceipt()
  } finally {
    acting.value = null
  }
}
</script>

<template>
  <div class="w-full max-w-[560px] overflow-hidden rounded-card border border-line bg-white">
    <!-- 待确认态 -->
    <template v-if="terminalStatus === null">
      <div class="flex items-center gap-2 border-b border-line bg-sidebar px-3 py-2">
        <svg viewBox="0 0 24 24" class="h-3.5 w-3.5 shrink-0 text-primary" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <path d="M12 20h9" />
          <path d="M16.5 3.5a2.121 2.121 0 0 1 3 3L7 19l-4 1 1-4Z" />
        </svg>
        <span class="shrink-0 rounded-full bg-primary-light px-2 py-0.5 text-[11px] font-medium text-primary">
          {{ texts.pending.badge }}
        </span>
        <span class="min-w-0 truncate text-[13px] font-medium text-ink">{{ content.title }}</span>
        <div class="flex-1"></div>
        <span v-if="remainText" class="shrink-0 text-[11px] text-ink-faint">{{ remainText }}</span>
      </div>

      <!-- 参数键值行 -->
      <div v-if="paramEntries.length > 0" class="border-b border-line px-3 py-2">
        <div class="mb-1 text-[11px] text-ink-faint">{{ texts.pending.label_params }}</div>
        <div class="flex flex-col gap-0.5">
          <div v-for="p in paramEntries" :key="p.key" class="flex items-baseline gap-2 text-[12px]">
            <span class="shrink-0 text-ink-secondary">{{ p.key }}</span>
            <span class="min-w-0 break-all text-ink">{{ p.value }}</span>
          </div>
        </div>
      </div>

      <!-- 影响预览（action/table/rows 表格化） -->
      <div v-if="previewView" class="border-b border-line px-3 py-2">
        <div class="mb-1 flex items-center gap-2 text-[11px] text-ink-faint">
          <span>{{ texts.pending.label_preview }}</span>
          <template v-if="previewView.kind === 'table'">
            <span v-if="previewView.action" class="rounded-full bg-[#fff1f0] px-1.5 py-px font-medium text-[#c0342b]">{{ previewView.action }}</span>
            <span v-if="previewView.table" class="text-ink-secondary">{{ texts.pending.label_table }}：{{ previewView.table }}</span>
          </template>
        </div>
        <div v-if="previewView.kind === 'table' && previewView.rows.length > 0" class="overflow-auto">
          <table class="w-full border-collapse text-[12px]">
            <thead>
              <tr>
                <th
                  v-for="c in previewView.columns"
                  :key="c"
                  class="border-b border-line px-2 py-1 text-left font-medium text-ink-secondary"
                >
                  {{ c }}
                </th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(row, ri) in previewView.rows" :key="ri">
                <td v-for="c in previewView.columns" :key="c" class="border-b border-line/60 px-2 py-1 text-ink">
                  {{ cellText(row[c]) }}
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <div v-else-if="previewView.kind === 'text'" class="text-[12px] text-ink">{{ previewView.text }}</div>
      </div>

      <!-- 操作行（点击中禁用；重复点击服务端幂等兜底）+ 批准固化勾选（C-3） -->
      <div class="border-b border-line px-3 py-2">
        <label class="flex cursor-pointer items-center gap-1.5 text-[12px] text-ink-secondary">
          <input
            v-model="rememberChoice"
            type="checkbox"
            class="h-3.5 w-3.5 shrink-0 accent-primary"
          />
          <span>{{ texts.pending.remember_label }}</span>
          <span class="text-[11px] text-ink-faint">{{ texts.pending.remember_hint }}</span>
        </label>
      </div>
      <div class="flex items-center gap-2 px-3 py-2">
        <button
          type="button"
          class="rounded-control bg-primary px-3 py-1.5 text-[12px] font-medium text-white transition-opacity disabled:opacity-50"
          :disabled="acting !== null"
          @click="onConfirm"
        >
          {{ acting === 'confirm' ? texts.pending.acting_confirm : texts.pending.confirm_btn }}
        </button>
        <button
          type="button"
          class="rounded-control border border-line bg-white px-3 py-1.5 text-[12px] text-ink-secondary transition-colors hover:border-primary hover:text-primary disabled:opacity-50"
          :disabled="acting !== null"
          @click="onCancel"
        >
          {{ acting === 'cancel' ? texts.pending.acting_cancel : texts.pending.cancel_btn }}
        </button>
      </div>
    </template>

    <!-- 回执终态（就地更新；confirm_token 已剥离不展示） -->
    <template v-else>
      <div class="flex items-center gap-2 border-b border-line bg-sidebar px-3 py-2">
        <svg viewBox="0 0 24 24" class="h-3.5 w-3.5 shrink-0 text-ink-faint" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <path d="M12 20h9" />
          <path d="M16.5 3.5a2.121 2.121 0 0 1 3 3L7 19l-4 1 1-4Z" />
        </svg>
        <span
          class="shrink-0 rounded-full px-2 py-0.5 text-[11px] font-medium"
          :class="
            terminalStatus === 'executed'
              ? 'bg-[#ecfdf3] text-[#12805c]'
              : terminalStatus === 'failed'
                ? 'bg-[#fff1f0] text-[#c0342b]'
                : 'bg-primary-soft text-ink-secondary'
          "
        >
          {{
            terminalStatus === 'executed'
              ? texts.receipt.executed
              : terminalStatus === 'failed'
                ? texts.receipt.failed
                : terminalStatus === 'expired'
                  ? texts.receipt.expired
                  : texts.receipt.cancelled
          }}
        </span>
        <span class="min-w-0 truncate text-[13px] font-medium text-ink">{{ content.title }}</span>
      </div>
      <div v-if="resultEntries.length > 0" class="px-3 py-2">
        <div class="mb-1 text-[11px] text-ink-faint">{{ texts.receipt.label_result }}</div>
        <div class="flex flex-col gap-0.5">
          <div v-for="r in resultEntries" :key="r.key" class="flex items-baseline gap-2 text-[12px]">
            <span class="shrink-0 text-ink-secondary">{{ r.key }}</span>
            <span class="min-w-0 break-all text-ink">{{ r.value }}</span>
          </div>
        </div>
      </div>
    </template>
  </div>
</template>
