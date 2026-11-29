<script setup lang="ts">
/**
 * 历史会话列表页（PRD 5.4，路由 /dev/history，D2-11 静态路由仅登录校验）。
 * 2026-10-16 流水页目录改版 模块3（设计稿 CG07）：换成 CatalogShell + CatalogCard +
 * **useCatalogServer**（服务端态机）——本模块 1417 条远超后端单页上限 le=100，
 * 原「客户端拿首页当全量」的滚动加载不能用了：搜索/排序/分页/页签计数全部走服务端，
 * 关键词防抖 300ms + 单飞令牌由 useCatalogServer 内置（事故 #47 口径）。
 *
 * 与上一批 10 个目录页唯一的结构差异：**本页不再读 chat.sessions**。那份 store state 同时被
 * ChatHome 左栏与侧栏消费，被本页的服务端分页污染会影响侧栏，所以列表数据由本页自持
 * （useCatalogServer 的 items），store 只在动作里顺带维护侧栏（见 onTogglePin 的分支注释）。
 *
 * 点卡片语义改动（设计稿 §8 第 2 条）：不再「点一下就丢弃当前上下文去续聊」，
 * 改为进整页只读回放 /dev/history/:id（HistoryDetailView），「继续对话」才切会话态。
 *
 * 页签口径（与 backend/app/api/v1/chat.py:161 list_sessions 的 source/pinned 参数、
 * app/services/session_service.py:184 的「置顶优先互斥」三桶严格同口径）：
 * 全部=不加过滤；置顶=pinned=true；我的对话=source=user&pinned=false；任务会话=source=task&pinned=false。
 * counts 由后端一次 GROUP BY 出（与列表同 WHERE、恒不含页签维度）→ 页签数字是全局真数而不是首页抽样，
 * 且点任一页签后其余页签的计数不会跟着缩（同 useCatalog 的「点了页签数字不消失」口径）。
 *
 * 文案全部来自 components/chat/texts.json 的 history 段（JSON 豁免硬编码扫描；
 * 任务来源徽标沿用既有 task.badge，错误文案沿用 chatErrorText）。
 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ApiError } from '../api/http'
import { exportSessionFile, listSessions, type SessionListFilters, type SessionOrder } from '../api/chat'
import CatalogCard, { type CatalogTag, type CatalogTone } from '../components/catalog/CatalogCard.vue'
import CatalogShell from '../components/catalog/CatalogShell.vue'
import RowMenu from '../components/common/RowMenu.vue'
import { CAT_ICON, CAT_ICON_CLASS, catalogTexts } from '../components/catalog/catalogShared'
import {
  useCatalogServer,
  type CatalogServerPage,
  type CatalogServerParams,
} from '../composables/useCatalogServer'
import { chatErrorText, useChatStore } from '../stores/chat'
import { useToast } from '../composables/useToast'
import { fmtDateTime } from '../utils/format'
import chatTexts from '../components/chat/texts.json'
import type { ChatSessionSummary } from '../types'
import type { RowMenuItem } from '../components/common/RowMenu.vue'

const h = chatTexts.history

const chat = useChatStore()
const router = useRouter()
const toast = useToast()

/** 会话气泡图标（catalogShared 无 chat 字形，共享件不动，这里给单 path） */
const CHAT_ICON = 'M21 12a8 8 0 0 1-8 8H7l-4 3v-6a8 8 0 1 1 18-5z'

/** 四档页签（后端 source/pinned 真过滤，映射见 fetchPage；key '' 恒为全部） */
const TABS = [
  { key: '', label: h.tab_all },
  { key: 'pinned', label: h.tab_pinned },
  { key: 'user', label: h.tab_user },
  { key: 'task', label: h.tab_task },
]

/** tab → 后端过滤参数（与 session_service 的 counts 三桶「置顶优先互斥」同口径） */
function tabToFilters(tab: string): Pick<SessionListFilters, 'source' | 'pinned'> {
  if (tab === 'pinned') return { pinned: true }
  if (tab === 'user') return { source: 'user', pinned: false }
  if (tab === 'task') return { source: 'task', pinned: false }
  return {}
}

