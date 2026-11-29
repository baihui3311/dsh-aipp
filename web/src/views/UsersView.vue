<script setup lang="ts">
/**
 * 用户管理页（迭代 5，/sys/users 点亮；PRD §5 用户页 + D5-15）：
 * 搜索（用户名/姓名）/状态筛选/分页表格 + 新建（UserFormDrawer 含角色勾选与初始密码策略提示）
 * + 编辑（姓名+角色分配全量覆盖）+ 启停（自停 40001）+ 重置密码（ResetPwdDialog 策略提示实时拉取）。
 * 越权直达：首接口 40301 统一错误面板；demo 菜单由服务端 catalog 过滤零特判。
 */
import { computed, onMounted, ref } from 'vue'
import { getPolicy } from '../api/admin'
import { ApiError } from '../api/http'
import { deptOverlay, listOrgOptions } from '../api/org'
import { approveUser, getUserDetail, listRoles, listUsers, rejectUser, updateUser } from '../api/user'
import { adminErrorText, adminTexts, describePwdPolicy } from '../components/admin/adminShared'
import ResetPwdDialog from '../components/admin/ResetPwdDialog.vue'
import UserCategoryDrawer from '../components/admin/UserCategoryDrawer.vue'
import UserFormDrawer from '../components/admin/UserFormDrawer.vue'
import UserDeptScopeDrawer from '../components/org/UserDeptScopeDrawer.vue'
import PageHead from '../components/page/PageHead.vue'
import RowMenu, { type RowMenuItem } from '../components/common/RowMenu.vue'
import { orgTexts } from '../components/org/orgShared'
import { useToast } from '../composables/useToast'
import { fmtDateTime } from '../utils/format'
import type { AdminUserDetail, AdminUserOut, OrgOption, Page, RoleOut } from '../types'

const t = adminTexts
const toast = useToast()

const keyword = ref('')
const status = ref('')
const items = ref<AdminUserOut[]>([])
const total = ref(0)
const page = ref(1)
const size = ref(20)
const loading = ref(false)
const loaded = ref(false)
const errorCode = ref<number | null>(null)

const roles = ref<RoleOut[]>([])
/** 密码策略描述句（实时拉取 getPolicy 动态拼装，策略保存后重开抽屉即新文案） */
const policyText = ref('')

// ===== 迭代 10（T18）：所属部门列 + 「部门与范围」抽屉（PRD §7.1/§7.1b） =====
const tx = orgTexts.users_ext
/** 部门下拉素材（/orgs/options，闸=user:manage；仅 active 部门） */
const deptOptions = ref<OrgOption[]>([])
/** mock 模式用户→部门覆盖表（real 模式恒空，dept_id 由接口回显） */
const overlay = ref<Record<number, number | null>>({})
/** 「部门与范围」抽屉目标用户 */
const deptScopeTarget = ref<AdminUserOut | null>(null)

/** 039：「企业应用分类授权」抽屉目标用户（allow-list 名单口径） */
const categoryTarget = ref<AdminUserOut | null>(null)

/** 用户生效部门 id（mock 覆盖表优先，real 取接口回显 dept_id） */
function effectiveDeptId(u: AdminUserOut): number | null {
  if (u.id in overlay.value) return overlay.value[u.id]
  return u.dept_id
}

function deptName(u: AdminUserOut): string {
  const id = effectiveDeptId(u)
  if (id === null) return tx.dept_unassigned
  return deptOptions.value.find((o) => o.id === id)?.name ?? tx.dept_unassigned
}

function onOpenDeptScope(user: AdminUserOut): void {
  deptScopeTarget.value = user
}

function onDeptScopeSaved(): void {
  deptScopeTarget.value = null
  void fetchUsers(page.value)
}

const drawerMode = ref<'create' | 'edit' | null>(null)
const drawerUser = ref<AdminUserDetail | null>(null)
const resetTarget = ref<AdminUserOut | null>(null)
const togglingId = ref<number | null>(null)

/**
 * 待审核总数（设计稿 P09：页头计数与筛选角标都要它）。
 * 只在首载与审核后刷一次，不随翻页/搜索重复请求——列表接口是分页体，拿不到全局状态计数。
 */
const pendingCount = ref(0)

async function fetchPendingCount(): Promise<void> {
  try {
    pendingCount.value = (await listUsers({ page: 1, size: 1, status: 'pending' })).total
  } catch {
    pendingCount.value = 0 // 计数失败不阻塞列表主流程
  }
}

