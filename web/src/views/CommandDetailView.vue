<script setup lang="ts">
/**
 * 命令整页详情（2026-10-16 能力目录改版，设计稿 §11-2 `/dev/commands/:id`，只读）。
 * 数据源：GET /commands/{id}（现网既有端点，draft 内 confirm_token 服务端已剥离，D10-17）。
 * 安全口径不变：本页不提供确认/取消——一次性票据只在对话确认卡片内下发，hero 按钮组里也不出现「确认」；
 * 只留「查看会话」（跳系统会话只读回放）与「复制参数」（剪贴板，零写操作）。
 * 发起人/确认人：CommandDetail 与列表接口均只回 user_id（created_by/confirm_by/audit.user_id），
 * 姓名需要用户目录接口（sys:manage 权限点，本页按只读口径不额外发请求）→ 统一显 `#id`，
 * 与 §11-1「列表仍显 ID，避免多一次查询」同口径。
 * 原只读抽屉 CommandDetailDrawer 的四段内容（参数/影响预览/执行结果/审计链）全量搬进本页签，
 * 能力不减；抽屉本体随本次改版删除（全站已无挂载点）。
 * 文案全部来自 components/command/texts.json。
 */
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ApiError, BIZ } from '../api/http'
import { getCommandDetail } from '../api/command'
import CatalogDetail from '../components/catalog/CatalogDetail.vue'
import type { CatalogTag } from '../components/catalog/CatalogCard.vue'
import { CAT_ICON, CAT_ICON_CLASS } from '../components/catalog/catalogShared'
import { useChatStore } from '../stores/chat'
import { useToast } from '../composables/useToast'
import { fmtDateTime } from '../utils/format'
import { commandErrorText, commandTexts } from '../components/command/commandShared'
import type { CommandDetail, CommandStatus } from '../types'

const route = useRoute()
const router = useRouter()
const chat = useChatStore()
const toast = useToast()
const t = commandTexts
const d = t.detail

const item = ref<CommandDetail | null>(null)
const loading = ref(true)
const errorText = ref('')
const tab = ref('overview')

const tabs = [
  { key: 'overview', label: d.tab_overview },
  { key: 'params', label: d.tab_params },
  { key: 'preview', label: d.tab_preview },
  { key: 'result', label: d.tab_result },
  { key: 'audit', label: d.tab_audit },
]

async function fetchOne(): Promise<void> {
  loading.value = true
  errorText.value = ''
  try {
    item.value = await getCommandDetail(Number(route.params.id))
  } catch (e) {
    errorText.value = commandErrorText(e instanceof ApiError ? e.code : -1)
  } finally {
    loading.value = false
  }
}

function back(): void {
  void router.push('/dev/commands')
}

function statusText(status: CommandStatus): string {
  return t.status[status]
}

function statusTone(status: CommandStatus): CatalogTag['tone'] {
  switch (status) {
    case 'executed':
      return 'ok'
    case 'draft':
      return 'warn'
    case 'failed':
      return 'err'
    case 'confirmed':
      return 'info'
    default:
      return 'muted'
  }
}

function userLabel(id: number | null): string {
  return id === null ? t.common.none : `#${id}`
}

function timeLabel(value: string | null): string {
  return value === null ? t.common.none : fmtDateTime(value)
}

function jsonText(v: unknown): string {
  if (v === null || v === undefined) return t.common.none
  if (typeof v === 'string') return v
  return JSON.stringify(v)
}

function asRecord(x: unknown): Record<string, unknown> | null {
  return typeof x === 'object' && x !== null && !Array.isArray(x) ? (x as Record<string, unknown>) : null
}

// ---------- 参数（只读键值 + 原文 JSON） ----------
const paramEntries = computed(() => {
  const params = asRecord(item.value?.draft?.params)
  if (!params) return []
  return Object.entries(params).map(([key, value]) => ({ key, value: jsonText(value) }))
})

