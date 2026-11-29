/**
 * 目录页服务端态机（2026-10-16 流水页目录改版，设计稿 §1 B 案）：
 * 与 useCatalog 返回**同名接口**（keyword/tab/filter/sort/view/page/size/total/tabCounts/paged），
 * 区别只有一处——过滤、排序、分页与页签计数由后端算，这里每次状态变更发一笔请求。
 *
 * 为什么必须分两套：历史会话 1417 / 运行记录 5397 / API 数据记录 664 条，而后端所有列表
 * 端点单页上限写死 le=100（tasks.py:60、chat.py:165、apis 服务层 min(max(1,size),100)），
 * 客户端全量态机在这些页上只能看到前 100 条，还假装是全部。
 *
 * 两条硬约束（事故 #47：快速切页打爆 Redis 滑动窗口桶，连锁整站报错）：
 * - 关键词防抖（默认 300ms），逐字符不发请求；
 * - 单飞：seq 令牌，后发先至的过期响应直接丢弃，不回写 state。
 */
import { nextTick, onScopeDispose, ref, watch, type Ref } from 'vue'
import type { CatalogTabDef, CatalogView } from './useCatalog'

export interface CatalogServerParams {
  q: string
  tab: string
  filter: string
  sort: string
  page: number
  size: number
}

export interface CatalogServerPage<T> {
  items: T[]
  total: number
  counts?: Record<string, number> | null
}

export interface CatalogServerConfig<T> {
  /** 取数函数：把状态拼成 query 发一次请求（页面自己决定参数怎么映射到后端字段） */
  fetch: (p: CatalogServerParams) => Promise<CatalogServerPage<T>>
  tabs?: CatalogTabDef[]
  /** 下拉筛选值（'' = 全部）；与 tab 一样会触发重取 */
  defaultFilter?: string
  /** 排序键：这里只做「传给后端的 order 值」，比较函数由后端负责 */
  sortOptions?: { value: string; label: string }[]
  defaultSort?: string
  defaultView?: CatalogView
  defaultSize?: number
  sizes?: number[]
  /** localStorage 持久化 key 后缀（如 'history'）；不传则不持久化 */
  storageKey?: string
  /** 关键词防抖毫秒；0 = 不防抖 */
  debounceMs?: number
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

export function useCatalogServer<T>(cfg: CatalogServerConfig<T>) {
  const stored = readStored(cfg.storageKey)
  const sizes = cfg.sizes ?? [20, 48, 100]
  const sortOptions = cfg.sortOptions ?? []
  const debounceMs = cfg.debounceMs ?? 300

  const keyword = ref('')
  const tab = ref('')
  const filter = ref(cfg.defaultFilter ?? '')
  const sort = ref(stored.sort ?? cfg.defaultSort ?? (sortOptions[0]?.value ?? ''))
  const view = ref<CatalogView>(stored.view ?? cfg.defaultView ?? 'card')
  const page = ref(1)
  const size = ref(stored.size && sizes.includes(stored.size) ? stored.size : (cfg.defaultSize ?? sizes[0]))

  const items = ref([]) as Ref<T[]>
  const total = ref(0)
  const tabCounts = ref({}) as Ref<Record<string, number>>
  const loading = ref(false)
  const loaded = ref(false)
  /** 首屏/翻页失败的业务码（页面自己映射成文案给外壳的 error-text） */
  const errorCode = ref<number | null>(null)

  function persist(): void {
    if (!cfg.storageKey) return
    try {
      localStorage.setItem(NS + cfg.storageKey, JSON.stringify({ view: view.value, size: size.value, sort: sort.value }))
    } catch {
      /* 隐私模式/配额写失败仅丢持久化，不影响功能 */
    }
  }
  watch([view, size, sort], persist)

  /** 单飞令牌：只有最后一次请求的响应允许回写 state */
  let seq = 0
  async function load(): Promise<void> {
    const my = ++seq
    loading.value = true
    try {
      const out = await cfg.fetch({
        q: keyword.value.trim(),
        tab: tab.value,
        filter: filter.value,
        sort: sort.value,
        page: page.value,
        size: size.value,
      })
      if (my !== seq) return
      items.value = out.items
      total.value = out.total
      tabCounts.value = out.counts ?? {}
      loaded.value = true
      errorCode.value = null
    } catch (e) {
      if (my !== seq) return
      errorCode.value = (e as { code?: number }).code ?? -1
    } finally {
      if (my === seq) loading.value = false
    }
  }

  let timer: ReturnType<typeof setTimeout> | null = null

  /**
   * 同一 tick 内的多次状态变更只发一笔请求。
   * 必要而非多余：外壳的分页器在「改每页条数」时会把 page 与 size 一起回传（page 归 1），
   * 于是 size 监听与 page 监听各触发一次同参数 GET——单飞令牌会让结果正确，但请求数翻倍，
   * 正是事故 #47 要避免的那种白打。nextTick 在 watcher 队列之后执行，取到的是最终页码。
   */
  let queued = false
  function schedule(): void {
    if (queued) return
    queued = true
    void nextTick().then(() => {
      queued = false
      void load()
    })
  }

  /** 条件变更回第 1 页；page 已是 1 时不会有 page 监听器触发，故自己排一次 */
  function resetAndLoad(): void {
    page.value = 1
    schedule()
  }

  function clearDebounce(): void {
    if (timer) {
      clearTimeout(timer)
      timer = null
    }
  }

  watch([tab, filter, sort, size], resetAndLoad)
  watch(page, schedule)
  /** 关键词单独走防抖：逐字符发请求就是事故 #47 的慢速版 */
  watch(keyword, () => {
    if (debounceMs <= 0) {
      resetAndLoad()
      return
    }
    clearDebounce()
    timer = setTimeout(() => {
      timer = null
      resetAndLoad()
    }, debounceMs)
  })

  onScopeDispose(() => {
    clearDebounce()
    seq += 1 // 让在途响应作废，组件卸载后不再回写
  })

  function refresh(): Promise<void> {
    clearDebounce()
    return load()
  }

  return {
    keyword,
    tab,
    filter,
    sort,
    view,
    page,
    size,
    sizes,
    tabs: cfg.tabs ?? [],
    sortOptions,
    items,
    paged: items,
    total,
    tabCounts,
    loading,
    loaded,
    errorCode,
    refresh,
    /** 供页面判断「是否首次进入且还在转圈」，与 useCatalog 页面同一写法 */
    firstLoading: () => loading.value && !loaded.value,
    isEmpty: () => loaded.value && items.value.length === 0,
  }
}
