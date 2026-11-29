/**
 * 039 mock 模块：分类管理 + 用户企业应用分类授权。
 * 覆盖路由：GET/POST /sys/categories、PUT/DELETE /sys/categories/{id}、POST /sys/categories/import、
 * GET/PUT /users/{id}/category-grants。
 * 约定：命中返回 MockResult；未命中返回 null 交下一模块。数据源=seed.categories/seed.entries
 * （运行时派生 entry_count），授权状态进程内可变并经 mockUserCategoryGrants 导出供
 * ./index 的 handleCatalog 做 allow-list 过滤（无授权行=全可见；catalog:manage 持有者豁免）。
 * 鉴权口径：仅校验 accessToken 存在（缺失 40102）；不复刻权限点校验（catalog-seed 用户
 * 本无 catalog:manage 之外的点差异，mock 闭环优先，同 iter10_* 先例）。
 * 导入：mock 不解析 xlsx，按桥传摘要返回 {created:0,updated:0,skipped:[]}（真实导入在真后端验证）。
 */
import type { MockInit, MockResult } from './index'
import seed from './data/catalog-seed.json'

interface CategoryRow {
  id: number
  code: string
  name: string
  icon_svg: string
  sort: number
  group_code: string | null
  enabled: boolean
}

const DEFAULT_ICON = '<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M3 9h18M9 21V9"/>'

// 进程内状态：分类行 + 用户授权（allow-list；key=user id）
let nextId = 1000
const rows: CategoryRow[] = [...seed.categories]
  .sort((a, b) => a.sort - b.sort)
  .map((c, i) => ({
    id: i + 1,
    code: c.code,
    name: c.name,
    icon_svg: c.icon_svg,
    sort: c.sort,
    group_code: c.group_code,
    enabled: true,
  }))
const grants: Record<number, string[]> = {}

function ok<T>(data: T): MockResult {
  return { status: 200, body: { code: 0, message: 'ok', data } }
}

function fail(status: number, code: number, message: string): MockResult {
  return { status, body: { code, message, data: null } }
}

function entryCount(code: string): number {
  return seed.entries.filter((e) => e.category_code === code).length
}

function toItem(row: CategoryRow) {
  return { ...row, entry_count: entryCount(row.code) }
}

/** 排序输出：AI大脑组在前，组内 sort,id */
function listSorted() {
  return [...rows]
    .sort(
      (a, b) =>
        (a.group_code === 'ai-brain' ? 0 : 1) - (b.group_code === 'ai-brain' ? 0 : 1) ||
        a.sort - b.sort ||
        a.id - b.id,
    )
    .map(toItem)
}

/** handleCatalog 授权过滤（./index 消费）：返回该用户可见分类 code 集合；null=不过滤（全可见） */
export function mockCategoryGrantFilter(userId: number, hasCatalogManage: boolean): Set<string> | null {
  if (hasCatalogManage) return null
  const list = grants[userId]
  if (!list || list.length === 0) return null
  return new Set(list)
}

export function handleIter16Category(
  method: string,
  purePath: string,
  query: URLSearchParams,
  init: MockInit,
): MockResult | null {
  void query
  const mCat = purePath.match(/^\/sys\/categories\/(\d+)$/)
  const mGrants = purePath.match(/^\/users\/(\d+)\/category-grants$/)
  if (
    purePath !== '/sys/categories' &&
    purePath !== '/sys/categories/import' &&
    mCat === null &&
    mGrants === null
  ) {
    return null
  }
  if (!init.accessToken) return fail(401, 40102, '未登录或登录已过期')

  // GET /sys/categories
  if (method === 'GET' && purePath === '/sys/categories') return ok({ items: listSorted() })

  // POST /sys/categories：新增（重名 40901）
  if (method === 'POST' && purePath === '/sys/categories') {
    const body = (init.body ?? {}) as Partial<{ name: string; group_code: string | null; sort: number }>
    const name = typeof body.name === 'string' ? body.name.trim() : ''
    if (name === '' || name.length > 50) return fail(400, 40001, '输入不合法，请检查名称/排序后重试')
    if (rows.some((r) => r.name === name)) return fail(409, 40901, '同名分类已存在')
    const group = body.group_code === 'ai-brain' ? 'ai-brain' : null
    const row: CategoryRow = {
      id: nextId++,
      code: `cat_${Math.random().toString(16).slice(2, 10)}`,
      name,
      icon_svg: DEFAULT_ICON,
      sort: typeof body.sort === 'number' ? body.sort : rows.length + 1,
      group_code: group,
      enabled: true,
    }
    rows.push(row)
    return ok({ id: row.id, code: row.code, name: row.name })
  }

  // POST /sys/categories/import：mock 按摘要幂等返回（真 xlsx 解析只在真后端）
  if (method === 'POST' && purePath === '/sys/categories/import') {
    void (init.body ?? {})
    return ok({ created: 0, updated: 0, skipped: [] })
  }

  if (mCat) {
    const id = Number(mCat[1])
    const row = rows.find((r) => r.id === id)
    if (method === 'PUT') {
      if (!row) return fail(404, 40401, '分类不存在或已被删除')
      const body = (init.body ?? {}) as Partial<{
        name: string
        group_code: string | null
        sort: number
        icon_svg: string | null
        enabled: boolean
      }>
      if (typeof body.name === 'string') {
        const name = body.name.trim()
        if (name === '' || name.length > 50) return fail(400, 40001, '输入不合法，请检查名称/排序后重试')
        if (rows.some((r) => r.name === name && r.id !== id)) return fail(409, 40901, '同名分类已存在')
        row.name = name
      }
      if (body.group_code !== undefined) row.group_code = body.group_code === 'ai-brain' ? 'ai-brain' : null
      if (typeof body.sort === 'number') row.sort = body.sort
      if (typeof body.icon_svg === 'string' && body.icon_svg.trim() !== '') row.icon_svg = body.icon_svg
      if (typeof body.enabled === 'boolean') row.enabled = body.enabled
      return ok(toItem(row))
    }
    if (method === 'DELETE') {
      if (!row) return fail(404, 40401, '分类不存在或已被删除')
      if (entryCount(row.code) > 0) {
        return fail(409, 40902, `分类「${row.name}」下仍有应用条目，请先迁移条目再删除`)
      }
      rows.splice(rows.indexOf(row), 1)
      // 级联清授权行
      for (const uid of Object.keys(grants)) {
        grants[Number(uid)] = grants[Number(uid)].filter((c) => c !== row.code)
      }
      return ok({ deleted: true })
    }
  }

  if (mGrants) {
    const userId = Number(mGrants[1])
    if (method === 'GET') return ok({ items: grants[userId] ?? [] })
    if (method === 'PUT') {
      const body = (init.body ?? {}) as Partial<{ category_codes: string[] }>
      const codes = Array.isArray(body.category_codes) ? body.category_codes.filter((c) => typeof c === 'string') : []
      const known = new Set(rows.map((r) => r.code))
      const unknown = codes.filter((c) => !known.has(c))
      if (unknown.length > 0) return fail(400, 40001, `未知分类编码：${unknown.slice(0, 5).join(', ')}`)
      grants[userId] = [...new Set(codes)]
      return ok({ items: grants[userId] })
    }
  }

  return null
}
