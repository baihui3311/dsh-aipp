<script setup lang="ts">
/**
 * API 数据记录页（028，/dev/api-records，权限点 api:manage）。
 * 批次5 流水页目录改版（2026-10-16 设计稿 §6 / CG12）：
 * - 664 行远超后端单页上限（le=100），改用服务端态机 useCatalogServer：
 *   页签（状态）/ 下拉（接口）/ 排序（order=id_desc|id_asc）/ 分页全部由后端算，
 *   每次状态变更一笔请求；首屏恰好 2 请求（一次列表 + 一次既有的接口下拉）。
 * - 页签计数直接用 B3 的 counts:{ok,error}（与列表同 WHERE、不含 status 维度），前端不再自算。
 * - 不设搜索框（设计稿 §6-②）：接口 6 个值、用户 2 个值，下拉比 LIKE 准且零后端。
 * - 表格默认（defaultView:'table'，数字密集流水靠列对齐）；卡片可切。
 * - 现网行内展开区（四段长 JSON）整块搬进整页详情 /dev/api-records/:id（CG13），
 *   行本身可点跳转；「看某接口全部调用」由详情页经 query ?endpoint= 回灌本页筛选。
 * - 越权直达：首接口 40301 → 外壳错误面板（panelErrorText 映射口径与现网一致）。
 * 文案来自 components/apis/texts.json 的 records.list 段（JSON 豁免硬编码扫描）。
 */
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { listDataRecords, listEndpoints } from '../api/apis'
import CatalogCard, { type CatalogTag } from '../components/catalog/CatalogCard.vue'
import CatalogShell from '../components/catalog/CatalogShell.vue'
import { CAT_ICON, CAT_ICON_CLASS, catalogTexts } from '../components/catalog/catalogShared'
import { useCatalogServer, type CatalogServerPage, type CatalogServerParams } from '../composables/useCatalogServer'
import { fmtDateTime } from '../utils/format'
import texts from '../components/apis/texts.json'
import type { ApiDataRecordItem, ApiEndpointItem } from '../types'

const route = useRoute()
const router = useRouter()
const t = texts
const l = t.records.list
const pg = t.page
const c = t.catalog

function fill(tpl: string, kv: Record<string, string>): string {
  return Object.entries(kv).reduce((acc, [k, v]) => acc.replace(`{${k}}`, v), tpl)
}

/** 深链回灌：详情页「看该接口全部调用」→ /dev/api-records?endpoint=7；建态机前读一次，
 *  走 defaultFilter 初值，避免「改 filter 触发 watch + onMounted refresh」的双请求。 */
function endpointFromQuery(): string {
  const v = String(route.query.endpoint ?? '')
  return /^\d+$/.test(v) && Number(v) > 0 ? v : ''
}

/** 状态 → 后端参数映射：tab=''|ok|error，filter=接口 id（'' 全部），sort=id_desc|id_asc。
 *  counts 补一个 '' 键（全部=ok+error），外壳按页签 key 取数即可显示 B3 全局计数。 */
async function fetchPage(p: CatalogServerParams): Promise<CatalogServerPage<ApiDataRecordItem>> {
  const out = await listDataRecords(
    p.page,
    p.size,
    p.filter ? Number(p.filter) : undefined,
    p.tab || undefined,
    p.sort === 'id_asc' ? 'id_asc' : 'id_desc',
  )
  return {
    items: out.items,
    total: out.total,
    counts: out.counts ? { '': out.counts.ok + out.counts.error, ok: out.counts.ok, error: out.counts.error } : null,
  }
}

const {
  tab,
  filter,
  sort,
  view,
  page,
  size,
  sizes,
  tabs,
  sortOptions,
  items,
  paged,
  total,
  tabCounts,
  loading,
  loaded,
  errorCode,
  refresh,
} = useCatalogServer<ApiDataRecordItem>({
  fetch: fetchPage,
  tabs: [
    { key: '', label: l.tab_all },
    { key: 'ok', label: l.tab_ok },
    { key: 'error', label: l.tab_error },
  ],
  defaultFilter: endpointFromQuery(),
  sortOptions: [
    { value: 'id_desc', label: l.sort_desc },
    { value: 'id_asc', label: l.sort_asc },
  ],
  defaultSort: 'id_desc',
  defaultView: 'table',
  defaultSize: 20,
  sizes: [20, 48, 100],
  storageKey: 'apirecords',
})

