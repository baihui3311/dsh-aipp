<script setup lang="ts">
/**
 * 网页小程序管理页（迭代 11，路由 /dev/webapps 静态路由仅登录校验）。
 * 2026-10-16 能力目录改版（设计稿 §6-1）：CatalogShell + CatalogCard 卡片墙（默认）+
 * 表格（可切，同一份数据）+ 搜索/状态页签/来源智能体下拉/排序/客户端分页，
 * 整页只读详情见 WebAppDetailView（/dev/webapps/:id）。
 * 卡片带真实缩略图：复用对话首页已验证的 iframe srcdoc + 1920×1080 定宽缩放机制
 * （ChatHome.vue:53-110），IntersectionObserver 只喂可视区、同时存活 iframe 上限 6，
 * 超出按「距视口中心远近」驱逐最远的（不是先进先出，避免滚动时反复重挂）。
 * 原能力一项不减：打开 / 复制链接 / 重命名（内联）/ 删除（内联二次确认，文案不变）/
 * 40301 越权直达错误面板；重命名与删除按改版口径收进 ··· 菜单。
 * 列表改为一次拉全量（后端 size 上限 100，超出翻页补齐）——外壳的页签计数与排序都在
 * 客户端算，服务端分页会让「点了页签数字消失」。
 * 文案全部来自 components/webapp/texts.json（JSON 豁免硬编码扫描）。
 */
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ApiError } from '../api/http'
import { deleteWebapp, getWebapp, listWebapps, updateWebapp } from '../api/webapp'
import CatalogCard, { type CatalogTag } from '../components/catalog/CatalogCard.vue'
import CatalogShell from '../components/catalog/CatalogShell.vue'
import { catalogTexts } from '../components/catalog/catalogShared'
import { useCatalog, byNameAsc } from '../composables/useCatalog'
import { useToast } from '../composables/useToast'
import { fmtDateTime } from '../utils/format'
import texts from '../components/webapp/texts.json'
import type { WebAppItem } from '../types'

const router = useRouter()
const toast = useToast()
const t = texts
const c = t.catalog
const pg = t.page

/** 后端 GET /webapps 的 size 上限（webapps.py le=100）；补齐页数上限（防御 100×N 量级失控） */
const LIST_SIZE = 100
const LIST_MAX_PAGES = 10

const items = ref<WebAppItem[]>([])
const loading = ref(false)
const loadErrorCode = ref<number | null>(null)

/** 内联重命名态（同一时刻至多一张卡） */
const renamingId = ref<number | null>(null)
const renameDraft = ref('')
/** 二次确认删除态 / 操作进行中的行 id */
const confirmingDeleteId = ref<number | null>(null)
const actingId = ref<number | null>(null)
/** 卸载标记：计数预取与缩略图挂载都是异步的，卸载后不得再写回 */
let disposed = false

const ERROR_TEXTS = t.errors as Record<string, string>
function errorText(code: number): string {
  return ERROR_TEXTS[String(code)] ?? t.errors.fallback
}

async function fetchList(): Promise<void> {
  loading.value = true
  loadErrorCode.value = null
  try {
    const first = await listWebapps({ page: 1, size: LIST_SIZE })
    const all = first.items.slice()
    // 全量在前端才有「页签计数 + 排序 + 视图切换不换数据」；超过一页时把余下页补齐
    for (let next = 2; all.length < first.total && next <= LIST_MAX_PAGES; next += 1) {
      const more = await listWebapps({ page: next, size: LIST_SIZE })
      if (more.items.length === 0) break
      all.push(...more.items)
    }
    items.value = all
  } catch (e) {
    loadErrorCode.value = e instanceof ApiError ? e.code : -1
  } finally {
    loading.value = false
  }
}

// ---------- 数据表计数（卡片标签 / 「有数据表」页签的唯一依据） ----------
/** 直接读 GET /webapps 行的 data_file_count（服务端一次 GROUP BY 出整页）。
 *  改版前这里逐条问 GET /webapps/{id}/latest 补计数，一页 12 卡就是 12 次额外请求。 */
function tablesOf(item: WebAppItem): number | null {
  return item.data_file_count ?? null
}

