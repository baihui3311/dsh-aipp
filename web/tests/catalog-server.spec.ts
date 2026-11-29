/**
 * useCatalogServer 契约测试（2026-10-16 流水页目录改版，设计稿 §10.1 前端单测行）。
 *
 * 三条必须钉住的行为，全部源于事故 #47（快速切页打爆 Redis 滑动窗口桶 → 整站报错）：
 * 1. 每次状态变更恰好一笔请求（不重复发）；
 * 2. 关键词防抖——连打 10 个字符只发一笔；
 * 3. 单飞——后发先至的过期响应不得回写 state。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { effectScope, nextTick } from 'vue'
import { useCatalogServer, type CatalogServerParams } from '../src/composables/useCatalogServer'

interface Row {
  id: number
}

/** 可控 fetch：记录每次入参，返回体由测试自己决定何时 resolve */
function makeFetch(rows: Row[] = [{ id: 1 }], counts: Record<string, number> = { '': 1 }) {
  const calls: CatalogServerParams[] = []
  const fn = vi.fn((p: CatalogServerParams) => {
    calls.push({ ...p })
    return Promise.resolve({ items: rows, total: rows.length, counts })
  })
  return { fn, calls }
}

function run(cfg: Parameters<typeof useCatalogServer<Row>>[0]) {
  const scope = effectScope()
  let state: ReturnType<typeof useCatalogServer<Row>> | null = null
  scope.run(() => {
    state = useCatalogServer<Row>(cfg)
  })
  return { state: state as ReturnType<typeof useCatalogServer<Row>>, scope }
}

/**
 * 跨一个宏任务排空微任务队列。
 * schedule() 把请求推迟到 nextTick 之后，单次 `await nextTick()` 恰好落在它前面（拿不到已发出的请求）；
 * 断言「上一笔确实已上路」必须用宏任务，否则测的是竞态而不是行为。
 */
function settle(): Promise<void> {
  return new Promise((r) => setTimeout(r, 0))
}

describe('useCatalogServer：请求次数口径', () => {
  beforeEach(() => {
    localStorage.clear()
  })

  it('refresh 一笔；翻页一笔；切页签一笔；条件变更顺带回第 1 页', async () => {
    const { fn, calls } = makeFetch()
    const { state } = run({ fetch: fn, tabs: [{ key: 'ok', label: '成功' }], sizes: [20, 48] })

    await state.refresh()
    expect(calls.length).toBe(1)
    expect(calls[0]).toMatchObject({ q: '', tab: '', page: 1, size: 20 })

    state.page.value = 3
    await nextTick()
    await vi.waitFor(() => expect(calls.length).toBe(2))
    expect(calls[1].page).toBe(3)

    state.tab.value = 'ok'
    await nextTick()
    await vi.waitFor(() => expect(calls.length).toBe(3))
    // 页签变更必须把页码拉回 1（否则「第 3 页 + 换页签」是无效偏移）
    expect(calls[2]).toMatchObject({ tab: 'ok', page: 1 })

    state.size.value = 48
    await nextTick()
    await vi.waitFor(() => expect(calls.length).toBe(4))
    expect(calls[3].size).toBe(48)
  })

  it('同一 tick 内 page+size 一起变更只发一笔（分页器改每页条数就是这种）', async () => {
    const { fn, calls } = makeFetch()
    const { state } = run({ fetch: fn, sizes: [20, 48] })
    await state.refresh()

    state.page.value = 3
    await settle()
    expect(calls.length).toBe(2)

    // TablePager 改每页条数时把 page 归 1 与 size 一起回传：旧版两个监听器各发一笔同参数 GET
    state.size.value = 48
    state.page.value = 1
    await settle()
    expect(calls.length).toBe(3)
    expect(calls[2]).toMatchObject({ page: 1, size: 48 })
  })

  it('关键词防抖：连打 10 个字符只发一笔', async () => {
    vi.useFakeTimers()
    try {
      const { fn, calls } = makeFetch()
      const { state } = run({ fetch: fn, debounceMs: 300 })
      const chars = '制造业成本分析监控'
      for (const ch of chars) {
        state.keyword.value += ch
        await nextTick()
      }
      await vi.advanceTimersByTimeAsync(400)
      expect(calls.length).toBe(1)
      expect(calls[0].q).toBe(chars)
    } finally {
      vi.useRealTimers()
    }
  })

  it('debounceMs=0 时关键词即时发请求（可关防抖）', async () => {
    const { fn, calls } = makeFetch()
    const { state } = run({ fetch: fn, debounceMs: 0 })
    state.keyword.value = 'abc'
    await nextTick()
    await vi.waitFor(() => expect(calls.length).toBe(1))
    expect(calls[0].q).toBe('abc')
  })
})