async function fetchUsers(targetPage: number): Promise<void> {
  loading.value = true
  errorCode.value = null
  try {
    const data: Page<AdminUserOut> = await listUsers({
      page: targetPage,
      size: size.value,
      keyword: keyword.value.trim() || undefined,
      status: status.value || undefined,
    })
    items.value = data.items
    total.value = data.total
    page.value = data.page
    loaded.value = true
    overlay.value = deptOverlay()
  } catch (e) {
    errorCode.value = e instanceof ApiError ? e.code : -1
  } finally {
    loading.value = false
  }
}

function onSearch(): void {
  void fetchUsers(1)
}

async function refreshPolicyText(): Promise<void> {
  try {
    const p = await getPolicy()
    policyText.value = describePwdPolicy(p)
  } catch {
    // 策略拉取失败不阻塞用户管理主流程（提示文案缺省为空）
  }
}

function onCreate(): void {
  drawerUser.value = null
  drawerMode.value = 'create'
  void refreshPolicyText()
}

async function onEdit(user: AdminUserOut): Promise<void> {
  try {
    drawerUser.value = await getUserDetail(user.id)
    drawerMode.value = 'edit'
  } catch (e) {
    toast.show(adminErrorText(e instanceof ApiError ? e.code : -1), 'error')
  }
}

function onDrawerSaved(): void {
  drawerMode.value = null
  drawerUser.value = null
  void fetchUsers(page.value)
}

function onResetPwd(user: AdminUserOut): void {
  resetTarget.value = user
  void refreshPolicyText()
}

/** 审核操作（2026-10-07 注册审核批次）：approve/reject 均行内二次确认 */
const confirmApproveId = ref<number | null>(null)
const confirmRejectId = ref<number | null>(null)
const reviewingId = ref<number | null>(null)

async function onApprove(user: AdminUserOut): Promise<void> {
  if (reviewingId.value !== null) return
  reviewingId.value = user.id
  try {
    await approveUser(user.id)
    toast.show(t.users.approve_success, 'success')
    await Promise.all([fetchUsers(page.value), fetchPendingCount()])
  } catch (e) {
    toast.show(adminErrorText(e instanceof ApiError ? e.code : -1), 'error')
  } finally {
    reviewingId.value = null
    confirmApproveId.value = null
  }
}

async function onReject(user: AdminUserOut): Promise<void> {
  if (reviewingId.value !== null) return
  reviewingId.value = user.id
  try {
    await rejectUser(user.id)
    toast.show(t.users.reject_success, 'success')
    await Promise.all([fetchUsers(page.value), fetchPendingCount()])
  } catch (e) {
    toast.show(adminErrorText(e instanceof ApiError ? e.code : -1), 'error')
  } finally {
    reviewingId.value = null
    confirmRejectId.value = null
  }
}

/** 启停切换（自停由服务端 40001 拦截；停用行内二次确认） */
async function onToggleStatus(user: AdminUserOut): Promise<void> {
  if (togglingId.value !== null) return
  togglingId.value = user.id
  try {
    const next = user.status === 'active' ? 'disabled' : 'active'
    await updateUser(user.id, { status: next })
    toast.show(next === 'disabled' ? t.users.disable_success : t.users.enable_success, 'success')
    await fetchUsers(page.value)
  } catch (e) {
    toast.show(adminErrorText(e instanceof ApiError ? e.code : -1), 'error')
  } finally {
    togglingId.value = null
  }
}

const confirmDisableId = ref<number | null>(null)

/** 操作列溢出菜单（第 8 期，设计稿 P09：列内只留「编辑 · 数据权限」，其余收进 ···） */
function rowMenuItems(u: AdminUserOut): RowMenuItem[] {
  return [
    { key: 'cats', label: '分类授权' },
    { key: 'reset', label: t.users.btn_reset_pwd },
    u.status === 'active'
      ? { key: 'disable', label: t.users.btn_disable, danger: true }
      : { key: 'enable', label: t.users.btn_enable, disabled: togglingId.value === u.id },
  ]
}

function onRowMenu(key: string, u: AdminUserOut): void {
  if (key === 'cats') categoryTarget.value = u
  else if (key === 'reset') onResetPwd(u)
  else if (key === 'disable') confirmDisableId.value = u.id
  else if (key === 'enable') void onToggleStatus(u)
}

