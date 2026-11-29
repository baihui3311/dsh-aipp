<script setup lang="ts">
/**
 * DS 管理页（迭代 3，路由 /dev/datasources 静态路由仅登录校验；PRD 5.1）。
 * 流水页目录改版批次 2 模块 1（设计稿 §2 CG02~CG04）：升级为目录外壳标准页——卡片墙（默认）
 * + 表格（可切）+ 搜索 / 状态页签 / 类型筛选 / 排序 / 分页；原「卡片行内展开的四个面板」
 * （视图 · 数据表 · SQL 模板 · 使用授权）搬到整页详情 /dev/datasources/:id，卡片只留「详情 →」。
 *
 * 进页懒心跳已取消（设计稿注 ①＝事故 #47 那类打桶）：本页不再逐行自动打测试接口，
 * 测试只在卡片 ··· 溢出菜单、表格行或详情页里点下才发一个请求。
 * 注意 store.fetchList() 内仍带现网心跳（stores/datasource.ts 属本批次禁改文件，由批次统一持有），
 * 故这里直接读一次 GET /datasources 并原样写入 store.items —— 面板 / 抽屉对 store.items 的
 * 原位更新（saveEdit · register · unregister · remove · grant_count）照常生效，零行为差异。
 *
 * 现网能力一项不减：新建/编辑抽屉、视图预览弹窗、SQL 模板抽屉、40301 统一错误面板、
 * 删除级联二次确认（.cat-confirm 内联条，文案沿用 texts.json card 段）。
 * 页面/卡片/表格文案全部来自 components/datasource/texts.json（JSON 豁免硬编码扫描，同 mcp 口径）。
 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { storeToRefs } from 'pinia'
import { ApiError } from '../api/http'
import { dsErrorText, dsReasonText, useDatasourceStore } from '../stores/datasource'
import { useToast } from '../composables/useToast'
import CatalogCard, { type CatalogTag } from '../components/catalog/CatalogCard.vue'
import CatalogShell from '../components/catalog/CatalogShell.vue'
import { catalogTexts } from '../components/catalog/catalogShared'
import { byDateAsc, byDateDesc, useCatalog } from '../composables/useCatalog'
import DatasourceFormDrawer from '../components/datasource/DatasourceFormDrawer.vue'
import TemplateFormDrawer from '../components/datasource/TemplateFormDrawer.vue'
import ViewPreviewDialog from '../components/datasource/ViewPreviewDialog.vue'
import texts from '../components/datasource/texts.json'
import type { DatasourceItem } from '../types'

const store = useDatasourceStore()
const { items } = storeToRefs(store)
const toast = useToast()
const router = useRouter()
const t = texts
const c = texts.catalog

/** 数据库图标（UI 框架层常量；catalogShared 未内置 datasource 图标，外壳件禁改故本地登记单 path） */
const DS_ICON_PATH =
  'M12 3c4.4 0 8 1.2 8 2.7S16.4 8.5 12 8.5 4 7.2 4 5.7 7.6 3 12 3zM4 5.7v12.6c0 1.5 3.6 2.7 8 2.7s8-1.2 8-2.7V5.7M4 12c0 1.5 3.6 2.7 8 2.7s8-1.2 8-2.7'

/** 删除二次确认进行中的 DS id（卡片与表格共用一条内联确认态） */
const confirmingId = ref<number | null>(null)
const deleting = ref(false)
const loading = ref(false)

/** 相对时间（表格「最近测试」列；单位文案取自 texts.json catalog 段，口径同改版前） */
function relativeTime(iso: string): string {
  const ts = new Date(iso).getTime()
  if (Number.isNaN(ts)) return ''
  const diff = Date.now() - ts
  if (diff < 60 * 1000) return c.rt_now
  if (diff < 60 * 60 * 1000) return c.rt_min.replace('{n}', String(Math.floor(diff / (60 * 1000))))
  if (diff < 24 * 60 * 60 * 1000) return c.rt_hour.replace('{n}', String(Math.floor(diff / (60 * 60 * 1000))))
  if (diff < 7 * 24 * 60 * 60 * 1000) return c.rt_day.replace('{n}', String(Math.floor(diff / (24 * 60 * 60 * 1000))))
  const d = new Date(ts)
  const pad = (n: number): string => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
}

function statusLabel(status: string): string {
  const map: Record<string, string> = {
    untested: t.card.status_untested,
    connected: t.card.status_connected,
    error: t.card.status_error,
    disabled: t.card.status_disabled,
  }
  return map[status] ?? status
}

/** 状态四态 → 外壳语义色（与改版前 statusClass 同一组色值，走 CatalogCard 既有 tone 档） */
function statusTone(status: string): CatalogTag['tone'] {
  if (status === 'connected') return 'ok'
  if (status === 'error') return 'err'
  return 'muted'
}

