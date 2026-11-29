<script setup lang="ts">
/**
 * 角色管理页（迭代 5，/sys/roles 点亮；PRD §5 角色页 + D5-15）：
 * 角色表格（user_count/builtin 徽标）+ 新建/编辑（PUT extra='forbid' 仅 name/description，R5-13）
 * + 删除（内置 40303/有用户 40902 提示）+ PermissionMatrix 权限矩阵编辑器（按分组勾选，内置只读）
 * + 角色下用户查看（弹层，用户数据客户端按 role_ids 过滤）。
 * 越权直达：首接口 40301 统一错误面板；demo 菜单由服务端 catalog 过滤零特判。
 */
import { computed, onMounted, ref } from 'vue'
import { ApiError, BIZ } from '../api/http'
import { createRole, deleteRole, listPermissions, listRoles, listUsers, updateRole } from '../api/user'
import { listOrgOptions } from '../api/org'
import { adminErrorText, adminTexts } from '../components/admin/adminShared'
import PermissionMatrix from '../components/admin/PermissionMatrix.vue'
import PageHead from '../components/page/PageHead.vue'
import { useToast } from '../composables/useToast'
import type { AdminUserOut, OrgOption, PermissionOut, RoleOut } from '../types'

const t = adminTexts
const toast = useToast()

const items = ref<RoleOut[]>([])
const permissions = ref<PermissionOut[]>([])
const loading = ref(false)
const loaded = ref(false)
const errorCode = ref<number | null>(null)

// 新建/编辑表单态
const formOpen = ref(false)
const formMode = ref<'create' | 'edit'>('create')
const formRoleId = ref<number | null>(null)
const formCode = ref('')
const formName = ref('')
const formDescription = ref('')
// 042 组织限定（非 builtin 才可编辑；NULL=不限定）
const formGroupId = ref<number | null>(null)
const formCompanyId = ref<number | null>(null)
const orgOptions = ref<OrgOption[]>([])
const groupOptions = computed(() => orgOptions.value.filter((o) => o.level === 1))
const companyOptions = computed(() =>
  orgOptions.value.filter((o) => o.level === 2 && o.parent_id === formGroupId.value),
)
const formErrors = ref<Record<string, string>>({})
const formSaving = ref(false)

const matrixRole = ref<RoleOut | null>(null)
const deleteConfirmId = ref<number | null>(null)
const deleting = ref(false)

// 角色下用户查看
const usersDialogRole = ref<RoleOut | null>(null)
const usersDialogItems = ref<AdminUserOut[]>([])
const usersDialogLoading = ref(false)

async function fetchRoles(): Promise<void> {
  loading.value = true
  errorCode.value = null
  try {
    const data = await listRoles()
    items.value = data.items
    loaded.value = true
  } catch (e) {
    errorCode.value = e instanceof ApiError ? e.code : -1
  } finally {
    loading.value = false
  }
}

function openCreate(): void {
  formMode.value = 'create'
  formRoleId.value = null
  formCode.value = ''
  formName.value = ''
  formDescription.value = ''
  formErrors.value = {}
  formOpen.value = true
}

function openEdit(role: RoleOut): void {
  formMode.value = 'edit'
  formRoleId.value = role.id
  formCode.value = role.code
  formName.value = role.name
  formDescription.value = role.description ?? ''
  formGroupId.value = role.group_id ?? null
  formCompanyId.value = role.company_id ?? null
  formErrors.value = {}
  formOpen.value = true
}

function validateForm(): boolean {
  const errors: Record<string, string> = {}
  if (formMode.value === 'create') {
    const code = formCode.value.trim()
    if (code === '') errors.code = t.roles.v_code_required
    else if (code.length < 2 || code.length > 64) errors.code = t.roles.v_code_pattern
  }
  if (formName.value.trim() === '') errors.name = t.roles.v_name_required
  formErrors.value = errors
  return Object.keys(errors).length === 0
}