// ---------- 接口下拉（既有 listEndpoints，首屏唯一的一笔非列表请求） ----------
const endpoints = ref<ApiEndpointItem[]>([])

const filterOptions = computed(() => [
  { value: '', label: fill(l.filter_all, { n: String(endpoints.value.length) }) },
  ...endpoints.value.map((e) => ({
    value: String(e.id),
    label: fill(l.filter_endpoint_suffix, { name: e.name, connector: e.connector_name ?? c.cell_none }),
  })),
])

// ---------- 页头 meta / 错误面板文案（现网 panelErrorText 口径保留） ----------
const meta = computed(() => {
  if (!loaded.value || errorCode.value !== null) return ''
  const cnt = tabCounts.value
  return fill(l.meta, {
    total: String(cnt[''] ?? total.value),
    ok: String(cnt.ok ?? 0),
    error: String(cnt.error ?? 0),
  })
})

function panelErrorText(code: number | null): string {
  if (code === 40301) return l.err_forbidden
  if (code === null || code === 0) return l.err_failed
  if (code === -1) return l.err_network
  return fill(l.err_biz, { code: String(code) })
}
const shellError = computed(() => (errorCode.value !== null ? panelErrorText(errorCode.value) : ''))

/** 首屏未出结果前让外壳显「加载中」；此后 loading 只用于表格半透明提示，
 *  不再整体隐藏工具条（外壳在 loading 且 total>0 时仍渲染列表区）。 */
const firstPending = computed(() => !loaded.value && errorCode.value === null)

// ---------- 展示辅助 ----------
function statusOf(row: ApiDataRecordItem): { text: string; tone: CatalogTag['tone'] } {
  return row.status === 'ok' ? { text: l.status_ok, tone: 'ok' } : { text: l.status_error, tone: 'err' }
}
function latencyText(v: number | null): string {
  return v === null ? c.cell_none : `${v}${pg.test_latency_suffix}`
}
function httpText(v: number | null): string {
  return v === null ? c.cell_none : String(v)
}

function goDetail(id: number): void {
  void router.push(`/dev/api-records/${id}`)
}

// ---------- 卡片视图（设计稿 §7.1「API 数据记录」行：表格才是默认，卡片是同字段第二渲染器） ----------
function cardDesc(row: ApiDataRecordItem): string {
  if (row.status === 'ok') return fill(l.card_desc_ok, { time: fmtDateTime(row.created_at) })
  const first = (row.error_message ?? '').split('\n')[0]?.trim() ?? ''
  return first || fill(l.card_desc_err_fallback, { time: fmtDateTime(row.created_at) })
}

function cardTags(row: ApiDataRecordItem): CatalogTag[] {
  const out: CatalogTag[] = []
  if (row.record_id) out.push({ text: fill(l.card_tag_record, { id: row.record_id }), tone: 'info', mono: true })
  if (row.http_status !== null) out.push({ text: fill(l.card_tag_http, { v: String(row.http_status) }), mono: true })
  if (row.latency_ms !== null) out.push({ text: latencyText(row.latency_ms), mono: true })
  return out
}

onMounted(() => {
  void refresh()
  void listEndpoints()
    .then((out) => {
      endpoints.value = out.items
    })
    .catch(() => {
      endpoints.value = []
    })
})
</script>