// ===== 迭代 11：每用户联网搜索开关（PUT /users/{id} 部分更新同通道） =====
const togglingWsId = ref<number | null>(null)

async function onToggleWebSearch(user: AdminUserOut): Promise<void> {
  if (togglingWsId.value !== null) return
  togglingWsId.value = user.id
  try {
    const next = !user.web_search_enabled
    await updateUser(user.id, { web_search_enabled: next })
    toast.show(next ? t.users.web_search_on_success : t.users.web_search_off_success, 'success')
    await fetchUsers(page.value)
  } catch (e) {
    toast.show(adminErrorText(e instanceof ApiError ? e.code : -1), 'error')
  } finally {
    togglingWsId.value = null
  }
}

/** 迭代 15（037）：每用户对话框显示开关（PUT /users/{id} 部分更新同通道） */
const togglingCiId = ref<number | null>(null)

async function onToggleChatInput(user: AdminUserOut): Promise<void> {
  if (togglingCiId.value !== null) return
  togglingCiId.value = user.id
  try {
    const next = !(user.chat_input_enabled !== false)
    await updateUser(user.id, { chat_input_enabled: next })
    toast.show(next ? t.users.chat_input_on_success : t.users.chat_input_off_success, 'success')
    await fetchUsers(page.value)
  } catch (e) {
    toast.show(adminErrorText(e instanceof ApiError ? e.code : -1), 'error')
  } finally {
    togglingCiId.value = null
  }
}

/** 停用二次确认「确认」：关闭确认条并执行停用 */
function onConfirmDisable(): void {
  const u = items.value.find((x) => x.id === confirmDisableId.value)
  confirmDisableId.value = null
  if (u) void onToggleStatus(u)
}

function rolesText(user: AdminUserOut): string {
  return user.roles.map((r) => r.name).join('、')
}

/** 总页数（至少 1 页；分页器常驻，数据多页可翻） */
const totalPages = computed(() => Math.max(1, Math.ceil(total.value / size.value)))

/** 每页条数切换：回第一页重查 */
function onSizeChange(e: Event): void {
  size.value = Number((e.target as HTMLSelectElement).value)
  void fetchUsers(1)
}

onMounted(() => {
  void fetchUsers(1)
  void fetchPendingCount()
  listRoles()
    .then((d) => {
      roles.value = d.items
    })
    .catch(() => {
      // 角色下拉数据失败不阻塞用户表格（编辑抽屉打开时会重试感知）
    })
  listOrgOptions()
    .then((d) => {
      deptOptions.value = d
    })
    .catch(() => {
      // 部门下拉素材失败不阻塞用户表格（部门列回退「未分配」文案）
    })
})
</script>