async function fetchPage(p: CatalogServerParams): Promise<CatalogServerPage<ChatSessionSummary>> {
  const data = await listSessions(p.page, p.size, {
    q: p.q || undefined,
    order: p.sort as SessionOrder,
    ...tabToFilters(p.tab),
  })
  const c = data.counts
  // 页签计数恒取后端 counts（同 WHERE、不含页签维度）；'' 桶=三桶相加，
  // 不能用 data.total——那是页签过滤后的数，会让「全部」页签的数字跟着页签缩水
  const counts: Record<string, number> = c
    ? { '': c.pinned + c.user + c.task, pinned: c.pinned, user: c.user, task: c.task }
    : { '': data.total }
  return { items: data.items, total: data.total, counts }
}

const cat = useCatalogServer<ChatSessionSummary>({
  fetch: fetchPage,
  tabs: TABS,
  sortOptions: [
    { value: 'updated_desc', label: h.sort_updated_desc },
    { value: 'updated_asc', label: h.sort_updated_asc },
    { value: 'created_desc', label: h.sort_created_desc },
    { value: 'created_asc', label: h.sort_created_asc },
  ],
  defaultSort: 'updated_desc',
  defaultView: 'card',
  defaultSize: 20,
  sizes: [20, 48, 100],
  storageKey: 'history',
})

const { keyword, tab, sort, view, page, size, sizes, items, total, tabCounts, loading, loaded, errorCode } = cat

// ---------- 行内/卡内操作态（同改版前：一次只有一个） ----------
const editingId = ref<number | null>(null)
const editingTitle = ref('')
const renaming = ref(false)
const confirmingId = ref<number | null>(null)
const deleting = ref(false)
const exporting = ref(false)
const pinningId = ref<number | null>(null)

function fail(e: unknown): void {
  toast.show(chatErrorText(e instanceof ApiError ? e.code : -1), 'error')
}

// ---------- 展示辅助 ----------
/** 相对时间（7 天内出「n 分钟前/小时前/天前」，更早回落日期；单位文案见 texts.json） */
function relativeTime(iso: string): string {
  const ts = new Date(iso).getTime()
  if (Number.isNaN(ts)) return ''
  const diff = Date.now() - ts
  if (diff < 60_000) return h.rel_now
  if (diff < 3_600_000) return h.rel_minutes.replace('{n}', String(Math.floor(diff / 60_000)))
  if (diff < 86_400_000) return h.rel_hours.replace('{n}', String(Math.floor(diff / 3_600_000)))
  if (diff < 7 * 86_400_000) return h.rel_days.replace('{n}', String(Math.floor(diff / 86_400_000)))
  return fmtDateTime(iso).slice(0, 10)
}

function dateOf(iso: string): string {
  return fmtDateTime(iso).slice(0, 10)
}

function isTask(s: ChatSessionSummary): boolean {
  return s.source === 'task'
}

/** 副标=智能体 · 消息数（1417 条里同名标题大量存在，这两项是主要区分位） */
function cardSub(s: ChatSessionSummary): string {
  return h.card_sub.replace('{agent}', s.agent_name).replace('{n}', String(s.message_count))
}

/** 标签=未回复（质量信号）/ 相对时间 / 任务来源徽标（仅与置顶同时出现时占标签位）/ #id（唯一可辨项） */
function cardTags(s: ChatSessionSummary): CatalogTag[] {
  const tags: CatalogTag[] = []
  if (s.message_count === 1) tags.push({ text: h.tag_unreplied, tone: 'warn' })
  const rel = relativeTime(s.updated_at)
  if (rel) tags.push({ text: rel, tone: 'info' })
  if (s.is_pinned && isTask(s)) tags.push({ text: chatTexts.task.badge, tone: 'skill' })
  tags.push({ text: h.tag_id.replace('{id}', String(s.id)), mono: true })
  return tags
}