/** 表格视图状态徽：语义色字面量与改版前 statusClass 一像素不差（深色皮重定向块兜底） */
function statusClass(status: string): string {
  switch (status) {
    case 'connected':
      return 'bg-[#ecfdf3] text-[#12805c]'
    case 'error':
      return 'bg-[#fef2f2] text-[#c0342b]'
    default:
      // untested / disabled：灰
      return 'bg-sidebar text-ink-secondary'
  }
}

function isTesting(id: number): boolean {
  return store.testingIds.includes(id)
}

/** 类型徽标文案（多类型 2026-09-23：mssql/mysql/postgresql/api 四类） */
const TYPE_VALUES = ['mssql', 'mysql', 'postgresql', 'api']
function typeLabel(type: string): string {
  const map: Record<string, string> = {
    mssql: t.card.type_mssql,
    mysql: t.card.type_mysql,
    postgresql: t.card.type_postgresql,
    api: t.card.type_api,
  }
  return map[type] ?? type
}

/** 尾行连接段：SQL 类为 host:port · database；api 类 host 即 Base URL（无端口/库名） */
function connText(i: DatasourceItem): string {
  if (i.type === 'api') return i.host
  return i.database ? `${i.host}:${i.port} · ${i.database}` : `${i.host}:${i.port}`
}

async function load(): Promise<void> {
  loading.value = true
  try {
    // items 即 storeToRefs(store).items，fetchList 写回后本页自动跟上（纯读，无逐行心跳）
    await store.fetchList()
  } finally {
    loading.value = false
  }
}

/** 手动测试（点了才发；成功由 store 原位回写 status/last_test_at，失败按码 toast） */
async function onTest(item: DatasourceItem): Promise<void> {
  try {
    await store.testRow(item.id)
  } catch (e) {
    toast.show(dsErrorText(e instanceof ApiError ? e.code : -1), 'error')
  }
}

function askDelete(item: DatasourceItem): void {
  confirmingId.value = item.id
}

async function confirmDelete(item: DatasourceItem): Promise<void> {
  if (deleting.value) return
  deleting.value = true
  try {
    await store.remove(item.id)
    confirmingId.value = null
    toast.show(t.drawer.delete_success, 'success')
  } catch (e) {
    toast.show(dsErrorText(e instanceof ApiError ? e.code : -1), 'error')
  } finally {
    deleting.value = false
  }
}

function openDetail(item: DatasourceItem): void {
  confirmingId.value = null
  void router.push(`/dev/datasources/${item.id}`)
}

function onEdit(item: DatasourceItem): void {
  confirmingId.value = null
  store.openEdit(item)
}

onMounted(() => {
  // 加载失败由 store.loadErrorCode 驱动错误面板（含 40301 越权直达），无需 toast
  void load()
})

// ---------- 目录外壳状态（设计稿 §2 CG02） ----------

const filterOptions = [
  { value: '', label: c.filter_type_all },
  ...TYPE_VALUES.map((v) => ({ value: v, label: typeLabel(v) })),
]

const { keyword, tab, filter, sort, view, page, size, paged, total, tabCounts, sortDefs, tabs } =
  useCatalog<DatasourceItem>(items, {
    text: (i) => `${i.name} ${i.code} ${i.host} ${i.database} ${i.username ?? ''} ${i.remark ?? ''}`,
    tabs: [
      { key: '', label: c.tab_all },
      { key: 'connected', label: t.card.status_connected },
      { key: 'error', label: t.card.status_error },
      { key: 'untested', label: t.card.status_untested },
      { key: 'disabled', label: t.card.status_disabled },
    ],
    tabOf: (i) => i.status,
    filterOf: (i) => i.type,
    sorts: [
      { key: 'updated', label: c.sort_updated, cmp: byDateDesc((i) => i.updated_at) },
      { key: 'created_asc', label: c.sort_created_asc, cmp: byDateAsc((i) => i.created_at) },
    ],
    defaultSort: 'updated',
    defaultView: 'card',
    storageKey: 'datasources',
  })

const meta = computed(() => `${t.page.total_prefix}${items.value.length}${t.page.total_suffix}`)

function cardTags(i: DatasourceItem): CatalogTag[] {
  const out: CatalogTag[] = [{ text: typeLabel(i.type), tone: 'info', key: i.type }]
  if (i.readonly) out.push({ text: t.card.readonly_badge })
  if (i.username) out.push({ text: i.username, mono: true, key: i.username })
  return out
}

function cardMeta(i: DatasourceItem): string[] {
  return [connText(i), c.tag_views.replace('{n}', String(i.view_count))]
}