// ---------- 缩略图（懒加载 + 只渲染可视区 + 存活上限） ----------
const MAX_LIVE_THUMBS = 6
/** 已下载快照正文缓存上限（每条 html 可达数百 KB，滚出可视区也不无限堆） */
const SNAPSHOT_CACHE_MAX = 6
/** 大屏设计稿基准（与 ChatHome 缩略图同口径：iframe 恒 1920×1080，靠 transform 缩到容器尺寸） */
const BOARD_W = 1920
const BOARD_H = 1080

const live = ref<Record<number, { html: string; scale: number }>>({})
const htmlCache = new Map<number, string>()
const htmlPending = new Map<number, Promise<string>>()
/** id → 中心点距视口中心的距离（越小越该活着）；只由 IntersectionObserver 写 */
const visibleDist = new Map<number, number>()
const thumbEls = new Map<number, HTMLElement>()
let io: IntersectionObserver | null = null

function ensureObserver(): IntersectionObserver | null {
  if (io !== null) return io
  if (typeof IntersectionObserver === 'undefined') return null // 桌面端老内核兜底：不渲染缩略图，列表照常
  io = new IntersectionObserver(
    (entries) => {
      const mid = (window.innerHeight || 800) / 2
      for (const e of entries) {
        const raw = (e.target as HTMLElement).dataset.thumb
        if (raw === undefined) continue
        const id = Number(raw)
        if (e.isIntersecting) {
          const center = e.boundingClientRect.top + e.boundingClientRect.height / 2
          visibleDist.set(id, Math.abs(center - mid))
        } else {
          visibleDist.delete(id)
          dropThumb(id)
        }
      }
      scheduleThumbs()
    },
    // 预滚 120px 就挂，滚到位时不至于还在白块
    { rootMargin: '120px 0px', threshold: 0.01 },
  )
  return io
}

/** 模板 ref 回调：卡片进出分页/筛选时元素会被替换，这里负责 observe/unobserve 配平 */
function setThumbEl(id: number, el: Element | null): void {
  const prev = thumbEls.get(id)
  if (el === null) {
    if (prev && io) io.unobserve(prev)
    thumbEls.delete(id)
    visibleDist.delete(id)
    dropThumb(id)
    return
  }
  const node = el as HTMLElement
  if (prev === node) return
  if (prev && io) io.unobserve(prev)
  node.dataset.thumb = String(id)
  thumbEls.set(id, node)
  ensureObserver()?.observe(node)
}

function dropThumb(id: number): void {
  if (live.value[id]) {
    const next = { ...live.value }
    delete next[id]
    live.value = next
  }
}

/** 存活集合 = 可视区按距中心升序取前 6：一次算清，避免先进先出在滚动时来回重挂 */
function scheduleThumbs(): void {
  if (disposed) return
  const wanted = new Set(
    [...visibleDist.entries()]
      .sort((a, b) => a[1] - b[1])
      .slice(0, MAX_LIVE_THUMBS)
      .map(([id]) => id),
  )
  let changed = false
  const next = { ...live.value }
  for (const key of Object.keys(next)) {
    const id = Number(key)
    if (!wanted.has(id)) {
      delete next[id]
      changed = true
    }
  }
  live.value = changed ? next : live.value
  for (const id of wanted) if (!next[id]) void mountThumb(id)
}

async function mountThumb(id: number): Promise<void> {
  try {
    const html = await loadSnapshot(id)
    // 等快照回来时可能已滚出可视区 / 已被更中心的卡挤掉，也可能页面已卸载
    if (disposed || !visibleDist.has(id)) return
    const el = thumbEls.get(id)
    const w = el?.clientWidth || 46
    const h = el?.clientHeight || 34
    // cover：容器 46×34 比 16:9 略高，按宽缩放会在下方留一条白带，取两者较大倍率铺满
    const scale = Math.max(w / BOARD_W, h / BOARD_H)
    live.value = { ...live.value, [id]: { html, scale } }
  } catch {
    /* 单卡缩略图失败不打断列表：占位块继续显示，重命名/删除照常可用 */
  }
}

function loadSnapshot(id: number): Promise<string> {
  const hit = htmlCache.get(id)
  if (hit !== undefined) return Promise.resolve(hit)
  const pend = htmlPending.get(id)
  if (pend) return pend
  const task = getWebapp(id)
    .then((detail) => {
      if (htmlCache.size >= SNAPSHOT_CACHE_MAX) {
        const oldest = htmlCache.keys().next().value
        if (oldest !== undefined) htmlCache.delete(oldest)
      }
      htmlCache.set(id, detail.html)
      return detail.html
    })
    .finally(() => {
      htmlPending.delete(id)
    })
  htmlPending.set(id, task)
  return task
}