/** 尾行=创建时间；任务来源的会话创建时间无业务意义，改显来源 */
function cardMeta(s: ChatSessionSummary): string[] {
  return [isTask(s) ? h.card_from_task : h.card_created.replace('{date}', dateOf(s.created_at))]
}

/** 右上徽：置顶优先，其次任务来源徽标（同名标题多，状态位只放一个，来源不挤占标签行） */
function cardStatus(s: ChatSessionSummary): { text: string; tone: CatalogTone } {
  if (s.is_pinned) return { text: h.tag_pinned, tone: 'ink' }
  if (isTask(s)) return { text: chatTexts.task.badge, tone: 'skill' }
  return { text: '', tone: 'muted' }
}

function cardMenu(s: ChatSessionSummary): RowMenuItem[] {
  return [
    { key: 'pin', label: s.is_pinned ? h.menu_unpin : h.menu_pin, disabled: pinningId.value !== null },
    { key: 'rename', label: h.menu_rename },
    { key: 'export', label: h.menu_export, disabled: exporting.value },
    { key: 'delete', label: h.menu_delete, danger: true },
  ]
}

// ---------- 动作 ----------
/** 点卡片/点表格行 → 整页只读回放（改版前这里是「直接续聊」，会丢弃当前生成中的会话） */
function openDetail(s: ChatSessionSummary): void {
  editingId.value = null
  confirmingId.value = null
  // 消息数随跳转带上：GET /chat/sessions/{id}（SessionOut）不含 message_count，
  // 详情页不为一个数字再发请求；直链进入时该项自然缺省（见 HistoryDetailView 注释）
  void router.push(`/dev/history/${s.id}`)
}

function onCardMenu(key: string, s: ChatSessionSummary): void {
  if (key === 'pin') void onTogglePin(s)
  else if (key === 'rename') startRename(s)
  else if (key === 'export') void onExport(s)
  else if (key === 'delete') askDelete(s)
}

/**
 * 置顶/取消：store.togglePin(id, next) 一律按给定目标态发请求（2026-10-16 修掉了
 * 「侧栏找不到该行就静默 return」——本页是服务端分页，第 2 页之后的会话不在侧栏 state 里），
 * 侧栏那 20 条若含同一会话会被顺带重排；动作后 refresh() 重取本页（计数与顺序都可能变）。
 */
async function onTogglePin(s: ChatSessionSummary): Promise<void> {
  if (pinningId.value !== null) return
  pinningId.value = s.id
  try {
    await chat.togglePin(s.id, !s.is_pinned)
    await cat.refresh()
  } catch (e) {
    fail(e)
  } finally {
    pinningId.value = null
  }
}

function startRename(s: ChatSessionSummary): void {
  confirmingId.value = null
  editingId.value = s.id
  editingTitle.value = s.title
}

function cancelRename(): void {
  editingId.value = null
  editingTitle.value = ''
}

async function confirmRename(s: ChatSessionSummary): Promise<void> {
  const title = editingTitle.value.trim()
  if (renaming.value) return
  if (title.length === 0) {
    toast.show(h.rename_empty, 'error')
    return
  }
  if (title === s.title) {
    cancelRename()
    return
  }
  renaming.value = true
  try {
    await chat.renameSession(s.id, title)
    cancelRename()
    await cat.refresh()
  } catch (e) {
    fail(e)
  } finally {
    renaming.value = false
  }
}

function onRenameKeydown(e: KeyboardEvent, s: ChatSessionSummary): void {
  if (e.key === 'Enter') {
    e.preventDefault()
    void confirmRename(s)
  } else if (e.key === 'Escape') {
    cancelRename()
  }
}

/** 导出 JSON（2026-09-11）：文件下载走非信封响应，同一时刻只允许一个导出 */
async function onExport(s: ChatSessionSummary): Promise<void> {
  if (exporting.value) return
  exporting.value = true
  try {
    await exportSessionFile(s.id)
    toast.show(h.export_done, 'success')
  } catch (e) {
    fail(e)
  } finally {
    exporting.value = false
  }
}

function askDelete(s: ChatSessionSummary): void {
  editingId.value = null
  confirmingId.value = s.id
}