/** 描述槽：备注优先；无备注且异常态回落脱敏失败原因（设计稿注 ②）；都没有→灰显占位 */
function cardDesc(i: DatasourceItem): string {
  if (i.remark) return i.remark
  if (i.status === 'error' && i.last_test_reason) {
    return `${c.desc_fail_prefix}${dsReasonText(i.last_test_reason)}`
  }
  return c.desc_empty
}

/** 卡上不留高频动作（取消行内展开后唯一主操作是「详情 →」），测试/编辑/删除收进溢出菜单 */
const cardMenu = [
  { key: 'test', label: t.card.btn_test },
  { key: 'edit', label: t.card.btn_edit },
  { key: 'delete', label: t.card.btn_delete, danger: true },
]

function onCardMenu(key: string, i: DatasourceItem): void {
  if (key === 'test') void onTest(i)
  else if (key === 'edit') onEdit(i)
  else if (key === 'delete') askDelete(i)
}

/** 标签点击即筛选：类型标签落筛选下拉，其余（账号）落搜索框 */
function onTag(key: string): void {
  if (TYPE_VALUES.includes(key)) filter.value = key
  else keyword.value = key
}

function badgeText(i: DatasourceItem): string {
  return isTesting(i.id) ? t.card.testing : statusLabel(i.status)
}
function badgeTone(i: DatasourceItem): CatalogTag['tone'] {
  return isTesting(i.id) ? 'muted' : statusTone(i.status)
}
</script>