async function onSaveForm(): Promise<void> {
  if (formSaving.value || !validateForm()) return
  formSaving.value = true
  try {
    if (formMode.value === 'create') {
      const desc = formDescription.value.trim()
      await createRole({
        code: formCode.value.trim(),
        name: formName.value.trim(),
        ...(desc !== '' ? { description: desc } : {}),
        group_id: formGroupId.value,
        company_id: formCompanyId.value,
      })
      toast.show(t.roles.create_success, 'success')
    } else if (formRoleId.value !== null) {
      // PUT /roles/{id}：name/description + 042 组织限定（extra='forbid'，R5-13/D5-12）
      await updateRole(formRoleId.value, {
        name: formName.value.trim(),
        description: formDescription.value.trim(),
        group_id: formGroupId.value,
        company_id: formCompanyId.value,
      })
      toast.show(t.roles.update_success, 'success')
    }
    formOpen.value = false
    await fetchRoles()
  } catch (e) {
    if (e instanceof ApiError && e.code === BIZ.BAD_REQUEST) {
      formErrors.value = { form: e.message }
    } else {
      toast.show(adminErrorText(e instanceof ApiError ? e.code : -1), 'error')
    }
  } finally {
    formSaving.value = false
  }
}

async function onConfirmDelete(role: RoleOut): Promise<void> {
  if (deleting.value) return
  deleting.value = true
  try {
    await deleteRole(role.id)
    deleteConfirmId.value = null
    toast.show(t.roles.delete_success, 'success')
    await fetchRoles()
  } catch (e) {
    // 内置 40303 / 有用户 40902 按 code 分支文案
    toast.show(adminErrorText(e instanceof ApiError ? e.code : -1), 'error')
  } finally {
    deleting.value = false
  }
}

/** 删除二次确认「确认」入口（定位当前角色后执行） */
function onConfirmDeleteById(): void {
  const r = items.value.find((x) => x.id === deleteConfirmId.value)
  if (r) void onConfirmDelete(r)
}

function onOpenMatrix(role: RoleOut): void {
  matrixRole.value = role
}

function onMatrixSaved(): void {
  matrixRole.value = null
  void fetchRoles()
}

/** 角色下用户查看（拉用户数据客户端按 role_ids 过滤；管理端低频可接受） */
async function onShowUsers(role: RoleOut): Promise<void> {
  usersDialogRole.value = role
  usersDialogLoading.value = true
  usersDialogItems.value = []
  try {
    const data = await listUsers({ page: 1, size: 100 })
    usersDialogItems.value = data.items.filter((u) => u.roles.some((r) => r.id === role.id))
  } catch (e) {
    toast.show(adminErrorText(e instanceof ApiError ? e.code : -1), 'error')
  } finally {
    usersDialogLoading.value = false
  }
}

onMounted(async () => {
  try {
    orgOptions.value = await listOrgOptions()
  } catch {
    orgOptions.value = []
  }
  void fetchRoles()
  listPermissions()
    .then((d) => {
      permissions.value = d.items
    })
    .catch(() => {
      // 权限点数据失败不阻塞角色列表（矩阵打开时再感知）
    })
})
</script>