async function confirmDelete(s: ChatSessionSummary): Promise<void> {
  if (deleting.value) return
  deleting.value = true
  try {
    await chat.removeSession(s.id)
    confirmingId.value = null
    toast.show(h.delete_done, 'success')
    await cat.refresh()
  } catch (e) {
    fail(e)
  } finally {
    deleting.value = false
  }
}

function goBack(): void {
  void router.push('/chat')
}

// ---------- 外壳派生态 ----------
/** 计数行走 filtered total（页签/关键词生效后的当前口径）；三档分布已由页签自己带计数 */
const meta = computed(() => (loaded.value ? h.meta_total.replace('{total}', String(total.value)) : ''))

const errorText = computed(() => (errorCode.value === null ? '' : chatErrorText(errorCode.value)))
/** 空态分两种：无任何条件（真没会话，给引导语）vs 被关键词/页签筛空（给「换个条件」） */
const emptyText = computed(() =>
  keyword.value.trim() !== '' || tab.value !== '' ? h.empty_filtered : h.empty_all,
)

/** 首屏仅 1 个请求：本页自己取数，不再调 chat.fetchSessions（侧栏 state 不受污染） */
onMounted(() => {
  void cat.refresh()
})
</script>

<template>
  <div class="flex flex-1 flex-col overflow-hidden">
    <CatalogShell
      :title="h.title"
      :desc="h.desc"
      :meta="meta"
      :search-placeholder="h.search_placeholder"
      :tabs="TABS"
      :tab-counts="tabCounts"
      :sort-options="cat.sortOptions"
      :loading="loading"
      :loading-text="h.loading"
      :error-text="errorText"
      :retry-text="h.retry"
      :empty="items.length === 0"
      :empty-text="emptyText"
      :total="total"
      :sizes="sizes"
      v-model:keyword="keyword"
      v-model:tab="tab"
      v-model:sort="sort"
      v-model:view="view"
      v-model:page="page"
      v-model:size="size"
      @retry="cat.refresh()"
    >
      <template #back>
        <button
          type="button"
          class="flex h-8 w-8 shrink-0 items-center justify-center rounded-full border border-line text-ink-secondary transition-colors hover:border-primary hover:text-primary"
          :title="h.back_title"
          @click="goBack"
        >
          <svg viewBox="0 0 24 24" class="h-4 w-4" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M19 12H5M12 19l-7-7 7-7" /></svg>
        </button>
      </template>

      <!-- 卡片墙（默认视图，CG07 六槽）：名称=标题 / 副标=智能体·消息数 / 描述=最后一条摘要 /
           标签=未回复·相对时间·#id / 尾行=创建时间或来源 / 右上=置顶·任务来源徽标；动作全收进 ··· -->
      <template #cards>
        <CatalogCard
          v-for="s in items"
          :key="s.id"
          :name="s.title"
          :sub="cardSub(s)"
          :desc="s.last_message_preview"
          :icon-path="isTask(s) ? CAT_ICON.task : CHAT_ICON"
          :icon-class="isTask(s) ? CAT_ICON_CLASS.skill : undefined"
          :tags="cardTags(s)"
          :meta="cardMeta(s)"
          :status="cardStatus(s).text"
          :status-tone="cardStatus(s).tone"
          :menu="cardMenu(s)"
          :detail-label="catalogTexts.detail"
          @open="openDetail(s)"
          @menu="(k: string) => onCardMenu(k, s)"
        >
          <!-- 卡下 #foot：inline 重命名（入口从 hover 按钮改菜单项，Enter/Esc 沿用现网）
               + 删除二次确认（文案沿用现网「删除后不可恢复」；禁 window.confirm） -->
          <template #foot>
            <div v-if="editingId === s.id" class="mt-1 flex items-center gap-2" @click.stop>
              <input
                v-model="editingTitle"
                type="text"
                maxlength="200"
                :placeholder="h.rename_placeholder"
                class="w-full rounded-control border border-primary px-2 py-1 text-[13px] text-ink outline-none ring-2 ring-primary/20"
                @keydown="onRenameKeydown($event, s)"
              />
              <button
                type="button"
                class="shrink-0 rounded-control bg-primary px-2.5 py-1 text-[12px] font-medium text-white hover:bg-primary-hover disabled:opacity-60"
                :disabled="renaming"
                @click="confirmRename(s)"
              >
                {{ h.rename_save }}
              </button>
              <button
                type="button"
                class="shrink-0 rounded-control border border-line bg-white px-2.5 py-1 text-[12px] text-ink-secondary hover:bg-sidebar"
                @click="cancelRename"
              >
                {{ h.rename_cancel }}
              </button>
            </div>
            <div v-else-if="confirmingId === s.id" class="cat-confirm mt-1" @click.stop>
              <span class="flex-1">{{ h.delete_confirm }}</span>
              <button
                type="button"
                class="rounded-control bg-[#c0342b] px-3 py-1 text-[12px] font-medium text-white hover:bg-[#c0342b] disabled:opacity-60"
                :disabled="deleting"
                @click="confirmDelete(s)"
              >
                {{ h.delete_yes }}
              </button>
              <button
                type="button"
                class="rounded-control border border-line bg-white px-3 py-1 text-[12px] text-ink-secondary hover:bg-sidebar"
                @click="confirmingId = null"
              >
                {{ h.delete_no }}
              </button>
            </div>
          </template>
        </CatalogCard>
      </template>

      <!-- 表格视图：同一份服务端数据换渲染器（零额外请求） -->
      <template #table>
        <table class="tbl w-full border-collapse text-[13px]">
          <thead>
            <tr class="border-b border-line text-left text-[12px] text-ink-faint">
              <th class="px-3 py-2 font-medium">{{ h.col_title }}</th>
              <th class="w-40 px-3 py-2 font-medium">{{ h.col_agent }}</th>
              <th class="w-20 px-3 py-2 text-right font-medium">{{ h.col_messages }}</th>
              <th class="w-24 px-3 py-2 font-medium">{{ h.col_source }}</th>
              <th class="w-40 px-3 py-2 font-medium">{{ h.col_updated }}</th>
              <th class="w-12 px-3 py-2 font-medium">{{ h.col_actions }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="s in items" :key="s.id" class="border-b border-line align-top">
              <td class="max-w-[420px] px-3 py-2.5">
                <button type="button" class="truncate text-left font-medium text-ink hover:text-primary" @click="openDetail(s)">
                  {{ s.title }}
                </button>
                <div class="mt-0.5 flex flex-wrap items-center gap-1">
                  <span v-if="s.is_pinned" class="cat-tag bg-ink text-white">{{ h.tag_pinned }}</span>
                  <span v-if="s.message_count === 1" class="cat-tag bg-[#fffaeb] text-[#b25e09]">{{ h.tag_unreplied }}</span>
                  <span v-if="isTask(s)" class="cat-tag bg-[#f7f0fd] text-[#6b3fd4]">{{ chatTexts.task.badge }}</span>
                  <span class="cat-tag font-mono bg-sidebar text-ink-secondary">{{ h.tag_id.replace('{id}', String(s.id)) }}</span>
                </div>
              </td>
              <td class="px-3 py-2.5 text-ink-secondary">{{ s.agent_name }}</td>
              <td class="px-3 py-2.5 text-right font-mono text-ink-secondary">{{ s.message_count }}</td>
              <td class="px-3 py-2.5 text-[12px] text-ink-faint">{{ isTask(s) ? h.source_task : h.source_user }}</td>
              <td class="px-3 py-2.5 text-[12px] text-ink-faint">
                {{ fmtDateTime(s.updated_at) }}
                <div class="mt-0.5">{{ relativeTime(s.updated_at) }}</div>
              </td>
              <td class="px-3 py-2.5">
                <span class="inline-flex"><RowMenu :items="cardMenu(s)" @select="(k: string) => onCardMenu(k, s)" /></span>
              </td>
            </tr>
          </tbody>
        </table>
      </template>
    </CatalogShell>
  </div>
</template>