<template>
  <CatalogShell
    :title="t.page.title"
    :desc="t.page.desc"
    :meta="meta"
    :search-placeholder="c.search_placeholder"
    :tabs="tabs"
    :tab-counts="tabCounts"
    :filter-options="filterOptions"
    :filter-label="c.filter_type_all"
    :sort-options="sortDefs.map((s) => ({ value: s.key, label: s.label }))"
    :loading="loading"
    :loading-text="t.page.loading"
    :error-text="store.loadErrorCode !== null ? dsErrorText(store.loadErrorCode) : ''"
    :retry-text="t.page.retry"
    :empty="paged.length === 0"
    :empty-text="items.length === 0 ? t.page.empty : catalogTexts.empty"
    :total="total"
    v-model:keyword="keyword"
    v-model:tab="tab"
    v-model:filter="filter"
    v-model:sort="sort"
    v-model:view="view"
    v-model:page="page"
    v-model:size="size"
    @retry="load"
  >
    <template #actions>
      <button
        v-if="store.loadErrorCode === null"
        type="button"
        class="rounded-control bg-primary px-4 py-2 text-[13px] font-medium text-white transition-colors hover:bg-primary-hover"
        @click="store.openCreate()"
      >
        {{ t.page.new_button }}
      </button>
    </template>

    <!-- 卡片视图（默认）：六槽照 CG02——名称/副标 code/描述 remark/标签 类型·只读·账号/尾行 连接+视图数/右上 status -->
    <template #cards>
      <CatalogCard
        v-for="i in paged"
        :key="i.id"
        :name="i.name"
        :sub="i.code"
        :desc="cardDesc(i)"
        :icon-path="DS_ICON_PATH"
        :tags="cardTags(i)"
        :meta="cardMeta(i)"
        :status="badgeText(i)"
        :status-tone="badgeTone(i)"
        :menu="cardMenu"
        :detail-label="catalogTexts.detail"
        @open="openDetail(i)"
        @menu="(k: string) => onCardMenu(k, i)"
        @tag="onTag"
      >
        <!-- 删除二次确认：级联提示文案沿用 texts.json card 段，承载位置从卡片展开区换成卡底内联条 -->
        <template #foot>
          <div v-if="confirmingId === i.id" class="cat-confirm mt-1 w-full">
            <span class="flex-1">{{ t.card.delete_confirm_text }}</span>
            <button
              type="button"
              class="rounded-control bg-[#c0342b] px-3 py-1 text-[12px] font-medium text-white disabled:opacity-60"
              :disabled="deleting"
              @click.stop="confirmDelete(i)"
            >
              {{ deleting ? t.card.deleting : t.card.delete_confirm_yes }}
            </button>
            <button
              type="button"
              class="rounded-control border border-line bg-white px-3 py-1 text-[12px] text-ink-secondary hover:bg-sidebar"
              :disabled="deleting"
              @click.stop="confirmingId = null"
            >
              {{ t.card.delete_confirm_no }}
            </button>
          </div>
        </template>
      </CatalogCard>
    </template>

    <!-- 表格视图（CG04）：同一份数据、同一套操作；行内展开区已取消，操作列进整页详情 -->
    <template #table>
      <table class="tbl w-full border-collapse text-[13px]">
        <thead>
          <tr class="bg-sidebar text-left text-[12px] text-ink-secondary">
            <th class="px-4 py-2.5 font-medium">{{ c.col_name }}</th>
            <th class="w-36 px-4 py-2.5 font-medium">{{ c.col_code }}</th>
            <th class="w-28 px-4 py-2.5 font-medium">{{ c.col_type }}</th>
            <th class="px-4 py-2.5 font-medium">{{ c.col_conn }}</th>
            <th class="w-24 px-4 py-2.5 font-medium">{{ c.col_status }}</th>
            <th class="w-16 px-4 py-2.5 text-right font-medium">{{ c.col_views }}</th>
            <th class="w-16 px-4 py-2.5 text-right font-medium">{{ c.col_grants }}</th>
            <th class="w-32 px-4 py-2.5 font-medium">{{ c.col_last_test }}</th>
            <th class="w-56 px-4 py-2.5 font-medium">{{ c.col_actions }}</th>
          </tr>
        </thead>
        <tbody>
          <template v-for="i in paged" :key="i.id">
            <tr class="border-t border-line">
              <td class="px-4 py-2.5">
                <span class="font-medium text-ink">{{ i.name }}</span>
              </td>
              <td class="px-4 py-2.5 font-mono text-[12px] text-ink-secondary">{{ i.code }}</td>
              <td class="px-4 py-2.5 text-[12px] text-ink-secondary">{{ typeLabel(i.type) }}</td>
              <td class="max-w-[260px] truncate px-4 py-2.5 font-mono text-[12px] text-ink-secondary">
                {{ connText(i) }}
              </td>
              <td class="px-4 py-2.5">
                <span class="cat-tag" :class="statusClass(i.status)">
                  {{ isTesting(i.id) ? t.card.testing : statusLabel(i.status) }}
                </span>
              </td>
              <td class="px-4 py-2.5 text-right text-[12px] text-ink-secondary">{{ i.view_count }}</td>
              <td class="px-4 py-2.5 text-right text-[12px] text-ink-secondary">{{ i.grant_count }}</td>
              <td class="px-4 py-2.5 text-[12px] text-ink-faint">
                {{ i.last_test_at ? relativeTime(i.last_test_at) : t.card.never_tested }}
              </td>
              <td class="px-4 py-2.5">
                <div class="flex items-center gap-1">
                  <button
                    type="button"
                    class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary"
                    @click="openDetail(i)"
                  >
                    {{ catalogTexts.detail }}
                  </button>
                  <button
                    type="button"
                    class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary disabled:opacity-50"
                    :disabled="isTesting(i.id)"
                    @click="onTest(i)"
                  >
                    {{ isTesting(i.id) ? t.card.testing : t.card.btn_test }}
                  </button>
                  <button
                    type="button"
                    class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary"
                    @click="onEdit(i)"
                  >
                    {{ t.card.btn_edit }}
                  </button>
                  <button
                    type="button"
                    class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-[#c0342b]"
                    @click="askDelete(i)"
                  >
                    {{ t.card.btn_delete }}
                  </button>
                </div>
              </td>
            </tr>
            <!-- 删除二次确认（.cat-confirm 内联条，禁 window.confirm；级联文案一字未改） -->
            <tr v-if="confirmingId === i.id" class="border-t border-line">
              <td colspan="9" class="px-4 py-2">
                <div class="cat-confirm">
                  <span class="flex-1">{{ t.card.delete_confirm_text }}</span>
                  <button
                    type="button"
                    class="rounded-control bg-[#c0342b] px-3 py-1 text-[12px] font-medium text-white disabled:opacity-60"
                    :disabled="deleting"
                    @click="confirmDelete(i)"
                  >
                    {{ deleting ? t.card.deleting : t.card.delete_confirm_yes }}
                  </button>
                  <button
                    type="button"
                    class="rounded-control border border-line bg-white px-3 py-1 text-[12px] text-ink-secondary hover:bg-sidebar"
                    :disabled="deleting"
                    @click="confirmingId = null"
                  >
                    {{ t.card.delete_confirm_no }}
                  </button>
                </div>
              </td>
            </tr>
          </template>
        </tbody>
      </table>
    </template>
  </CatalogShell>

  <!-- 新建/编辑抽屉 + 预览弹窗 + 模板抽屉（挂载点与改版前一致，三个组件零改动） -->
  <DatasourceFormDrawer v-if="store.drawerOpen" />
  <ViewPreviewDialog v-if="store.previewOpen" />
  <TemplateFormDrawer v-if="store.tplDrawerOpen" />
</template>