// ---------- 字段映射（§6-1） ----------
function fill(tpl: string, kv: Record<string, string>): string {
  return Object.entries(kv).reduce((acc, [k, v]) => acc.replace(`{${k}}`, v), tpl)
}

/** 副行 = 来源智能体 {agent} · 产物 #{artifact_id}（无来源时退化为「对话发布」） */
function subLine(item: WebAppItem): string {
  const left = item.source_agent_code ? fill(c.sub_agent, { agent: item.source_agent_code }) : c.sub_agent_none
  const right = item.source_artifact_id === null ? '' : fill(c.sub_artifact, { artifact: String(item.source_artifact_id) })
  return right === '' ? left : `${left}${c.sub_join}${right}`
}

/** 描述 = 摘要，缺则取快照 <title>/首个标题行（快照未下载时先占位，不阻塞渲染） */
function descOf(item: WebAppItem): string {
  const desc = (item.description ?? '').trim()
  if (desc !== '') return desc
  const html = htmlCache.get(item.id)
  if (html) {
    const m = /<title[^>]*>([^<]{2,})<\/title>|<h1[^>]*>([^<]{2,})<\/h1>/i.exec(html)
    const line = (m?.[1] ?? m?.[2] ?? '').replace(/\s+/g, ' ').trim()
    if (line !== '') return line
  }
  return c.desc_fallback
}

function cardTags(item: WebAppItem): CatalogTag[] {
  const n = tablesOf(item)
  if (n === null) return []
  return n > 0
    ? [{ text: fill(c.tag_tables, { n: String(n) }), tone: 'info' as const, key: 'tables' }]
    : [{ text: c.tag_board_only, tone: 'muted' as const, key: 'board' }]
}

function cardMeta(item: WebAppItem): string[] {
  return [fill(c.meta_snapshot, { time: fmtDateTime(item.updated_at) }), c.meta_refresh]
}

// 列表行即发布产物（发布=落库快照），现网数据模型下「未发布」不可达；
// 状态徽固定「已发布」，文案仍从 JSON 取（status_unpublished 留给后端补 status 字段时用）
const cardStatus = { text: c.status_published, tone: 'ok' as const }

// ---------- 目录外壳状态 ----------
const { keyword, tab, filter, sort, view, page, size, paged, total, tabCounts, sortDefs, tabs } =
  useCatalog<WebAppItem>(items, {
    text: (i) => `${i.title} ${i.description ?? ''} ${i.source_agent_code ?? ''} ${i.source_artifact_id ?? ''}`,
    tabs: [
      { key: '', label: c.tab_all },
      { key: 'tables', label: c.tab_tables },
      { key: 'board', label: c.tab_board_only },
    ],
    tabOf: (i) => ((i.data_file_count ?? 0) > 0 ? 'tables' : 'board'),
    filterOf: (i) => i.source_agent_code ?? '',
    sorts: [
      { key: 'updated', label: c.sort_updated, cmp: (a, b) => b.updated_at.localeCompare(a.updated_at) },
      { key: 'created', label: c.sort_created, cmp: (a, b) => a.created_at.localeCompare(b.created_at) },
      { key: 'name', label: c.sort_name, cmp: byNameAsc((i) => i.title) },
    ],
    defaultSort: 'updated',
    defaultView: 'card',
    defaultSize: 12,
    sizes: [12, 24, 48],
    storageKey: 'webapps',
  })

const filterOptions = computed(() => {
  const codes = [...new Set(items.value.map((i) => i.source_agent_code ?? '').filter((s) => s !== ''))].sort()
  return [
    { value: '', label: c.filter_agent_all },
    ...codes.map((code) => ({ value: code, label: code })),
  ]
})

const meta = computed(() =>
  fill(c.meta_count, { total: String(items.value.length), published: String(items.value.length) }),
)

/** 表格视图与卡片同源：一列不减（名称/来源/产物/数据表/快照/更新/操作） */
const tableRows = computed(() => paged.value)


// ---------- 动作（一项不减） ----------
function openFull(item: WebAppItem): void {
  confirmingDeleteId.value = null
  renamingId.value = null
  void router.push(`/webapp/${item.id}`)
}