const paramsJson = computed(() => {
  const params = asRecord(item.value?.draft?.params)
  return params ? JSON.stringify(params) : d.params_json_empty
})

// ---------- 影响预览（string JSON / 对象两形并容，同抽屉与 ConfirmCard 守卫口径） ----------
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

const previewView = computed<PreviewView>(() => {
  let raw: unknown = item.value?.draft?.preview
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

// ---------- 执行结果（结构随执行器演进，守卫渲染） ----------
const resultEntries = computed(() => {
  const obj = asRecord(item.value?.result)
  if (!obj) return []
  return Object.entries(obj).map(([key, value]) => ({ key, value: jsonText(value) }))
})

// ---------- 审计链（audit_log command.* 行） ----------
const auditRows = computed(() => {
  const rows = item.value?.audit_trail ?? []
  return rows.map((r) => ({
    action: typeof r.action === 'string' ? r.action : t.common.none,
    user: userLabel(typeof r.user_id === 'number' ? r.user_id : null),
    time: timeLabel(typeof r.created_at === 'string' ? r.created_at : null),
    detail: jsonText(r.detail),
  }))
})

const statusTags = computed<CatalogTag[]>(() => {
  const row = item.value
  if (!row) return []
  return [{ text: statusText(row.status), tone: statusTone(row.status) }]
})

const subtitle = computed(() => {
  const row = item.value
  if (!row) return ''
  const preview = previewView.value
  const action = preview?.kind === 'table' ? preview.action : null
  const table = preview?.kind === 'table' ? preview.table : null
  return d.hero_sub
    .replace('{scene}', row.scene_code)
    .replace('{action}', action ?? d.hero_action_none)
    .replace('{table}', table ?? d.hero_action_none)
    .replace('{creator}', userLabel(row.created_by))
    .replace('{created}', timeLabel(row.created_at))
    .replace('{expire}', timeLabel(row.expire_at))
})

/** 复制参数（只读动作，零写操作） */
async function copyParams(): Promise<void> {
  try {
    await navigator.clipboard.writeText(paramsJson.value)
    toast.show(d.copy_success, 'success')
  } catch {
    toast.show(d.copy_failed, 'error')
  }
}

const openingSession = ref(false)

async function openSession(): Promise<void> {
  const sessionId = item.value?.session_id
  if (sessionId === null || sessionId === undefined || openingSession.value) return
  openingSession.value = true
  try {
    await chat.openTaskSession(sessionId)
    void router.push('/chat')
  } catch (e) {
    toast.show(
      e instanceof ApiError && e.code === BIZ.NOT_FOUND ? d.session_open_failed : commandErrorText(e instanceof ApiError ? e.code : -1),
      'error',
    )
  } finally {
    openingSession.value = false
  }
}

onMounted(fetchOne)
</script>

<template>
  <CatalogDetail
    :title="item ? `${item.command_id} · ${item.scene_code}` : '—'"
    :subtitle="subtitle"
    :status-tags="statusTags"
    :icon-path="CAT_ICON.command"
    :icon-class="CAT_ICON_CLASS.command"
    :tabs="tabs"
    :back-label="d.back"
    :loading="loading"
    :loading-text="t.common.loading"
    :error-text="errorText"
    dense
    v-model:tab="tab"
    @back="back"
    @retry="fetchOne"
  >
    <!-- hero 操作组（只读口径：无确认/取消，D10-17） -->
    <template #actions>
      <template v-if="item">
        <button
          type="button"
          class="cat-btn"
          :disabled="item.session_id === null || openingSession"
          :title="item.session_id === null ? d.session_none : undefined"
          @click="openSession"
        >
          {{ d.op_view_session }}
        </button>
        <button type="button" class="cat-btn" @click="copyParams">{{ d.op_copy_params }}</button>
      </template>
    </template>

    <template #content>
      <template v-if="item">
        <!-- 概览：安全口径说明 + 四段摘要（§2-2 首页签=元信息+最重要关系表） -->
        <template v-if="tab === 'overview'">
          <div class="cat-sec">
            <div class="cat-sec__h">{{ d.title }}</div>
            <div class="cat-sec__b">{{ d.read_only_note }}</div>
          </div>
          <div class="cat-sec">
            <div class="cat-sec__h">{{ d.section_params }}<span>{{ d.params_hint }}</span></div>
            <div class="cat-sec__b font-mono text-[12px] break-all">{{ paramsJson }}</div>
          </div>
          <div class="cat-sec">
            <div class="cat-sec__h">{{ d.section_preview }}</div>
            <div class="cat-sec__b">
              <div v-if="previewView === null" class="text-ink-faint">{{ d.preview_empty }}</div>
              <div v-else-if="previewView.kind === 'text'" class="whitespace-pre-wrap break-all">{{ previewView.text }}</div>
              <div v-else class="text-ink-secondary">
                {{ d.preview_hint.replace('{action}', previewView.action ?? d.hero_action_none).replace('{table}', previewView.table ?? d.hero_action_none) }}
                <span class="ml-2 text-ink-faint">{{ previewView.rows.length }} × {{ previewView.columns.length }}</span>
              </div>
            </div>
          </div>
          <div class="cat-sec">
            <div class="cat-sec__h">{{ d.section_result }}</div>
            <div class="cat-sec__b">
              <div v-if="resultEntries.length === 0" class="text-ink-faint">{{ d.result_empty }}</div>
              <ul v-else class="flex flex-col gap-1 text-[12px]">
                <li v-for="r in resultEntries" :key="r.key" class="flex items-baseline gap-2">
                  <span class="shrink-0 text-ink-secondary">{{ r.key }}</span>
                  <span class="min-w-0 break-all text-ink">{{ r.value }}</span>
                </li>
              </ul>
            </div>
          </div>
        </template>

        <!-- 参数（载荷，只读） -->
        <div v-else-if="tab === 'params'" class="cat-sec">
          <div class="cat-sec__h">{{ d.section_params }}<span>{{ d.params_hint }}</span></div>
          <div class="cat-sec__b">
            <div class="break-all font-mono text-[12px] text-ink">{{ paramsJson }}</div>
            <div v-if="paramEntries.length === 0" class="mt-3 text-[12px] text-ink-faint">{{ d.params_empty }}</div>
            <ul v-else class="mt-3 flex flex-col gap-1 text-[12px]">
              <li v-for="p in paramEntries" :key="p.key" class="flex items-baseline gap-2">
                <span class="shrink-0 text-ink-secondary">{{ p.key }}</span>
                <span class="min-w-0 break-all text-ink">{{ p.value }}</span>
              </li>
            </ul>
          </div>
        </div>

        <!-- 影响预览（载荷的另一半，只读） -->
        <div v-else-if="tab === 'preview'" class="cat-sec">
          <div class="cat-sec__h">
            {{ d.section_preview }}
            <span v-if="previewView && previewView.kind === 'table'">
              {{ d.preview_hint.replace('{action}', previewView.action ?? d.hero_action_none).replace('{table}', previewView.table ?? d.hero_action_none) }}
            </span>
          </div>
          <div class="cat-sec__b">
            <div v-if="previewView === null" class="text-ink-faint">{{ d.preview_empty }}</div>
            <div v-else-if="previewView.kind === 'text'" class="whitespace-pre-wrap break-all text-ink">{{ previewView.text }}</div>
            <div v-else-if="previewView.rows.length === 0" class="text-ink-faint">{{ d.preview_empty }}</div>
            <div v-else class="overflow-x-auto">
              <table class="tbl w-full border-collapse text-[12px]">
                <thead>
                  <tr class="text-left text-[11px] text-ink-faint">
                    <th v-for="col in previewView.columns" :key="col" class="px-2 py-1.5 font-medium">{{ col }}</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="(row, ri) in previewView.rows" :key="ri" class="border-t border-line align-top">
                    <td v-for="col in previewView.columns" :key="col" class="min-w-0 break-all px-2 py-1.5 text-ink">
                      {{ jsonText(row[col]) }}
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>
        </div>

        <!-- 执行结果 -->
        <div v-else-if="tab === 'result'" class="cat-sec">
          <div class="cat-sec__h">{{ d.section_result }}<span>{{ timeLabel(item.executed_at) }}</span></div>
          <div class="cat-sec__b">
            <div v-if="resultEntries.length === 0" class="text-ink-faint">{{ d.result_empty }}</div>
            <ul v-else class="flex flex-col gap-1 text-[12px]">
              <li v-for="r in resultEntries" :key="r.key" class="flex items-baseline gap-2">
                <span class="shrink-0 text-ink-secondary">{{ r.key }}</span>
                <span class="min-w-0 break-all text-ink">{{ r.value }}</span>
              </li>
            </ul>
          </div>
        </div>

        <!-- 留痕（审计链） -->
        <div v-else class="cat-sec">
          <div class="cat-sec__h">{{ d.section_audit }}<span>{{ d.audit_hint }}</span></div>
          <div class="cat-sec__b">
            <div v-if="auditRows.length === 0" class="text-ink-faint">{{ d.audit_empty }}</div>
            <table v-else class="tbl w-full border-collapse text-[12px]">
              <thead>
                <tr class="text-left text-[11px] text-ink-faint">
                  <th class="px-2 py-1.5 font-medium">{{ d.audit_col_time }}</th>
                  <th class="px-2 py-1.5 font-medium">{{ d.audit_col_action }}</th>
                  <th class="px-2 py-1.5 font-medium">{{ d.audit_col_user }}</th>
                  <th class="px-2 py-1.5 font-medium">{{ d.audit_col_detail }}</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="(row, idx) in auditRows" :key="idx" class="border-t border-line align-top">
                  <td class="px-2 py-1.5 font-mono text-ink-faint">{{ row.time }}</td>
                  <td class="px-2 py-1.5"><span class="cat-tag font-mono">{{ row.action }}</span></td>
                  <td class="px-2 py-1.5 text-ink-secondary">{{ row.user }}</td>
                  <td class="min-w-0 break-all px-2 py-1.5 text-ink-secondary">{{ row.detail }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </template>
    </template>

    <!-- 右信息栏：标识 / 状态 / 人员 / 时间线 -->
    <template #aside>
      <div v-if="item" class="cat-kv">
        <div>
          <div class="cat-kv__k">{{ d.field_command_id }}</div>
          <div class="cat-kv__v font-mono text-[12px]">{{ item.command_id }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.field_scene }}</div>
          <div class="cat-kv__v font-mono text-[12px]">{{ item.scene_code }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.field_status }}</div>
          <div class="cat-kv__v">{{ statusText(item.status) }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.field_agent }}</div>
          <div class="cat-kv__v font-mono text-[12px]">{{ item.agent_code ?? t.common.none }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.field_session }}</div>
          <div class="cat-kv__v font-mono text-[12px]">{{ item.session_id === null ? t.common.none : `#${item.session_id}` }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.field_creator }}</div>
          <div class="cat-kv__v">{{ userLabel(item.created_by) }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.field_confirmer }}</div>
          <div class="cat-kv__v">{{ userLabel(item.confirm_by) }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.field_created }}</div>
          <div class="cat-kv__v text-[12px]">{{ timeLabel(item.created_at) }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.field_expire }}</div>
          <div class="cat-kv__v text-[12px]">{{ timeLabel(item.expire_at) }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.field_confirm_at }}</div>
          <div class="cat-kv__v text-[12px]">{{ timeLabel(item.confirm_at) }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.field_executed_at }}</div>
          <div class="cat-kv__v text-[12px]">{{ timeLabel(item.executed_at) }}</div>
        </div>
        <div class="text-[11.5px] text-ink-faint">{{ d.kv_users_note }}</div>
      </div>
    </template>
  </CatalogDetail>
</template>
