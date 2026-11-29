<script setup lang="ts">
/**
 * API 数据记录整页详情（批次5，2026-10-16 设计稿 §6 / CG13，路由 /dev/api-records/:id）。
 * 现网列表行内展开区的四段长 JSON 搬进五个页签：概要 / 业务数据 / 发送参数 / 响应 / 错误；
 * 取数走新 GET /apis/data-records/{record_id}（B5，唯一一笔请求）——列表是分页的，
 * 第 N 页某行 URL 直接刷新必须能拿到那一行，404 由 40401 错误面板兜。
 * 页签标题标出后端的截断事实（响应摘要 2000 字符 / 错误信息列宽 1000），空值给 .cat-state 说明。
 * business_data 解析（operation/FormId/字段-写入值/Result）沿用现网 bizData/modelEntries/prettyResult
 * 口径，解析失败降级原文 <pre>，不白屏；列表改版后不再需要这套函数，故只留本页。
 * 「看该接口全部调用」回列表带 query ?endpoint=；「接口详情」跳 /dev/apis/{id}?type=endpoint（既有路由）。
 * 文案来自 components/apis/texts.json 的 records.detail 段（JSON 豁免硬编码扫描）。
 */
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { getDataRecord } from '../api/apis'
import { ApiError } from '../api/http'
import CatalogDetail from '../components/catalog/CatalogDetail.vue'
import type { CatalogTag } from '../components/catalog/CatalogCard.vue'
import { CAT_ICON, CAT_ICON_CLASS } from '../components/catalog/catalogShared'
import { useToast } from '../composables/useToast'
import { fmtDateTime } from '../utils/format'
import texts from '../components/apis/texts.json'
import type { ApiDataRecordItem } from '../types'

const route = useRoute()
const router = useRouter()
const toast = useToast()
const t = texts
const d = t.records.detail
const l = t.records.list
const pg = t.page
const c = t.catalog

const record = ref<ApiDataRecordItem | null>(null)
const loading = ref(true)
const errorCode = ref<number | null>(null)
const tab = ref('overview')

const tabs = [
  { key: 'overview', label: d.tab_overview },
  { key: 'biz', label: d.tab_biz },
  { key: 'params', label: d.tab_params },
  { key: 'response', label: d.tab_response },
  { key: 'error', label: d.tab_error },
]

function fill(tpl: string, kv: Record<string, string>): string {
  return Object.entries(kv).reduce((acc, [k, v]) => acc.replace(`{${k}}`, v), tpl)
}

// ---------- 长文本解析（现网列表展开区那套搬进来，改为对单条 record 生效） ----------
interface BizDetail {
  operation?: string
  form_id?: string
  model?: Record<string, unknown> | unknown[]
  result?: unknown
}

function parseJson(raw: string | null | undefined): unknown {
  if (!raw) return undefined
  try {
    return JSON.parse(raw) as unknown
  } catch {
    return undefined
  }
}

/** JSON 文本美化；非法 JSON 原样返回（降级不白屏） */
function pretty(raw: string | null | undefined): string {
  if (!raw) return ''
  const p = parseJson(raw)
  if (p === undefined) return raw
  try {
    return JSON.stringify(p, null, 2)
  } catch {
    return raw
  }
}

function bizData(raw: string | null | undefined): BizDetail | null {
  if (!raw) return null
  const p = parseJson(raw)
  return p && typeof p === 'object' && !Array.isArray(p) ? (p as BizDetail) : null
}

function stringifyVal(v: unknown): string {
  if (v === null || v === undefined) return d.val_none
  if (typeof v === 'string') return v
  if (typeof v === 'object') return JSON.stringify(v, null, 2)
  return String(v)
}

function modelEntries(biz: BizDetail | null): { key: string; value: string }[] {
  if (!biz || biz.model === undefined || biz.model === null) return []
  if (Array.isArray(biz.model)) {
    return biz.model.map((v, i) => ({ key: fill(d.entry_tpl, { i: String(i) }), value: stringifyVal(v) }))
  }
  if (typeof biz.model === 'object') {
    return Object.entries(biz.model as Record<string, unknown>).map(([k, v]) => ({ key: k, value: stringifyVal(v) }))
  }
  return [{ key: 'model', value: String(biz.model) }]
}

function resultText(biz: BizDetail | null): string {
  if (!biz || biz.result === undefined || biz.result === null) return ''
  try {
    return JSON.stringify(biz.result, null, 2)
  } catch {
    return String(biz.result)
  }
}

// ---------- 派生展示 ----------
const biz = computed(() => bizData(record.value?.business_data))
const bizFields = computed(() => modelEntries(biz.value))
const bizResult = computed(() => resultText(biz.value))
const paramsText = computed(() => pretty(record.value?.parameters))
const responseText = computed(() => pretty(record.value?.response_excerpt))

