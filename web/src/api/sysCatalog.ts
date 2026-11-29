/**
 * 分类管理接口封装（039，/sys/categories + /users/{id}/category-grants；全部挂 catalog:manage）。
 * - CRUD/列表：apiRequest 常规通道；导入走 multipart FormData 单独 fetch（同 kb.ts 先例），
 *   mock 模式经 devMockTransport 桥传文件摘要；模板下载真实模式 fetch blob。
 * - 错误按 code 分支（禁按 message）：40001 参数 / 40901 重名 / 40902 有条目阻断删除 / 40401 不存在。
 */
import { ApiError, BIZ, apiRequest, devMockTransport, tokenStore } from './http'

/** 分类管理行（服务端 list_categories 输出，含停用与条目计数） */
export interface AdminCategory {
  id: number
  code: string
  name: string
  icon_svg: string
  sort: number
  group_code: string | null
  /** 042 组织限定（NULL=全集团可见；名称由后端批量补齐） */
  group_id?: number | null
  company_id?: number | null
  group_name?: string | null
  company_name?: string | null
  enabled: boolean
  entry_count: number
}

export interface CategoryImportResult {
  created: number
  updated: number
  skipped: string[]
}

export function listAdminCategories(): Promise<{ items: AdminCategory[] }> {
  return apiRequest<{ items: AdminCategory[] }>('/sys/categories')
}

export function createCategory(payload: {
  name: string
  group_code: string | null
  sort: number
  icon_svg?: string | null
  group_id?: number | null
  company_id?: number | null
}): Promise<{ id: number; code: string; name: string }> {
  return apiRequest('/sys/categories', { method: 'POST', body: payload })
}

export function updateCategory(
  id: number,
  payload: {
    name?: string
    group_code?: string | null
    sort?: number
    icon_svg?: string | null
    enabled?: boolean
    group_id?: number | null
    company_id?: number | null
    org_set?: boolean
  },
): Promise<AdminCategory> {
  return apiRequest(`/sys/categories/${id}`, { method: 'PUT', body: payload })
}

export function deleteCategory(id: number): Promise<{ deleted: boolean }> {
  return apiRequest(`/sys/categories/${id}`, { method: 'DELETE' })
}

/**
 * POST /sys/categories/import：xlsx 批量导入（按名称 upsert）。
 * 真实模式 FormData 单独 fetch；mock 模式桥传文件摘要。
 */
export async function importCategories(file: File): Promise<CategoryImportResult> {
  const mocked = await devMockTransport('/sys/categories/import', {
    method: 'POST',
    body: { file_name: file.name, file_size_bytes: file.size },
    accessToken: tokenStore.access,
  })
  if (mocked !== null) {
    if (mocked.body.code !== 0) {
      throw new ApiError(mocked.body.code, mocked.body.message, mocked.status, mocked.body.data)
    }
    return mocked.body.data as CategoryImportResult
  }
  const form = new FormData()
  form.append('file', file)
  let res: Response
  try {
    res = await fetch('/api/v1/sys/categories/import', {
      method: 'POST',
      headers: tokenStore.access ? { Authorization: `Bearer ${tokenStore.access}` } : {},
      body: form,
    })
  } catch {
    throw new ApiError(-1, '网络异常，请检查连接后重试', 0)
  }
  let body: { code?: number; message?: string; data?: unknown }
  try {
    body = (await res.json()) as { code?: number; message?: string; data?: unknown }
  } catch {
    const message = res.status >= 500 ? '服务暂不可用，请稍后重试' : '服务响应格式异常'
    throw new ApiError(BIZ.INTERNAL, message, res.status)
  }
  if (typeof body.code !== 'number') {
    throw new ApiError(BIZ.INTERNAL, '服务响应格式异常', res.status)
  }
  if (body.code !== 0) {
    throw new ApiError(body.code, body.message ?? '', res.status, body.data ?? null)
  }
  return body.data as CategoryImportResult
}

/**
 * GET /sys/categories/import-template：下载导入模板。
 * 真实模式=后端 openpyxl 生成的 xlsx；mock 模式（fetch 404/无后端）回落前端拼 CSV（BOM，Excel 可开）。
 */
export async function downloadImportTemplate(): Promise<{ blob: Blob; filename: string }> {
  try {
    const res = await fetch('/api/v1/sys/categories/import-template', {
      headers: tokenStore.access ? { Authorization: `Bearer ${tokenStore.access}` } : {},
    })
    if (res.ok) {
      const blob = await res.blob()
      return { blob, filename: '分类导入模板.xlsx' }
    }
  } catch {
    // 回落 CSV
  }
  const csv = '\uFEFF分组,分类名称,排序\nAI大脑,示例AI分类,1\n业务分类,示例业务分类,2'
  return { blob: new Blob([csv], { type: 'text/csv;charset=utf-8' }), filename: '分类导入模板.csv' }
}

// ---------- 用户分类授权（039；allow-list 口径） ----------

/** GET /users/{id}/category-grants：授权 code 列表 */
export function getUserCategoryGrants(userId: number): Promise<{ items: string[] }> {
  return apiRequest(`/users/${userId}/category-grants`)
}

/** PUT /users/{id}/category-grants：全量覆盖（空列表=清空=可见全部分类） */
export function setUserCategoryGrants(userId: number, categoryCodes: string[]): Promise<{ items: string[] }> {
  return apiRequest(`/users/${userId}/category-grants`, {
    method: 'PUT',
    body: { category_codes: categoryCodes },
  })
}
