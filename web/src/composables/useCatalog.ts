/**
 * 目录页统一状态机（2026-10-16 能力目录改版，设计稿 §1 外壳层）：
 * 搜索 / 状态页签 / 单下拉筛选 / 排序 / 卡片·表格视图 / 客户端分页一处收口，
 * 10 个目录页只交「取数函数」，不再各写一遍筛选与分页。
 *
 * 口径：
 * - 数据全量在前端（10 页首接口均为不分页列表），这里只做客户端派生，不发请求；
 * - 视图/每页条数/排序按模块 key 落 localStorage，刷新与来回跳不丢；
 * - 页签计数 = 关键词+下拉过滤后、页签过滤前的分布，保证「点了页签数字不消失」。
 */
import { computed, ref, watch, type Ref } from 'vue'

export type CatalogView = 'card' | 'table'

export interface CatalogTabDef {
  key: string
  label: string
}

export interface CatalogOptionDef {
  value: string
  label: string
}

export interface CatalogSortDef<T> {
  key: string
  label: string
  cmp: (a: T, b: T) => number
}

export interface CatalogConfig<T> {
  /** 搜索命中域：把该条目所有可搜字段拼成一条小写串 */
  text: (item: T) => string
  /** 状态页签（key '' 恒为「全部」，由 tabCounts 自动带总数） */
  tabs?: CatalogTabDef[]
  /** 状态页签归属（返回值需与 tabs[].key 对齐） */
  tabOf?: (item: T) => string
  /** 下拉筛选归属 */
  filterOf?: (item: T) => string
  sorts?: CatalogSortDef<T>[]
  defaultSort?: string
  defaultView?: CatalogView
  defaultSize?: number
  sizes?: number[]
  /** localStorage 持久化 key 后缀（如 'skills'）；不传则不持久化 */
  storageKey?: string
}

const NS = 'm10.catalog.'

interface Persisted {
  view?: CatalogView
  size?: number
  sort?: string
}

function readStored(key?: string): Persisted {
  if (!key) return {}
  try {
    const raw = localStorage.getItem(NS + key)
    return raw ? (JSON.parse(raw) as Persisted) : {}
  } catch {
    return {}
  }
}

export function useCatalog<T>(source: Ref<T[]>, cfg: CatalogConfig<T>) {
  const stored = readStored(cfg.storageKey)
  const sizes = cfg.sizes ?? [12, 24, 48]
  const sortDefs = cfg.sorts ?? []

  const keyword = ref('')
  const tab = ref('')
  const filter = ref('')
  const sort = ref(stored.sort ?? cfg.defaultSort ?? sortDefs[0]?.key ?? '')
  const view = ref<CatalogView>(stored.view ?? cfg.defaultView ?? 'card')
  const page = ref(1)
  const size = ref(stored.size && sizes.includes(stored.size) ? stored.size : (cfg.defaultSize ?? sizes[0]))

  function persist(): void {
    if (!cfg.storageKey) return
    try {
      localStorage.setItem(NS + cfg.storageKey, JSON.stringify({ view: view.value, size: size.value, sort: sort.value }))
    } catch {
      /* 隐私模式/配额写失败仅丢持久化，不影响功能 */
    }
  }
  watch([view, size, sort], persist)

  /** 页签/下拉/关键词三层过滤 + 排序，不含分页 */
  const filtered = computed<T[]>(() => {
    let list = source.value.slice()
    if (tab.value && cfg.tabOf) {
      const t = tab.value
      list = list.filter((i) => cfg.tabOf!(i) === t)
    }
    if (filter.value && cfg.filterOf) {
      const f = filter.value
      list = list.filter((i) => cfg.filterOf!(i) === f)
    }
    const kw = keyword.value.trim().toLowerCase()
    if (kw) list = list.filter((i) => cfg.text(i).toLowerCase().includes(kw))
    const s = sortDefs.find((d) => d.key === sort.value)
    if (s) list.sort(s.cmp)
    return list
  })

  const total = computed(() => filtered.value.length)
  const totalPages = computed(() => Math.max(1, Math.ceil(total.value / size.value)))
  const paged = computed<T[]>(() => {
    const start = (page.value - 1) * size.value
    return filtered.value.slice(start, start + size.value)
  })

  /** 各页签命中数（页签过滤前、关键词与下拉过滤后；'' 恒为总数，0 命中也出数） */
  const tabCounts = computed<Record<string, number>>(() => {
    const out: Record<string, number> = { '': 0 }
    for (const t of cfg.tabs ?? []) out[t.key] = 0
    let list = source.value.slice()
    if (filter.value && cfg.filterOf) {
      const f = filter.value
      list = list.filter((i) => cfg.filterOf!(i) === f)
    }
    const kw = keyword.value.trim().toLowerCase()
    if (kw) list = list.filter((i) => cfg.text(i).toLowerCase().includes(kw))
    out[''] = list.length
    if (!cfg.tabOf) return out
    for (const i of list) {
      const k = cfg.tabOf(i)
      out[k] = (out[k] ?? 0) + 1
    }
    return out
  })

  watch([keyword, tab, filter, size], () => {
    page.value = 1
  })
  watch(totalPages, (n) => {
    if (page.value > n) page.value = n
  })

  function reset(): void {
    keyword.value = ''
    tab.value = ''
    filter.value = ''
    page.value = 1
  }

  return { keyword, tab, filter, sort, view, page, size, sizes, tabs: cfg.tabs ?? [], sortDefs, filtered, paged, total, totalPages, tabCounts, reset }
}

/** 时间倒序比较器（ISO 串可直接比，空值沉底） */
export function byDateDesc<T>(get: (item: T) => string | null | undefined): (a: T, b: T) => number {
  return (a, b) => (get(b) ?? '').localeCompare(get(a) ?? '')
}

/** 时间正序比较器 */
export function byDateAsc<T>(get: (item: T) => string | null | undefined): (a: T, b: T) => number {
  return (a, b) => (get(a) ?? '').localeCompare(get(b) ?? '')
}

/** 名称升序（中文按 locale，数字内嵌串按自然序） */
export function byNameAsc<T>(get: (item: T) => string | null | undefined): (a: T, b: T) => number {
  return (a, b) => (get(a) ?? '').localeCompare(get(b) ?? '', 'zh-Hans-CN', { numeric: true })
}