function statusOf(v: 'ok' | 'error'): { text: string; tone: CatalogTag['tone'] } {
  return v === 'ok' ? { text: l.status_ok, tone: 'ok' } : { text: l.status_error, tone: 'err' }
}
function httpText(v: number | null | undefined): string {
  return v === null || v === undefined ? c.cell_none : String(v)
}
function latencyText(v: number | null | undefined): string {
  return v === null || v === undefined ? c.cell_none : `${v}${pg.test_latency_suffix}`
}

const heroTitle = computed(() => {
  const r = record.value
  return r ? fill(d.hero_title, { endpoint: r.endpoint_name, id: String(r.id) }) : '—'
})

const heroSub = computed(() => {
  const r = record.value
  if (!r) return ''
  return fill(d.hero_sub, {
    time: fmtDateTime(r.created_at),
    connector: r.connector_name,
    user: r.username,
    http: httpText(r.http_status),
    latency: latencyText(r.latency_ms),
  })
})

const statusTags = computed<CatalogTag[]>(() => {
  const r = record.value
  if (!r) return []
  const out: CatalogTag[] = [{ text: statusOf(r.status).text, tone: statusOf(r.status).tone }]
  if (r.record_id) out.push({ text: fill(d.tag_record, { id: r.record_id }), tone: 'info' })
  return out
})

const recordedRows = computed(() => {
  const r = record.value
  if (!r) return []
  const yn = (v: string | null) => (v ? d.kv_yes : d.kv_no)
  return [
    { label: d.rec_params, value: yn(r.parameters) },
    { label: d.rec_biz, value: yn(r.business_data) },
    { label: d.rec_response, value: yn(r.response_excerpt) },
    { label: d.rec_error, value: yn(r.error_message) },
  ]
})

// ---------- 错误面板（与列表同一口径 + 40401 深链失效） ----------
function panelErrorText(code: number | null): string {
  if (code === 40301) return d.err_forbidden
  if (code === 40401) return d.err_not_found
  if (code === null || code === 0) return d.err_failed
  if (code === -1) return d.err_network
  return fill(d.err_biz, { code: String(code) })
}
const errorText = computed(() => (errorCode.value !== null ? panelErrorText(errorCode.value) : ''))

async function fetchOne(): Promise<void> {
  loading.value = true
  errorCode.value = null
  try {
    record.value = await getDataRecord(Number(route.params.id))
  } catch (e) {
    record.value = null
    errorCode.value = e instanceof ApiError ? e.code : -1
  } finally {
    loading.value = false
  }
}

// ---------- 操作组 ----------
async function copyResponse(): Promise<void> {
  const raw = record.value?.response_excerpt
  if (!raw) {
    toast.show(d.copy_none, 'error')
    return
  }
  try {
    await navigator.clipboard.writeText(raw)
    toast.show(d.copy_ok, 'success')
  } catch {
    toast.show(d.copy_failed, 'error')
  }
}

function goAllCalls(): void {
  const ep = record.value?.endpoint_id
  if (ep === null || ep === undefined) return
  void router.push({ path: '/dev/api-records', query: { endpoint: String(ep) } })
}

function goEndpoint(): void {
  const ep = record.value?.endpoint_id
  if (ep === null || ep === undefined) return
  void router.push(`/dev/apis/${ep}?type=endpoint`)
}

function back(): void {
  void router.push('/dev/api-records')
}

onMounted(() => {
  void fetchOne()
})
</script>

