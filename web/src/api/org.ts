/**
 * 组织树接口封装（迭代 10，契约 §7.2；全挂 org:manage，/orgs/options 闸=user:manage）。
 * T17 空壳 → T18 实装（views/OrgManageView.vue + UsersView 部门列/部门范围抽屉）。
 * 错误码：40001 删除保护（message/data 含数量）/移动成环/dept 非法、40401 id 不存在、40901 code 唯一冲突（§7.1）。
 *
 * mock 双模式说明：封盘的 mock/index.ts 既有用户接口不持久 dept_id（T17 边界外资产零改动铁律），
 * 故挂接关系在 mock 侧由 iter10_org 模块内镜像（mockMirrorUserDept）——与 kb.ts/admin.ts
 * 既有 mock 分支先例同口径；real 模式纯走后端，镜像恒为空表。
 */
import { ApiError, apiRequest, devMockOrg } from './http'
import { updateUser } from './user'
import type {
  AdminUserOut,
  OrgCreateIn,
  OrgMoveIn,
  OrgNode,
  OrgOption,
  OrgStatusIn,
  OrgUpdateIn,
  OrgUserItem,
} from '../types'

/** GET /orgs/tree：全树一次返回（部门量级 ≤500 不分页） */
export function listOrgTree(): Promise<OrgNode[]> {
  return apiRequest<OrgNode[]>('/orgs/tree')
}

/** POST /orgs：新建部门（code 同租户唯一 40901；parent 不存在 40401） */
export function createOrg(payload: OrgCreateIn): Promise<OrgNode> {
  return apiRequest<OrgNode>('/orgs', { method: 'POST', body: payload })
}

/** PUT /orgs/{id}：编辑（部分更新；审计 org.update） */
export function updateOrg(id: number, payload: OrgUpdateIn): Promise<OrgNode> {
  return apiRequest<OrgNode>(`/orgs/${id}`, { method: 'PUT', body: payload })
}

/** PUT /orgs/{id}/move：移动（成环检测 40001；new_parent_id=null 移到根；审计 org.move） */
export function moveOrg(id: number, payload: OrgMoveIn): Promise<OrgNode> {
  return apiRequest<OrgNode>(`/orgs/${id}/move`, { method: 'PUT', body: payload })
}

/** PUT /orgs/{id}/status：启停（停用仅灰显不删数据；审计 org.disable） */
export function updateOrgStatus(id: number, payload: OrgStatusIn): Promise<OrgNode> {
  return apiRequest<OrgNode>(`/orgs/${id}/status`, { method: 'PUT', body: payload })
}

/** DELETE /orgs/{id}：删除（有子部门或有用户挂接 → 40001 detail 含数量；审计 org.delete） */
export function deleteOrg(id: number): Promise<{ deleted: boolean }> {
  return apiRequest<{ deleted: boolean }>(`/orgs/${id}`, { method: 'DELETE' })
}

/** GET /orgs/{id}/users：选中部门用户列（PRD §7.1 UI 契约） */
export function listOrgUsers(id: number): Promise<OrgUserItem[]> {
  return apiRequest<OrgUserItem[]>(`/orgs/${id}/users`)
}

/** GET /orgs/options：用户编辑页部门下拉素材（闸=user:manage；仅 active 部门） */
export function listOrgOptions(): Promise<OrgOption[]> {
  return apiRequest<OrgOption[]>('/orgs/options')
}

/**
 * 挂接/移出用户部门（契约 §7.2 既有扩展 PUT /users/{id} +dept_id；dept 须存在且 active，40001）。
 * mock 模式追加模块内镜像（封盘 mock/index.ts 用户接口不持久 dept_id 的边界补救，见文件头）。
 */
export async function assignUserDept(userId: number, deptId: number | null): Promise<AdminUserOut> {
  const out = await updateUser(userId, { dept_id: deptId })
  const org = devMockOrg()
  if (org !== null) {
    const err = org.mockMirrorUserDept(userId, deptId)
    if (err !== null) throw new ApiError(err.code, err.message, err.status)
  }
  return out
}

/**
 * 用户→部门挂接覆盖表：real 模式恒空（dept_id 由后端 listUsers 回显）；
 * mock 模式返回模块内镜像（UsersView 部门列与候选计算的 mock 侧真源）。
 */
export function deptOverlay(): Record<number, number | null> {
  const org = devMockOrg()
  return org !== null ? org.mockDeptOverlay() : {}
}