<template>
  <CatalogShell
    :title="l.title"
    :desc="l.desc"
    :meta="meta"
    :tabs="tabs"
    :tab-counts="tabCounts"
    :filter-label="l.filter_label"
    :filter-options="filterOptions"
    :sort-options="sortOptions"
    :loading="firstPending || (loading && total === 0)"
    :loading-text="pg.loading"
    :error-text="shellError"
    :retry-text="pg.retry"
    :empty="loaded && items.length === 0"
    :empty-text="l.empty"
    :total="total"
    :sizes="sizes"
    v-model:tab="tab"
    v-model:filter="filter"
    v-model:sort="sort"
    v-model:view="view"
    v-model:page="page"
    v-model:size="size"
    @retry="refresh"
  >
    <!-- 卡片视图：与表格同一份 paged，切换不换数据 -->
    <template #cards>
      <CatalogCard
        v-for="row in paged"
        :key="row.id"
        :name="row.endpoint_name"
        :sub="fill(l.card_sub, { connector: row.connector_name, user: row.username })"
        :desc="cardDesc(row)"
        :icon-path="CAT_ICON.api"
        :icon-class="CAT_ICON_CLASS.api"
        :tags="cardTags(row)"
        :meta="[fill(l.card_meta, { id: String(row.id) })]"
        :status="statusOf(row).text"
        :status-tone="statusOf(row).tone"
        :detail-label="catalogTexts.detail"
        @open="goDetail(row.id)"
      />
    </template>

    <!-- 表格视图（默认）：8 列，CG12 口径——状态与 HTTP 两列都得留（error+200、NULL 都有实测行）；
         行内展开区撤除，整行可点进详情 -->
    <template #table>
      <div class="overflow-x-auto" :class="loading ? 'opacity-60' : ''">
        <table class="tbl w-full border-collapse text-[13px]">
          <thead>
            <tr class="bg-sidebar text-left text-[12px] text-ink-secondary">
              <th class="whitespace-nowrap px-3 py-2 font-medium">{{ l.col_time }}</th>
              <th class="px-3 py-2 font-medium">{{ l.col_endpoint }}</th>
              <th class="whitespace-nowrap px-3 py-2 font-medium">{{ l.col_connector }}</th>
              <th class="whitespace-nowrap px-3 py-2 font-medium">{{ l.col_user }}</th>
              <th class="whitespace-nowrap px-3 py-2 font-medium">{{ l.col_status }}</th>
              <th class="whitespace-nowrap px-3 py-2 font-medium" :title="l.col_record_id_note">{{ l.col_record_id }}</th>
              <th class="px-3 py-2 text-right font-medium" :title="l.col_http_note">{{ l.col_http }}</th>
              <th class="px-3 py-2 text-right font-medium">{{ l.col_latency }}</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="row in paged"
              :key="row.id"
              class="cursor-pointer border-t border-line transition-colors hover:bg-sidebar"
              @click="goDetail(row.id)"
            >
              <td class="whitespace-nowrap px-3 py-2 font-mono text-[12px] text-ink-secondary">{{ fmtDateTime(row.created_at) }}</td>
              <td class="max-w-[220px] truncate px-3 py-2 text-ink" :title="row.endpoint_name">{{ row.endpoint_name }}</td>
              <td class="whitespace-nowrap px-3 py-2 text-ink-secondary">{{ row.connector_name }}</td>
              <td class="whitespace-nowrap px-3 py-2 text-ink-secondary">{{ row.username }}</td>
              <td class="whitespace-nowrap px-3 py-2">
                <span class="cat-tag" :class="row.status === 'ok' ? 'bg-[#ecfdf3] text-[#12805c]' : 'bg-[#fef2f2] text-[#c0342b]'">
                  {{ statusOf(row).text }}
                </span>
              </td>
              <td
                class="whitespace-nowrap px-3 py-2 font-mono text-[12px]"
                :class="row.record_id ? 'font-medium text-primary' : 'text-ink-faint'"
              >
                {{ row.record_id ?? c.cell_none }}
              </td>
              <td class="whitespace-nowrap px-3 py-2 text-right font-mono text-[12px] text-ink-secondary">{{ httpText(row.http_status) }}</td>
              <td class="whitespace-nowrap px-3 py-2 text-right font-mono text-[12px] text-ink-secondary">{{ latencyText(row.latency_ms) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </template>
  </CatalogShell>
</template>