function openDetail(item: WebAppItem): void {
  confirmingDeleteId.value = null
  renamingId.value = null
  void router.push(`/dev/webapps/${item.id}`)
}

function webappUrl(item: WebAppItem): string {
  // 绝对化：桌面端 base 非根路径时 router.resolve().href 仍可能是相对串
  return new URL(router.resolve(`/webapp/${item.id}`).href, window.location.href).href
}

function legacyCopy(text: string, done: () => void): void {
  try {
    const ta = document.createElement('textarea')
    ta.value = text
    ta.style.position = 'fixed'
    ta.style.opacity = '0'
    document.body.appendChild(ta)
    ta.select()
    document.execCommand('copy')
    document.body.removeChild(ta)
    done()
  } catch {
    toast.show(c.copy_failed, 'error')
  }
}

function copyLink(item: WebAppItem): void {
  const url = webappUrl(item)
  const done = (): void => toast.show(c.copy_success, 'success')
  if (navigator.clipboard?.writeText) {
    navigator.clipboard.writeText(url).then(done).catch(() => legacyCopy(url, done))
  } else {
    legacyCopy(url, done)
  }
}

function startRename(item: WebAppItem): void {
  confirmingDeleteId.value = null
  renamingId.value = item.id
  renameDraft.value = item.title
}

async function saveRename(item: WebAppItem): Promise<void> {
  if (actingId.value !== null) return
  const title = renameDraft.value.trim()
  if (title === '' || title === item.title) {
    renamingId.value = null
    return
  }
  actingId.value = item.id
  try {
    await updateWebapp(item.id, { title })
    renamingId.value = null
    toast.show(pg.rename_success, 'success')
    await fetchList()
  } catch (e) {
    toast.show(errorText(e instanceof ApiError ? e.code : -1), 'error')
  } finally {
    actingId.value = null
  }
}

async function confirmDelete(item: WebAppItem): Promise<void> {
  if (actingId.value !== null) return
  actingId.value = item.id
  try {
    await deleteWebapp(item.id)
    confirmingDeleteId.value = null
    toast.show(pg.delete_success, 'success')
    await fetchList()
  } catch (e) {
    toast.show(errorText(e instanceof ApiError ? e.code : -1), 'error')
  } finally {
    actingId.value = null
  }
}

function onCardAction(key: string, item: WebAppItem): void {
  if (key === 'open') openFull(item)
  else if (key === 'copy') copyLink(item)
}

function onCardMenu(key: string, item: WebAppItem): void {
  if (key === 'rename') startRename(item)
  else if (key === 'delete') {
    renamingId.value = null
    confirmingDeleteId.value = item.id
  }
}

/** 标签可点即筛选（§2-1 ④）：点「数据表 N」直接切到「有数据表」页签 */
function onCardTag(key: string): void {
  tab.value = key
}

onMounted(() => {
  ensureObserver()
  void fetchList()
})

onBeforeUnmount(() => {
  // 离页必须收口：observer 与在途 iframe 全清，否则 24 卡的沙箱脚本继续在后台跑
  disposed = true
  io?.disconnect()
  io = null
  thumbEls.clear()
  visibleDist.clear()
  htmlCache.clear()
  htmlPending.clear()
  live.value = {}
})
</script>

