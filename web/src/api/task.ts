/**
 * 调度任务接口（任务分解-迭代6.md 契约 §7.4，挂 task:manage 权限点，数据范围=本人）。
 * - 他人任务 id 一律 40401（不暴露存在性）；启用中每用户 ≤20（第 21 个 40001 上限文案）。
 * - 立即运行 fire-and-forget：响应 {run_id, status:'running'}，前端行内轮询 runs 首行至终态。
 * - toggle/delete/run 返回体契约未约定，按 null 处理并由调用方刷新（T05 联调零依赖返回体）。
 */
import { apiRequest } from './http'
import type { TaskItem, TaskListOut, TaskRunGlobalItem, TaskRunGlobalPage, TaskRunPage, TaskRunStart, TaskUpsertIn } from '../types'

/** GET /tasks：本人任务列表（含 enabled_count/max_enabled 上限说明行数据） */
export function listTasks(): Promise<TaskListOut> {
  return apiRequest<TaskListOut>('/tasks')
}

/** GET /tasks/{id}：单任务全量（运行历史页标题取任务名；他人 40401） */
export function getTask(id: number): Promise<TaskItem> {
  return apiRequest<TaskItem>(`/tasks/${id}`)
}

/** POST /tasks：新建（enabled=false=草稿停用态不注册调度；entry 未 published / 超上限 → 40001） */
export function createTask(payload: TaskUpsertIn): Promise<TaskItem> {
  return apiRequest<TaskItem>('/tasks', { method: 'POST', body: payload })
}

/** PUT /tasks/{id}：全量替换（schedule 变更重算 next_run_at + reschedule） */
export function updateTask(id: number, payload: TaskUpsertIn): Promise<TaskItem> {
  return apiRequest<TaskItem>(`/tasks/${id}`, { method: 'PUT', body: payload })
}

/** POST /tasks/{id}/toggle：启停（启用过 ≤20 闸口 40001；停用清 disabled_reason） */
export function toggleTask(id: number, enabled: boolean): Promise<null> {
  return apiRequest<null>(`/tasks/${id}/toggle`, { method: 'POST', body: { enabled } })
}

/** DELETE /tasks/{id}：硬删任务定义（task_run 运行历史保留可查，D6-16） */
export function deleteTask(id: number): Promise<null> {
  return apiRequest<null>(`/tasks/${id}`, { method: 'DELETE' })
}

/** POST /tasks/{id}/run：手动立即运行（running 中 40903；owner 停用 40001 并联动停用） */
export function runTask(id: number): Promise<TaskRunStart> {
  return apiRequest<TaskRunStart>(`/tasks/${id}/run`, { method: 'POST' })
}

/** GET /tasks/{id}/runs：运行历史分页（started_at DESC + id DESC 稳定分页） */
export function listTaskRuns(id: number, page = 1, size = 20): Promise<TaskRunPage> {
  return apiRequest<TaskRunPage>(`/tasks/${id}/runs?page=${page}&size=${size}`)
}

/** GET /tasks/runs：运行记录中心（跨任务；本人范围；status/trigger 可选过滤） */
export function listAllRuns(
  filters: {
    status?: string
    trigger?: string
    page?: number
    size?: number
    /** B2：任务名 LIKE（列表 5397 条远超单页上限，搜索只能在服务端做） */
    q?: string
    order?: 'started_desc' | 'started_asc'
  } = {},
): Promise<TaskRunGlobalPage> {
  const qs = new URLSearchParams()
  if (filters.status) qs.set('status', filters.status)
  if (filters.trigger) qs.set('trigger', filters.trigger)
  if (filters.q) qs.set('q', filters.q)
  if (filters.order) qs.set('order', filters.order)
  qs.set('page', String(filters.page ?? 1))
  qs.set('size', String(filters.size ?? 20))
  return apiRequest<TaskRunGlobalPage>(`/tasks/runs?${qs.toString()}`)
}

/** GET /tasks/runs/{id}：单条运行详情（B4；详情页深链/刷新用，非本人 40401） */
export function getRun(runId: number): Promise<TaskRunGlobalItem> {
  return apiRequest<TaskRunGlobalItem>(`/tasks/runs/${runId}`)
}
