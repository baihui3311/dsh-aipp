/** 用户 / 角色 / 权限点接口（契约 7.4/7.5）：迭代 1 占位页与验收备用；
 *  迭代 5（D5-15）补齐 8 个写操作封装 + 详情读取，支撑用户页/角色页点亮。 */
import { apiRequest } from './http'
import type {
  AdminUserDetail,
  AdminUserOut,
  Page,
  PermissionOut,
  RoleCreatePayload,
  RoleOut,
  RoleUpdatePayload,
  UserCreatePayload,
  UserUpdatePayload,
} from '../types'

export interface ListUsersParams {
  page?: number
  size?: number
  keyword?: string
  status?: string
}

function toQuery(params: Record<string, string | number | undefined>): string {
  const search = new URLSearchParams()
  Object.entries(params).forEach(([key, value]) => {
    if (value !== undefined && value !== '') search.set(key, String(value))
  })
  const s = search.toString()
  return s ? `?${s}` : ''
}

/** GET /users（需 user:manage 权限点） */
export function listUsers(params: ListUsersParams = {}): Promise<Page<AdminUserOut>> {
  return apiRequest<Page<AdminUserOut>>(
    `/users${toQuery({
      page: params.page,
      size: params.size,
      keyword: params.keyword,
      status: params.status,
    })}`,
  )
}

/** GET /users/{id}（需 user:manage 权限点） */
export function getUser(id: number): Promise<AdminUserOut> {
  return apiRequest<AdminUserOut>(`/users/${id}`)
}

/** GET /roles（需 role:manage 权限点） */
export function listRoles(): Promise<{ items: RoleOut[] }> {
  return apiRequest<{ items: RoleOut[] }>('/roles')
}

/** GET /permissions（需 role:manage 权限点；响应结构以 T05 联调为准） */
export function listPermissions(): Promise<{ items: PermissionOut[] }> {
  return apiRequest<{ items: PermissionOut[] }>('/permissions')
}

// ===== 迭代 5：用户/角色页写操作封装（D5-15 缺口，后端接口迭代 1 已验收在线） =====

/** GET /users/{id}（单用户详情，额外含 role_ids，契约 7.4） */
export function getUserDetail(id: number): Promise<AdminUserDetail> {
  return apiRequest<AdminUserDetail>(`/users/${id}`)
}

/** POST /users（用户名重复 40901；密码按策略表校验 40001 且文案含当前策略，D5-2） */
export function createUser(payload: UserCreatePayload): Promise<AdminUserOut> {
  return apiRequest<AdminUserOut>('/users', { method: 'POST', body: payload })
}

/** PUT /users/{id}（部分更新 name/status；自停 40001） */
export function updateUser(id: number, payload: UserUpdatePayload): Promise<AdminUserOut> {
  return apiRequest<AdminUserOut>(`/users/${id}`, { method: 'PUT', body: payload })
}

/** PUT /users/{id}/roles（角色分配全量覆盖式） */
export function assignUserRoles(id: number, roleIds: number[]): Promise<AdminUserOut> {
  return apiRequest<AdminUserOut>(`/users/${id}/roles`, { method: 'PUT', body: { role_ids: roleIds } })
}

/** PUT /users/{id}/password（管理员重置：must_change_pwd=1 且 token_version+1；按策略表校验 40001） */
export function resetUserPassword(id: number, newPassword: string): Promise<null> {
  return apiRequest<null>(`/users/${id}/password`, { method: 'PUT', body: { new_password: newPassword } })
}

/** POST /users/{id}/approve（审核通过自注册用户：pending→active；非 pending 40001） */
export function approveUser(id: number): Promise<{ id: number; status: string }> {
  return apiRequest(`/users/${id}/approve`, { method: 'POST' })
}

/** DELETE /users/{id}（拒绝自注册用户：删 pending 行；非 pending 40001） */
export function rejectUser(id: number): Promise<{ id: number; status: string }> {
  return apiRequest(`/users/${id}`, { method: 'DELETE' })
}

/** GET /roles/{id}（角色详情，含 permission_ids） */
export function getRole(id: number): Promise<RoleOut> {
  return apiRequest<RoleOut>(`/roles/${id}`)
}

/** POST /roles（code 保存后不可改；重名 40901） */
export function createRole(payload: RoleCreatePayload): Promise<RoleOut> {
  return apiRequest<RoleOut>('/roles', { method: 'POST', body: payload })
}

/** PUT /roles/{id}（code 不可改，仅 name/description；extra='forbid' 未定义字段 40001，R5-13） */
export function updateRole(id: number, payload: RoleUpdatePayload): Promise<RoleOut> {
  return apiRequest<RoleOut>(`/roles/${id}`, { method: 'PUT', body: payload })
}

/** DELETE /roles/{id}（内置 40303；有用户 40902） */
export function deleteRole(id: number): Promise<null> {
  return apiRequest<null>(`/roles/${id}`, { method: 'DELETE' })
}

/** PUT /roles/{id}/permissions（权限点装配全量覆盖式；r_admin 40303） */
export function assignRolePermissions(id: number, permissionIds: number[]): Promise<RoleOut> {
  return apiRequest<RoleOut>(`/roles/${id}/permissions`, {
    method: 'PUT',
    body: { permission_ids: permissionIds },
  })
}

// ===== 用户偏好（ADK 对照 get_user_state；024 DDL user_profile 表） =====

/** 偏好条目（key 满足 ^[a-z][a-z0-9_]{0,63}$；value 非空字符串 ≤4000 字） */
export interface UserPrefItem {
  key: string
  value: unknown
  updated_at: string
}

/** GET /users/me/preferences：本人偏好列表（仅登录即可，无 user:manage 要求） */
export function listMyPreferences(): Promise<{ items: UserPrefItem[] }> {
  return apiRequest<{ items: UserPrefItem[] }>('/users/me/preferences')
}

/** PUT /users/me/preferences：本人偏好合并更新（upsert，未提及键保留；非法 key/超限 40001） */
export function updateMyPreferences(
  prefs: Record<string, string>,
): Promise<{ items: UserPrefItem[] }> {
  return apiRequest<{ items: UserPrefItem[] }>('/users/me/preferences', {
    method: 'PUT',
    body: { prefs },
  })
}