<template>
  <div class="flex flex-1 flex-col overflow-hidden bg-white">
    <PageHead :title="t.users.title" :desc="t.users.desc">
      <template #meta>
        <span v-if="loaded && errorCode === null" class="shrink-0 text-[12px] text-ink-faint">
          {{ t.users.subtitle_prefix }}{{ total }}{{ t.users.subtitle_suffix }}
        </span>
        <span
          v-if="loaded && errorCode === null && pendingCount > 0"
          class="shrink-0 rounded-full bg-[#fff6e5] px-2 py-0.5 text-[11px] font-medium text-[#b25e09]"
        >
          {{ t.users.status_pending }} {{ pendingCount }}
        </span>
      </template>
      <template #actions>
        <button
          v-if="errorCode === null"
          type="button"
          class="rounded-control bg-primary px-4 py-2 text-[13px] font-medium text-white transition-colors hover:bg-primary-hover"
          @click="onCreate"
        >
          {{ t.users.new_button }}
        </button>
      </template>
    </PageHead>

    <div class="min-h-0 flex-1 overflow-y-auto px-6 py-4">
      <div class="flex w-full flex-col gap-3">
        <!-- 首接口失败统一错误面板（40301 越权直达） -->
        <div
          v-if="errorCode !== null"
          class="flex flex-col items-center rounded-card border border-line bg-sidebar py-16"
        >
          <div class="text-body text-ink-secondary">{{ adminErrorText(errorCode) }}</div>
          <button
            type="button"
            class="mt-4 rounded-control border border-line bg-white px-5 py-2 text-[13px] text-ink-secondary transition-colors hover:border-primary hover:text-primary"
            @click="fetchUsers(1)"
          >
            {{ t.common.retry }}
          </button>
        </div>

        <template v-else>
          <!-- 筛选栏：搜索 + 状态 -->
          <div class="flex flex-wrap items-center gap-2">
            <input
              v-model="keyword"
              type="text"
              :placeholder="t.users.search_placeholder"
              class="w-56 rounded-control border border-line px-3 py-1.5 text-[13px] text-ink outline-none focus:border-primary"
              @keyup.enter="onSearch"
            />
            <select
              v-model="status"
              class="rounded-control border border-line bg-white px-2 py-1.5 text-[13px] text-ink outline-none focus:border-primary"
              @change="onSearch"
            >
              <option value="">{{ t.users.filter_status }}</option>
              <option value="pending">
                {{ t.users.filter_pending }}{{ pendingCount > 0 ? ` ${pendingCount}` : '' }}
              </option>
              <option value="active">{{ t.common.status_active }}</option>
              <option value="disabled">{{ t.common.status_disabled }}</option>
            </select>
            <button
              type="button"
              class="rounded-control bg-primary px-3 py-1.5 text-[13px] font-medium text-white transition-colors hover:bg-primary-hover disabled:opacity-50"
              :disabled="loading"
              @click="onSearch"
            >
              {{ t.common.search }}
            </button>
          </div>

          <div v-if="loading && !loaded" class="py-16 text-center text-body text-ink-faint">
            {{ t.common.loading }}
          </div>

          <div v-else-if="items.length === 0" class="py-16 text-center text-body text-ink-faint">
            {{ t.users.empty }}
          </div>

          <div v-else class="overflow-x-auto rounded-card border border-line" :class="loading ? 'opacity-60' : ''">
            <table class="tbl w-full whitespace-nowrap border-collapse text-[13px]">
              <thead>
                <tr class="bg-sidebar text-left text-[12px] text-ink-secondary">
                  <th class="px-3 py-2 font-medium">{{ t.users.col_username }}</th>
                  <th class="px-3 py-2 font-medium">{{ t.users.col_name }}</th>
                  <th class="px-3 py-2 font-medium text-[#6b3fd4]">集团</th>
                  <th class="px-3 py-2 font-medium text-[#157eec]">公司</th>
                  <th class="px-3 py-2 font-medium">{{ tx.col_dept }}</th>
                  <th class="px-3 py-2 font-medium">{{ t.users.col_roles }}</th>
                  <th class="px-3 py-2 font-medium">{{ t.users.col_status }}</th>
                  <th class="px-3 py-2 font-medium">{{ t.users.col_web_search }}</th>
                  <th class="px-3 py-2 font-medium">{{ t.users.col_chat_input }}</th>
                  <th class="px-3 py-2 font-medium">{{ t.users.col_last_login }}</th>
                  <th class="px-3 py-2 font-medium">{{ t.common.col_actions }}</th>
                </tr>
              </thead>
              <tbody>
                <tr
                  v-for="u in items"
                  :key="u.id"
                  class="border-t border-line"
                  :class="u.status === 'pending' ? 'bg-[#fff6e5]' : ''"
                >
                  <td class="px-3 py-2 font-mono text-[12px] text-ink">{{ u.username }}</td>
                  <td class="px-3 py-2 text-ink">{{ u.name }}</td>
                  <td class="px-3 py-2 text-[#6b3fd4]">{{ u.group_name ?? '—' }}</td>
                  <td class="px-3 py-2 text-[#157eec]">{{ u.company_name ?? '—' }}</td>
                  <td class="px-3 py-2 text-ink-secondary">{{ deptName(u) }}</td>
                  <td class="px-3 py-2 text-ink-secondary">{{ rolesText(u) }}</td>
                  <td class="px-3 py-2">
                    <span
                      class="rounded-full px-2 py-0.5 text-[11px] font-medium"
                      :class="u.status === 'active' ? 'bg-[#ecfdf3] text-[#12805c]' : u.status === 'pending' ? 'bg-[#fff6e5] text-[#b25e09]' : 'bg-muted text-ink-faint'"
                    >
                      {{ u.status === 'active' ? t.common.status_active : u.status === 'pending' ? t.users.status_pending : t.common.status_disabled }}
                    </span>
                  </td>
                  <td class="px-3 py-2">
                    <button
                      type="button"
                      role="switch"
                      :aria-checked="u.web_search_enabled"
                      class="relative h-5 w-9 rounded-full transition-colors disabled:opacity-50"
                      :class="u.web_search_enabled ? 'bg-primary' : 'bg-line-strong'"
                      :disabled="togglingWsId === u.id || u.status !== 'active'"
                      @click="onToggleWebSearch(u)"
                    >
                      <span
                        class="absolute top-0.5 h-4 w-4 rounded-full bg-white shadow transition-all"
                        :class="u.web_search_enabled ? 'left-[18px]' : 'left-0.5'"
                      />
                    </button>
                  </td>
                  <td class="px-3 py-2">
                    <button
                      type="button"
                      role="switch"
                      :aria-checked="u.chat_input_enabled !== false"
                      class="relative h-5 w-9 rounded-full transition-colors disabled:opacity-50"
                      :class="u.chat_input_enabled !== false ? 'bg-primary' : 'bg-line-strong'"
                      :disabled="togglingCiId === u.id || u.status !== 'active'"
                      @click="onToggleChatInput(u)"
                    >
                      <span
                        class="absolute top-0.5 h-4 w-4 rounded-full bg-white shadow transition-all"
                        :class="u.chat_input_enabled !== false ? 'left-[18px]' : 'left-0.5'"
                      />
                    </button>
                  </td>
                  <td class="whitespace-nowrap px-3 py-2 text-ink-secondary">
                    {{ u.last_login_at ? fmtDateTime(u.last_login_at) : t.users.never_login }}
                  </td>
                  <td class="whitespace-nowrap px-3 py-2 text-right">
                    <template v-if="u.status === 'pending'">
                      <!-- 行内二次确认（设计稿 P09：确认条落在本行操作列，不再挂在表格下方）。
                           操作列宽有限，这里只放「确认通过/确认拒绝」两个短按钮，完整后果说明走 title。 -->
                      <template v-if="confirmApproveId === u.id || confirmRejectId === u.id">
                        <button
                          type="button"
                          :class="[
                            'rounded-control px-3 py-1 text-[12px] font-medium text-white disabled:opacity-60',
                            confirmApproveId === u.id
                              ? 'bg-[#12805c] hover:bg-[#0e6b4d]'
                              : 'bg-[#c0342b] hover:bg-[#c0342b]',
                          ]"
                          :title="confirmApproveId === u.id ? t.users.approve_confirm : t.users.reject_confirm"
                          :disabled="reviewingId !== null"
                          @click="confirmApproveId === u.id ? onApprove(u) : onReject(u)"
                        >
                          {{ confirmApproveId === u.id ? t.users.btn_confirm_approve : t.users.btn_confirm_reject }}
                        </button>
                        <button
                          type="button"
                          class="ml-1 rounded-control border border-line bg-white px-3 py-1 text-[12px] text-ink-secondary hover:bg-sidebar"
                          @click="confirmApproveId = null; confirmRejectId = null"
                        >
                          {{ t.common.cancel }}
                        </button>
                      </template>
                      <template v-else>
                        <button
                          type="button"
                          class="rounded-control bg-[#12805c] px-3 py-1 text-[12px] font-medium text-white hover:bg-[#0e6b4d] disabled:opacity-60"
                          :disabled="reviewingId === u.id"
                          @click="confirmRejectId = null; confirmApproveId = u.id"
                        >
                          {{ t.users.btn_approve }}
                        </button>
                        <button
                          type="button"
                          class="ml-1 rounded-control border border-line bg-white px-3 py-1 text-[12px] text-ink-secondary hover:border-[#c0342b] hover:text-[#c0342b] disabled:opacity-60"
                          :disabled="reviewingId === u.id"
                          @click="confirmApproveId = null; confirmRejectId = u.id"
                        >
                          {{ t.users.btn_reject }}
                        </button>
                      </template>
                    </template>
                    <template v-else>
                    <button
                      type="button"
                      class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary"
                      @click="onEdit(u)"
                    >
                      {{ t.users.btn_edit }}
                    </button>
                    <button
                      type="button"
                      class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary"
                      @click="onOpenDeptScope(u)"
                    >
                      {{ tx.btn_dept_scope }}
                    </button>
                    <RowMenu :items="rowMenuItems(u)" @select="(k: string) => onRowMenu(k, u)" />
                    </template>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>

          <!-- 停用二次确认 -->
          <div
            v-if="confirmDisableId !== null"
            class="flex items-center gap-3 rounded-control border border-[#f5c2c7] bg-[#fef2f2] px-3 py-2"
          >
            <span class="flex-1 text-[12px] text-[#c0342b]">{{ t.users.disable_confirm }}</span>
            <button
              type="button"
              class="rounded-control bg-[#c0342b] px-3 py-1 text-[12px] font-medium text-white hover:bg-[#c0342b] disabled:opacity-60"
              :disabled="togglingId !== null"
              @click="onConfirmDisable"
            >
              {{ t.common.confirm }}
            </button>
            <button
              type="button"
              class="rounded-control border border-line bg-white px-3 py-1 text-[12px] text-ink-secondary hover:bg-sidebar"
              @click="confirmDisableId = null"
            >
              {{ t.common.cancel }}
            </button>
          </div>

          <!-- 分页（039b：页码+每页条数，数据多页常驻可翻；nowrap 后表格横向滚动，分页器不随表格横向滚出） -->
          <div
            v-if="loaded && items.length > 0"
            class="flex flex-wrap items-center gap-2 text-[13px] text-ink-secondary"
          >
            <span>{{ t.users.subtitle_prefix }}{{ total }}{{ t.users.subtitle_suffix }}</span>
            <div class="flex-1"></div>
            <button
              type="button"
              class="rounded-control border border-line bg-white px-3 py-1 transition-colors hover:border-primary hover:text-primary disabled:opacity-50"
              :disabled="page <= 1 || loading"
              @click="fetchUsers(page - 1)"
            >
              {{ t.audit.page_prev }}
            </button>
            <button
              v-for="p in totalPages"
              :key="p"
              type="button"
              class="min-w-[32px] rounded-control border px-2 py-1 transition-colors disabled:opacity-50"
              :class="p === page ? 'border-primary bg-primary-soft text-primary' : 'border-line bg-white hover:border-primary hover:text-primary'"
              :disabled="loading"
              @click="p !== page && fetchUsers(p)"
            >
              {{ p }}
            </button>
            <button
              type="button"
              class="rounded-control border border-line bg-white px-3 py-1 transition-colors hover:border-primary hover:text-primary disabled:opacity-50"
              :disabled="page >= totalPages || loading"
              @click="fetchUsers(page + 1)"
            >
              {{ t.audit.page_next }}
            </button>
            <label class="ml-1 flex items-center gap-1">
              每页
              <select
                class="rounded-control border border-line bg-white px-1.5 py-1 text-[13px] text-ink outline-none focus:border-primary"
                :value="size"
                @change="onSizeChange"
              >
                <option :value="20">20</option>
                <option :value="50">50</option>
                <option :value="100">100</option>
              </select>
              条
            </label>
          </div>
        </template>
      </div>
    </div>

    <!-- 新建/编辑抽屉 + 重置密码对话框 -->
    <UserFormDrawer
      v-if="drawerMode !== null"
      :mode="drawerMode"
      :user="drawerUser"
      :roles="roles"
      :policy-text="policyText"
      @close="drawerMode = null"
      @reset-pwd="drawerUser !== null && onResetPwd(drawerUser)"
      @saved="onDrawerSaved"
    />
    <ResetPwdDialog
      v-if="resetTarget !== null"
      :user="resetTarget"
      :policy-text="policyText"
      @close="resetTarget = null"
      @done="resetTarget = null"
    />
    <!-- 迭代 10（T18）：部门与数据范围抽屉（所属部门树形选择 + 数据范围 Tab） -->
    <UserDeptScopeDrawer
      v-if="deptScopeTarget !== null"
      :user="deptScopeTarget"
      :dept-options="deptOptions"
      :current-dept-id="effectiveDeptId(deptScopeTarget)"
      @close="deptScopeTarget = null"
      @saved="onDeptScopeSaved"
    />
    <!-- 039：企业应用分类授权抽屉（allow-list 名单口径；保存仅更新授权行） -->
    <UserCategoryDrawer
      v-if="categoryTarget !== null"
      :user-id="categoryTarget.id"
      :user-name="categoryTarget.name"
      @close="categoryTarget = null"
      @saved="categoryTarget = null"
    />
  </div>
</template>