<template>
  <CatalogShell
    :title="pg.title"
    :desc="pg.subtitle"
    :meta="meta"
    :search-placeholder="c.search_placeholder"
    :tabs="tabs"
    :tab-counts="tabCounts"
    :filter-label="c.filter_agent_label"
    :filter-options="filterOptions"
    v-model:filter="filter"
    :sort-options="sortDefs.map((s) => ({ value: s.key, label: s.label }))"
    :loading="loading"
    :loading-text="pg.loading"
    :error-text="loadErrorCode !== null ? errorText(loadErrorCode) : ''"
    :retry-text="pg.retry"
    :empty="tableRows.length === 0"
    :empty-text="keyword.trim() === '' && filter === '' && tab === '' ? pg.empty : pg.empty_filtered"
    :total="total"
    v-model:keyword="keyword"
    v-model:tab="tab"
    v-model:sort="sort"
    v-model:view="view"
    v-model:page="page"
    v-model:size="size"
    @retry="fetchList"
  >
    <template #cards>
      <CatalogCard
        v-for="item in tableRows"
        :key="item.id"
        :name="item.title"
        :sub="subLine(item)"
        :desc="descOf(item)"
        icon-class="h-auto w-auto bg-transparent"
        :tags="cardTags(item)"
        :meta="cardMeta(item)"
        :status="cardStatus.text"
        :status-tone="cardStatus.tone"
        :actions="[
          { key: 'open', label: c.op_open },
          { key: 'copy', label: c.op_copy },
        ]"
        :menu="[
          { key: 'rename', label: c.menu_rename },
          { key: 'delete', label: c.menu_delete, danger: true },
        ]"
        :detail-label="catalogTexts.detail"
        @open="openDetail(item)"
        @action="(k: string) => onCardAction(k, item)"
        @menu="(k: string) => onCardMenu(k, item)"
        @tag="onCardTag"
      >
        <!-- ① 图标槽 = 真实缩略图（mini 看板）：只有可视区前 6 张挂 iframe -->
        <template #icon>
          <span class="cat-thumb" :ref="(el) => setThumbEl(item.id, el as Element | null)" :title="c.thumb_aria">
            <iframe
              v-if="live[item.id]"
              :srcdoc="live[item.id]?.html ?? ''"
              sandbox="allow-scripts"
              scrolling="no"
              tabindex="-1"
              aria-hidden="true"
              class="pointer-events-none select-none border-0"
              :style="{
                width: '1920px',
                height: '1080px',
                transform: `scale(${live[item.id]?.scale ?? 0.024})`,
                transformOrigin: '0 0',
              }"
            ></iframe>
            <span v-else class="h-full w-full bg-sidebar"></span>
          </span>
        </template>

        <!-- ⑥ 卡脚：内联重命名 / 删除二次确认（危险动作不弹原生 confirm）
             整卡可点进详情，所以这两块必须 click.stop，否则点输入框就把人带走了 -->
        <template #foot>
          <div v-if="renamingId === item.id" class="mt-1 flex items-center gap-1.5" @click.stop>
            <input
              v-model="renameDraft"
              type="text"
              maxlength="200"
              class="min-w-0 flex-1 rounded-control border border-line px-2 py-1 text-[12.5px] text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
              @keydown.enter="saveRename(item)"
              @keydown.esc="renamingId = null"
            />
            <button
              type="button"
              class="shrink-0 rounded-control bg-primary px-2.5 py-1 text-[12px] font-medium text-white hover:bg-primary-hover disabled:opacity-60"
              :disabled="actingId === item.id"
              @click="saveRename(item)"
            >
              {{ pg.rename_save }}
            </button>
            <button
              type="button"
              class="shrink-0 rounded-control border border-line bg-white px-2.5 py-1 text-[12px] text-ink-secondary hover:bg-sidebar"
              @click="renamingId = null"
            >
              {{ pg.rename_cancel }}
            </button>
          </div>
          <div v-else-if="confirmingDeleteId === item.id" class="cat-confirm mt-1 w-full" @click.stop>
            <span class="min-w-0 flex-1">{{ pg.delete_confirm_text }}</span>
            <button
              type="button"
              class="rounded-control bg-[#c0342b] px-2.5 py-1 text-[12px] font-medium text-white disabled:opacity-60"
              :disabled="actingId === item.id"
              @click="confirmDelete(item)"
            >
              {{ pg.delete_confirm_yes }}
            </button>
            <button
              type="button"
              class="rounded-control border border-line bg-white px-2.5 py-1 text-[12px] text-ink-secondary hover:bg-sidebar"
              @click="confirmingDeleteId = null"
            >
              {{ pg.delete_confirm_no }}
            </button>
          </div>
        </template>
      </CatalogCard>
    </template>

    <template #table>
      <table class="tbl w-full border-collapse text-[13px]">
        <thead>
          <tr class="bg-sidebar text-left text-[12px] text-ink-secondary">
            <th class="px-4 py-2.5 font-medium">{{ c.col_name }}</th>
            <th class="w-40 px-4 py-2.5 font-medium">{{ c.col_agent }}</th>
            <th class="w-24 px-4 py-2.5 font-medium">{{ c.col_artifact }}</th>
            <th class="w-20 px-4 py-2.5 font-medium">{{ c.col_tables }}</th>
            <th class="w-40 px-4 py-2.5 font-medium">{{ c.col_snapshot }}</th>
            <th class="w-40 px-4 py-2.5 font-medium">{{ c.col_updated }}</th>
            <th class="w-44 px-4 py-2.5 font-medium">{{ c.col_actions }}</th>
          </tr>
        </thead>
        <tbody>
          <template v-for="item in tableRows" :key="item.id">
            <tr class="border-t border-line">
              <td class="px-4 py-2.5">
                <button type="button" class="truncate text-left font-medium text-ink hover:text-primary" @click="openDetail(item)">
                  {{ item.title }}
                </button>
              </td>
              <td class="px-4 py-2.5 font-mono text-[12px] text-ink-secondary">
                {{ item.source_agent_code ?? c.cell_none }}
              </td>
              <td class="px-4 py-2.5 font-mono text-[12px] text-ink-secondary">
                {{ item.source_artifact_id ?? c.cell_none }}
              </td>
              <td class="px-4 py-2.5 text-[12px] text-ink-secondary">
                {{ tablesOf(item) === null ? c.cell_none : tablesOf(item) }}
              </td>
              <td class="px-4 py-2.5 text-[12px] text-ink-secondary">{{ fmtDateTime(item.updated_at) }}</td>
              <td class="px-4 py-2.5 text-[12px] text-ink-secondary">{{ fmtDateTime(item.created_at) }}</td>
              <td class="px-4 py-2.5">
                <div class="flex items-center gap-1">
                  <button
                    type="button"
                    class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary"
                    @click="openFull(item)"
                  >
                    {{ pg.btn_open }}
                  </button>
                  <button
                    type="button"
                    class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary"
                    @click="copyLink(item)"
                  >
                    {{ c.op_copy }}
                  </button>
                  <button
                    type="button"
                    class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary"
                    @click="startRename(item)"
                  >
                    {{ pg.btn_rename }}
                  </button>
                  <button
                    type="button"
                    class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-[#c0342b] disabled:opacity-50"
                    :disabled="actingId === item.id"
                    @click="confirmingDeleteId = item.id"
                  >
                    {{ pg.btn_delete }}
                  </button>
                </div>
              </td>
            </tr>
            <tr v-if="renamingId === item.id" class="border-t border-line">
              <td colspan="7" class="px-4 py-2">
                <div class="flex items-center gap-1.5">
                  <input
                    v-model="renameDraft"
                    type="text"
                    maxlength="200"
                    class="min-w-0 flex-1 rounded-control border border-line px-2 py-1 text-[12.5px] text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
                    @keydown.enter="saveRename(item)"
                    @keydown.esc="renamingId = null"
                  />
                  <button
                    type="button"
                    class="rounded-control bg-primary px-2.5 py-1 text-[12px] font-medium text-white hover:bg-primary-hover disabled:opacity-60"
                    :disabled="actingId === item.id"
                    @click="saveRename(item)"
                  >
                    {{ pg.rename_save }}
                  </button>
                  <button
                    type="button"
                    class="rounded-control border border-line bg-white px-2.5 py-1 text-[12px] text-ink-secondary hover:bg-sidebar"
                    @click="renamingId = null"
                  >
                    {{ pg.rename_cancel }}
                  </button>
                </div>
              </td>
            </tr>
            <tr v-else-if="confirmingDeleteId === item.id" class="border-t border-line">
              <td colspan="7" class="px-4 py-2">
                <div class="cat-confirm">
                  <span class="flex-1">{{ pg.delete_confirm_text }}</span>
                  <button
                    type="button"
                    class="rounded-control bg-[#c0342b] px-3 py-1 text-[12px] font-medium text-white disabled:opacity-60"
                    :disabled="actingId === item.id"
                    @click="confirmDelete(item)"
                  >
                    {{ pg.delete_confirm_yes }}
                  </button>
                  <button
                    type="button"
                    class="rounded-control border border-line bg-white px-3 py-1 text-[12px] text-ink-secondary hover:bg-sidebar"
                    :disabled="actingId === item.id"
                    @click="confirmingDeleteId = null"
                  >
                    {{ pg.delete_confirm_no }}
                  </button>
                </div>
              </td>
            </tr>
          </template>
        </tbody>
      </table>
    </template>
  </CatalogShell>
</template>

<style scoped>
/* 缩略图里的 iframe 恒 1920×1080，靠 transform 缩到 .cat-thumb（46×34）：
   沙箱脚本自带的响应式布局在大画布上算，缩出来就是看板本体而不是糊色块 */
.cat-thumb iframe {
  display: block;
}
</style>