<template>
  <CatalogDetail
    :title="heroTitle"
    :subtitle="heroSub"
    :status-tags="statusTags"
    :icon-path="CAT_ICON.api"
    :icon-class="CAT_ICON_CLASS.api"
    :tabs="tabs"
    :back-label="d.back"
    :loading="loading"
    :loading-text="pg.loading"
    :error-text="errorText"
    v-model:tab="tab"
    @back="back"
    @retry="fetchOne"
  >
    <template #actions>
      <button
        type="button"
        class="rounded-control bg-ink px-3 py-1.5 text-[12.5px] font-medium text-white transition-opacity hover:opacity-90 disabled:opacity-50"
        :disabled="record === null"
        @click="copyResponse"
      >
        {{ d.op_copy }}
      </button>
      <button
        type="button"
        class="rounded-control border border-line bg-white px-3 py-1.5 text-[12.5px] text-ink-secondary transition-colors hover:border-primary hover:text-primary disabled:opacity-50"
        :disabled="record === null || record.endpoint_id === null"
        @click="goAllCalls"
      >
        {{ d.op_all_calls }}
      </button>
      <button
        type="button"
        class="rounded-control border border-line bg-white px-3 py-1.5 text-[12.5px] text-ink-secondary transition-colors hover:border-primary hover:text-primary disabled:opacity-50"
        :disabled="record === null || record.endpoint_id === null"
        @click="goEndpoint"
      >
        {{ d.op_endpoint_detail }}
      </button>
    </template>

    <template #content>
      <template v-if="record">
        <!-- ===== 概要 ===== -->
        <template v-if="tab === 'overview'">
          <div class="cat-sec">
            <div class="cat-sec__h">
              {{ d.sec_result }}<span>{{ d.sec_result_hint }}</span>
            </div>
            <div class="cat-sec__b">
              <div class="flex flex-wrap items-center gap-1.5">
                <span class="cat-tag" :class="record.status === 'ok' ? 'bg-[#ecfdf3] text-[#12805c]' : 'bg-[#fef2f2] text-[#c0342b]'">
                  {{ statusOf(record.status).text }}
                </span>
                <span class="cat-tag font-mono" :title="l.col_http_note">HTTP {{ httpText(record.http_status) }}</span>
                <span class="cat-tag font-mono">{{ latencyText(record.latency_ms) }}</span>
                <span v-if="record.record_id" class="cat-tag font-mono bg-[#eff6ff] text-[#157eec]">
                  {{ fill(d.tag_record, { id: record.record_id }) }}
                </span>
              </div>
              <p v-if="record.error_message" class="mt-2 break-all text-[12px] text-[#c0342b]">
                {{ record.error_message.split('\n')[0] }}
              </p>
            </div>
          </div>
          <div class="cat-sec">
            <div class="cat-sec__h">
              {{ d.sec_recorded }}<span>{{ d.sec_recorded_hint }}</span>
            </div>
            <div class="cat-sec__b">
              <div class="cat-kv">
                <div v-for="(row, i) in recordedRows" :key="i">
                  <div class="cat-kv__k">{{ row.label }}</div>
                  <div class="cat-kv__v">{{ row.value }}</div>
                </div>
              </div>
            </div>
          </div>
        </template>

        <!-- ===== 业务数据 ===== -->
        <template v-else-if="tab === 'biz'">
          <div v-if="!record.business_data" class="cat-state">{{ d.biz_empty }}</div>
          <!-- 解析失败：降级原文 pre，不白屏 -->
          <div v-else-if="biz === null" class="cat-sec">
            <div class="cat-sec__h">
              {{ d.sec_biz }}<span>{{ d.biz_parse_failed }}</span>
            </div>
            <div class="cat-sec__b">
              <pre class="m-0 max-h-[460px] overflow-auto whitespace-pre-wrap break-all rounded-control bg-sidebar px-3 py-2.5 font-mono text-[12px] leading-[1.6] text-ink-secondary">{{ record.business_data }}</pre>
            </div>
          </div>
          <template v-else>
            <div class="cat-sec">
              <div class="cat-sec__h">
                {{ d.sec_biz }}<span>{{ d.sec_biz_hint }}</span>
              </div>
              <div class="cat-sec__b">
                <div class="flex flex-wrap gap-1.5">
                  <span v-if="biz.operation" class="cat-tag bg-[#eff6ff] text-[#157eec]">{{ fill(d.tag_operation, { v: biz.operation }) }}</span>
                  <span v-if="biz.form_id" class="cat-tag bg-[#eff6ff] text-[#157eec]">{{ fill(d.tag_form_id, { v: biz.form_id }) }}</span>
                </div>
                <table v-if="bizFields.length" class="mt-2.5 w-full border-collapse text-[12px]">
                  <thead>
                    <tr class="bg-sidebar text-left text-ink-secondary">
                      <th class="w-[240px] border border-line px-2 py-1.5 font-medium">{{ d.col_field }}</th>
                      <th class="border border-line px-2 py-1.5 font-medium">{{ d.col_value }}</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr v-for="(f, i) in bizFields" :key="i" class="border-t border-line">
                      <td class="border border-line px-2 py-1.5 font-mono text-ink">{{ f.key }}</td>
                      <td class="whitespace-pre-wrap break-all border border-line px-2 py-1.5 text-ink-secondary">{{ f.value }}</td>
                    </tr>
                  </tbody>
                </table>
                <p v-else class="mt-2 text-[12px] text-ink-faint">{{ d.biz_model_empty }}</p>
              </div>
            </div>
            <div class="cat-sec">
              <div class="cat-sec__h">{{ d.sec_result_pack }}</div>
              <div class="cat-sec__b">
                <p v-if="!bizResult" class="text-[12px] text-ink-faint">{{ d.biz_result_empty }}</p>
                <pre
                  v-else
                  class="m-0 max-h-[460px] overflow-auto whitespace-pre-wrap break-all rounded-control bg-sidebar px-3 py-2.5 font-mono text-[12px] leading-[1.6] text-ink-secondary"
                >{{ bizResult }}</pre>
              </div>
            </div>
          </template>
        </template>

        <!-- ===== 发送参数 ===== -->
        <div v-else-if="tab === 'params'" class="cat-sec">
          <div class="cat-sec__h">
            {{ d.sec_params }}<span>{{ d.sec_params_hint }}</span>
          </div>
          <div class="cat-sec__b">
            <p v-if="!record.parameters" class="text-[12px] text-ink-faint">{{ d.params_empty }}</p>
            <pre
              v-else
              class="m-0 max-h-[460px] overflow-auto whitespace-pre-wrap break-all rounded-control bg-sidebar px-3 py-2.5 font-mono text-[12px] leading-[1.6] text-ink-secondary"
            >{{ paramsText }}</pre>
          </div>
        </div>

        <!-- ===== 响应 ===== -->
        <div v-else-if="tab === 'response'" class="cat-sec">
          <div class="cat-sec__h">
            {{ d.sec_response }}<span>{{ d.sec_response_hint }}</span>
          </div>
          <div class="cat-sec__b">
            <p v-if="!record.response_excerpt" class="text-[12px] text-ink-faint">{{ d.response_empty }}</p>
            <pre
              v-else
              class="m-0 max-h-[460px] overflow-auto whitespace-pre-wrap break-all rounded-control bg-sidebar px-3 py-2.5 font-mono text-[12px] leading-[1.6] text-ink-secondary"
            >{{ responseText }}</pre>
          </div>
        </div>

        <!-- ===== 错误 ===== -->
        <div v-else class="cat-sec">
          <div class="cat-sec__h">
            {{ d.sec_error }}<span>{{ d.sec_error_hint }}</span>
          </div>
          <div class="cat-sec__b">
            <div v-if="record.error_message" class="whitespace-pre-wrap break-all rounded-control bg-sidebar px-3 py-2.5 text-[12px] leading-[1.6] text-[#c0342b]">
              {{ record.error_message }}
            </div>
            <p v-else class="text-[12px] text-ink-faint">{{ record.status === 'error' ? d.error_none_failed : d.error_empty_ok }}</p>
          </div>
        </div>
      </template>
    </template>

    <template #aside>
      <div v-if="record" class="flex flex-col gap-3">
        <div class="cat-kv">
          <div>
            <div class="cat-kv__k">{{ d.kv_record }}</div>
            <div class="cat-kv__v font-mono">#{{ record.id }}</div>
          </div>
          <div>
            <div class="cat-kv__k">{{ d.kv_endpoint }}</div>
            <div class="cat-kv__v">{{ record.endpoint_name }}</div>
          </div>
          <div>
            <div class="cat-kv__k">{{ d.kv_connector }}</div>
            <div class="cat-kv__v">{{ record.connector_name }}</div>
          </div>
          <div>
            <div class="cat-kv__k">{{ d.kv_user }}</div>
            <div class="cat-kv__v font-mono text-[12px]">{{ record.username }}</div>
          </div>
          <div>
            <div class="cat-kv__k">{{ d.kv_status_http }}</div>
            <!-- 两值并排：让「error 但 HTTP 200」「HTTP 空值（未发出）」一眼看懂 -->
            <div class="cat-kv__v">
              <span :class="record.status === 'ok' ? 'text-[#12805c]' : 'text-[#c0342b]'">{{ statusOf(record.status).text }}</span>
              <span class="text-ink-faint"> · </span>
              <span class="font-mono">{{ httpText(record.http_status) }}</span>
            </div>
          </div>
          <div>
            <div class="cat-kv__k">{{ d.kv_record_id }}</div>
            <div class="cat-kv__v font-mono text-[12px]" :class="record.record_id ? 'font-medium text-primary' : 'text-ink-faint'">
              {{ record.record_id ?? c.cell_none }}
            </div>
          </div>
          <div>
            <div class="cat-kv__k">{{ d.kv_latency }}</div>
            <div class="cat-kv__v font-mono text-[12px]">{{ latencyText(record.latency_ms) }}</div>
          </div>
          <div>
            <div class="cat-kv__k">{{ d.kv_time }}</div>
            <div class="cat-kv__v font-mono text-[12px]">{{ fmtDateTime(record.created_at) }}</div>
          </div>
        </div>
        <p class="text-[11px] leading-[1.6] text-ink-faint">{{ d.kv_note }}</p>
      </div>
    </template>
  </CatalogDetail>
</template>