<template>
  <div class="flex flex-1 flex-col overflow-hidden bg-white">
    <PageHead :title="t.roles.title" :desc="t.roles.desc">
      <template #meta>
        <span v-if="loaded && errorCode === null" class="shrink-0 text-[12px] text-ink-faint">
          {{ t.roles.subtitle_prefix }}{{ items.length }}{{ t.roles.subtitle_suffix }}
        </span>
      </template>
      <template #actions>
        <button
          v-if="errorCode === null"
          type="button"
          class="rounded-control bg-primary px-4 py-2 text-[13px] font-medium text-white transition-colors hover:bg-primary-hover"
          @click="openCreate"
        >
          {{ t.roles.new_button }}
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
            @click="fetchRoles"
          >
            {{ t.common.retry }}
          </button>
        </div>

        <div v-else-if="loading && !loaded" class="py-16 text-center text-body text-ink-faint">
          {{ t.common.loading }}
        </div>

        <div v-else-if="items.length === 0" class="py-16 text-center text-body text-ink-faint">
          {{ t.roles.empty }}
        </div>

        <div v-else class="overflow-x-auto rounded-card border border-line">
          <table class="tbl w-full border-collapse text-[13px]">
            <thead>
              <tr class="bg-sidebar text-left text-[12px] text-ink-secondary">
                <th class="px-3 py-2 font-medium">{{ t.roles.col_name }}</th>
                <th class="px-3 py-2 font-medium">{{ t.roles.col_code }}</th>
                <th class="px-3 py-2 font-medium">{{ t.roles.col_description }}</th>
                <th class="px-3 py-2 font-medium text-[#6b3fd4]">集团</th>
                <th class="px-3 py-2 font-medium text-[#157eec]">公司</th>
                <th class="text-right px-3 py-2 font-medium">{{ t.roles.col_user_count }}</th>
                <th class="px-3 py-2 font-medium">{{ t.roles.col_builtin }}</th>
                <th class="px-3 py-2 font-medium">{{ t.common.col_actions }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="r in items" :key="r.id" class="border-t border-line">
                <td class="px-3 py-2 text-ink">{{ r.name }}</td>
                <td class="px-3 py-2 font-mono text-[12px] text-ink-secondary">{{ r.code }}</td>
                <td class="max-w-[240px] truncate px-3 py-2 text-ink-secondary">{{ r.description ?? '—' }}</td>
                <td class="px-3 py-2 text-[#6b3fd4]">{{ r.builtin ? '—' : (r.group_name ?? '不限') }}</td>
                <td class="px-3 py-2 text-[#157eec]">{{ r.builtin ? '—' : (r.company_name ?? '不限') }}</td>
                <td class="text-right px-3 py-2 text-ink">{{ r.user_count }}</td>
                <td class="px-3 py-2">
                  <span
                    class="rounded-full px-2 py-0.5 text-[11px] font-medium"
                    :class="r.builtin ? 'bg-primary-light text-primary' : 'bg-muted text-ink-faint'"
                  >
                    {{ r.builtin ? t.roles.builtin_badge : t.roles.custom_badge }}
                  </span>
                </td>
                <td class="whitespace-nowrap px-3 py-2">
                  <button
                    type="button"
                    class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary"
                    @click="openEdit(r)"
                  >
                    {{ t.roles.btn_edit }}
                  </button>
                  <button
                    type="button"
                    class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary"
                    @click="onOpenMatrix(r)"
                  >
                    {{ t.roles.btn_perms }}
                  </button>
                  <button
                    type="button"
                    class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary"
                    @click="onShowUsers(r)"
                  >
                    {{ t.roles.btn_users }}
                  </button>
                  <button
                    v-if="!r.builtin"
                    type="button"
                    class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-[#c0342b]"
                    @click="deleteConfirmId = r.id"
                  >
                    {{ t.roles.btn_delete }}
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        <!-- 删除二次确认 -->
        <div
          v-if="deleteConfirmId !== null"
          class="flex items-center gap-3 rounded-control border border-[#f5c2c7] bg-[#fef2f2] px-3 py-2"
        >
          <span class="flex-1 text-[12px] text-[#c0342b]">
            {{ t.roles.delete_confirm_prefix }}{{ items.find((x) => x.id === deleteConfirmId)?.name
            }}{{ t.roles.delete_confirm_suffix }}
          </span>
          <button
            type="button"
            class="rounded-control bg-[#c0342b] px-3 py-1 text-[12px] font-medium text-white hover:bg-[#c0342b] disabled:opacity-60"
            :disabled="deleting"
            @click="onConfirmDeleteById"
          >
            {{ t.common.confirm }}
          </button>
          <button
            type="button"
            class="rounded-control border border-line bg-white px-3 py-1 text-[12px] text-ink-secondary hover:bg-sidebar"
            @click="deleteConfirmId = null"
          >
            {{ t.common.cancel }}
          </button>
        </div>
      </div>
    </div>

    <!-- 新建/编辑表单弹层 -->
    <div v-if="formOpen" class="fixed inset-0 z-50 flex items-center justify-center bg-black/30 p-6" @click.self="formOpen = false">
      <div class="w-full max-w-[420px] rounded-card bg-white p-5 shadow-pop">
        <div class="text-body font-medium text-ink">
          {{ formMode === 'create' ? t.roles.drawer_title_create : t.roles.drawer_title_edit }}
        </div>
        <div class="mt-4">
          <label class="mb-1 block text-[13px] text-ink-secondary">{{ t.roles.field_code }}</label>
          <input
            v-model="formCode"
            type="text"
            :disabled="formMode === 'edit'"
            class="w-full rounded-control border border-line px-3 py-2 text-body text-ink outline-none transition-colors focus:border-primary disabled:bg-sidebar disabled:text-ink-faint"
          />
          <div class="mt-1 text-[11px] text-ink-faint">{{ t.roles.code_hint }}</div>
          <div v-if="formErrors.code" class="mt-1 text-[12px] text-[#c0342b]">{{ formErrors.code }}</div>
        </div>
        <div class="mt-3">
          <label class="mb-1 block text-[13px] text-ink-secondary">{{ t.roles.field_name }}</label>
          <input
            v-model="formName"
            type="text"
            class="w-full rounded-control border border-line px-3 py-2 text-body text-ink outline-none transition-colors focus:border-primary"
          />
          <div v-if="formErrors.name" class="mt-1 text-[12px] text-[#c0342b]">{{ formErrors.name }}</div>
        </div>
        <div class="mt-3">
          <label class="mb-1 block text-[13px] text-ink-secondary">{{ t.roles.field_description }}</label>
          <input
            v-model="formDescription"
            type="text"
            :placeholder="t.roles.description_placeholder"
            class="w-full rounded-control border border-line px-3 py-2 text-body text-ink outline-none transition-colors focus:border-primary"
          />
        </div>
        <!-- 042 组织限定（超级用户/内置角色不生效，行内灰显提示） -->
        <div class="mt-3">
          <label class="mb-1 block text-[13px] text-ink-secondary">所属集团 / 所属公司（不限=全集团可见）</label>
          <div class="flex gap-2">
            <select
              v-model="formGroupId"
              class="min-w-0 flex-1 rounded-control border border-line bg-white px-2 py-2 text-[12px] text-ink outline-none focus:border-primary disabled:bg-sidebar disabled:text-ink-faint"
              @change="formCompanyId = null"
            >
              <option :value="null">不限集团</option>
              <option v-for="g in groupOptions" :key="g.id" :value="g.id">{{ g.name }}</option>
            </select>
            <select
              v-model="formCompanyId"
              class="min-w-0 flex-1 rounded-control border border-line bg-white px-2 py-2 text-[12px] text-ink outline-none focus:border-primary disabled:bg-sidebar disabled:text-ink-faint"
              :disabled="formGroupId === null"
            >
              <option :value="null">不限公司</option>
              <option v-for="c in companyOptions" :key="c.id" :value="c.id">{{ c.name }}</option>
            </select>
          </div>
          <div class="mt-1 text-[11px] text-ink-faint">超级用户（内置角色）不受组织限定。</div>
        </div>
        <div v-if="formErrors.form" class="mt-3 rounded-control border border-[#f5c2c7] bg-[#fef2f2] px-3 py-2 text-[12px] text-[#c0342b]">
          {{ formErrors.form }}
        </div>
        <div class="mt-4 flex justify-end gap-2">
          <button
            type="button"
            class="rounded-control border border-line bg-white px-4 py-1.5 text-[13px] text-ink-secondary transition-colors hover:bg-sidebar"
            @click="formOpen = false"
          >
            {{ t.common.cancel }}
          </button>
          <button
            type="button"
            class="rounded-control bg-primary px-4 py-1.5 text-[13px] font-medium text-white transition-colors hover:bg-primary-hover disabled:opacity-60"
            :disabled="formSaving"
            @click="onSaveForm"
          >
            {{ formSaving ? t.common.saving : t.common.save }}
          </button>
        </div>
      </div>
    </div>

    <!-- 权限矩阵编辑器 -->
    <PermissionMatrix
      v-if="matrixRole !== null"
      :role="matrixRole"
      :roles="items"
      :permissions="permissions"
      @close="matrixRole = null"
      @switch-role="matrixRole = $event"
      @saved="onMatrixSaved"
    />

    <!-- 角色下用户查看弹层 -->
    <div
      v-if="usersDialogRole !== null"
      class="fixed inset-0 z-50 flex items-center justify-center bg-black/30 p-6"
      @click.self="usersDialogRole = null"
    >
      <div class="flex max-h-[70vh] w-full max-w-[480px] flex-col rounded-card bg-white shadow-pop">
        <div class="flex items-center justify-between border-b border-line px-5 py-3">
          <div class="text-body font-medium text-ink">
            {{ t.roles.users_dialog_title_prefix }}{{ usersDialogRole.name }}{{ t.roles.users_dialog_title_suffix }}
          </div>
          <button
            type="button"
            class="rounded-control px-2 py-1 text-[12px] text-ink-secondary transition-colors hover:bg-sidebar"
            @click="usersDialogRole = null"
          >
            {{ t.common.close }}
          </button>
        </div>
        <div class="min-h-0 flex-1 overflow-y-auto px-5 py-3">
          <div v-if="usersDialogLoading" class="py-10 text-center text-body text-ink-faint">{{ t.common.loading }}</div>
          <div v-else-if="usersDialogItems.length === 0" class="py-10 text-center text-body text-ink-faint">
            {{ t.roles.users_empty }}
          </div>
          <div
            v-for="u in usersDialogItems"
            :key="u.id"
            class="flex items-center justify-between border-b border-line py-2 text-[13px] last:border-b-0"
          >
            <span class="text-ink">{{ u.name }}</span>
            <span class="font-mono text-[12px] text-ink-faint">{{ u.username }}</span>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>