describe('useCatalogServer：单飞与过期响应', () => {
  beforeEach(() => {
    localStorage.clear()
  })

  it('后发先至：慢请求的响应不得覆盖快请求的结果', async () => {
    const resolvers: Array<(v: { items: Row[]; total: number; counts: Record<string, number> }) => void> = []
    const fetch = () =>
      new Promise<{ items: Row[]; total: number; counts: Record<string, number> }>((resolve) => {
        resolvers.push(resolve)
      })
    const { state } = run({ fetch })

    state.page.value = 2 // 第 1 笔（慢）
    await settle()
    state.page.value = 3 // 第 2 笔（快）
    await settle()
    expect(resolvers.length).toBe(2)

    // 第 2 笔先回：state 落到 page3 数据
    resolvers[1]({ items: [{ id: 30 }], total: 31, counts: { '': 31 } })
    await settle()
    expect(state.items.value[0].id).toBe(30)
    expect(state.total.value).toBe(31)
    expect(state.loading.value).toBe(false)

    // 第 1 笔后回（过期）：必须整块丢弃，既不覆盖数据也不关掉在途态
    resolvers[0]({ items: [{ id: 20 }], total: 21, counts: { '': 21 } })
    await settle()
    expect(state.items.value[0].id).toBe(30)
    expect(state.total.value).toBe(31)
  })

  it('scope 销毁后在途响应作废（卸载不再回写）', async () => {
    let resolve: ((v: { items: Row[]; total: number; counts: Record<string, number> }) => void) | null = null
    const { state, scope } = run({ fetch: () => new Promise((r) => (resolve = r)) })
    state.refresh()
    scope.stop()
    resolve?.({ items: [{ id: 9 }], total: 9, counts: { '': 9 } })
    await nextTick()
    expect(state.loaded.value).toBe(false)
    expect(state.items.value.length).toBe(0)
  })
})

describe('useCatalogServer：counts 与错误', () => {
  beforeEach(() => {
    localStorage.clear()
  })

  it('counts 原样进 tabCounts；后端没给时降级为空对象（外壳不显数字，不假装 0）', async () => {
    const withCounts = makeFetch([{ id: 1 }], { '': 664, ok: 438, error: 226 })
    const a = run({ fetch: withCounts.fn })
    await a.state.refresh()
    expect(a.state.tabCounts.value).toEqual({ '': 664, ok: 438, error: 226 })

    const noCounts = vi.fn(async () => ({ items: [{ id: 1 }], total: 1, counts: null }))
    const b = run({ fetch: noCounts })
    await b.state.refresh()
    expect(b.state.tabCounts.value).toEqual({})
  })

  it('fetch 抛错 → errorCode 落业务码，loaded 保持 false（错误面板接管）', async () => {
    const { state } = run({
      fetch: async () => {
        throw { code: 40301 }
      },
    })
    await state.refresh()
    expect(state.errorCode.value).toBe(40301)
    expect(state.loaded.value).toBe(false)
    expect(state.firstLoading()).toBe(false)
  })

  it('view/size/sort 按 storageKey 落 localStorage（刷新不丢视图）', async () => {
    const { fn } = makeFetch()
    const { state } = run({ fetch: fn, storageKey: 'apirecords', sizes: [20, 48], defaultView: 'table' })
    state.view.value = 'card'
    state.size.value = 48
    await nextTick()
    await nextTick()
    const raw = JSON.parse(localStorage.getItem('m10.catalog.apirecords') ?? '{}')
    expect(raw).toMatchObject({ view: 'card', size: 48 })
  })
})
