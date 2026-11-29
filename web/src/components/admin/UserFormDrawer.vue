<script setup lang="ts">
/**
 * 用户新建/编辑抽屉（迭代 5，PRD §5 用户页；第 12 期按设计稿 P09b 重排）：
 * - 新建：用户名/姓名/初始密码（策略提示实时拉取）/角色 → POST /users（40901 重名、40001 弱密码行内明细）
 * - 编辑：姓名 + 组织 + 角色与两个开关 → PUT /users/{id} + PUT /users/{id}/roles（全量覆盖式）
 * - 字段按 身份 / 组织 / 权限与开关 / 数据权限 四组排布，组间用分隔线（不用小标题）；
 *   每个开关下方常驻一行灰底说明；数据权限只读展示 + 指向对话内 save_data_scope 调整，
 *   不在管理页里改（避免与对话链路两套写入口径打架）
 * - 底部动作右靠：取消 · 重置密码（危险色，仅编辑）· 保存
 * 密码类 40001 行内展示服务端 message（契约 7.1：文案含当前策略动态描述，D5-2 特许）。
 */
import { computed, onMounted, ref } from 'vue'
import { ApiError, BIZ } from '../../api/http'
import { listOrgOptions } from '../../api/org'
import { listUserDataScopes } from '../../api/scope'
import { assignUserRoles, createUser, updateUser } from '../../api/user'
import { useToast } from '../../composables/useToast'
import ToggleSwitch from '../common/ToggleSwitch.vue'
import type { AdminUserDetail, DataScopeBinding, OrgOption, RoleOut } from '../../types'
import { adminErrorText, adminTexts } from './adminShared'

const props = defineProps<{
  mode: 'create' | 'edit'
  /** 编辑模式的当前用户（含 role_ids） */
  user: AdminUserDetail | null
  roles: RoleOut[]
  /** 密码策略描述句（由 describePwdPolicy 动态拼装） */
  policyText: string
}>()
const emit = defineEmits<{ close: []; saved: []; 'reset-pwd': [] }>()

const t = adminTexts
const toast = useToast()

const username = ref(props.mode === 'edit' ? (props.user?.username ?? '') : '')
const name = ref(props.mode === 'edit' ? (props.user?.name ?? '') : '')
const password = ref('')
const checkedRoleIds = ref<number[]>(props.mode === 'edit' ? [...(props.user?.role_ids ?? [])] : [])
/** 两个逐人开关（PUT /users/{id} 的 web_search_enabled / chat_input_enabled） */
const webSearch = ref(props.user?.web_search_enabled ?? false)
const chatInput = ref(props.user?.chat_input_enabled ?? true)
const fieldErrors = ref<Record<string, string>>({})
const saving = ref(false)

/** 数据权限（只读）：无权或无绑定都不占位 */
const scopeBindings = ref<DataScopeBinding[]>([])
const scopeDenied = ref(false)

// ---------- 042 三级组织级联（集团→公司→部门；集团/公司为推导展示，提交仅 dept_id） ----------
const orgOptions = ref<OrgOption[]>([])
const selGroupId = ref<number | null>(null)
const selCompanyId = ref<number | null>(null)
const selDeptId = ref<number | null>(null)

const groupOptions = computed(() => orgOptions.value.filter((o) => o.level === 1))
const companyOptions = computed(() =>
  orgOptions.value.filter((o) => o.level === 2 && o.parent_id === selGroupId.value),
)
const deptOptions = computed(() =>
  orgOptions.value.filter((o) => o.level === 3 && o.parent_id === selCompanyId.value),
)

function onGroupChange(): void {
  selCompanyId.value = null
  selDeptId.value = null
}
function onCompanyChange(): void {
  selDeptId.value = null
}

onMounted(async () => {
  try {
    orgOptions.value = await listOrgOptions()
  } catch {
    orgOptions.value = []
  }
  // 编辑模式：按用户部门反填三级
  const deptId = props.user?.dept_id ?? null
  if (deptId !== null) {
    selDeptId.value = deptId
    const dept = orgOptions.value.find((o) => o.id === deptId)
    if (dept) {
      const comp = orgOptions.value.find((o) => o.id === dept.parent_id)
      selCompanyId.value = comp?.id ?? null
      if (comp) selGroupId.value = comp.parent_id ?? null
    }
  }
  // 数据权限只读展示：无 scope:manage 时静默收起（不弹错误、不占位）
  if (props.mode === 'edit' && props.user) {
    try {
      scopeBindings.value = await listUserDataScopes(props.user.id)
    } catch {
      scopeBindings.value = []
      scopeDenied.value = true
    }
  }
})

const USERNAME_RE = /^[A-Za-z0-9._-]{2,64}$/

const title = computed(() => (props.mode === 'create' ? t.users.drawer_title_create : t.users.drawer_title_edit))

function toggleRole(id: number): void {
  const idx = checkedRoleIds.value.indexOf(id)
  if (idx >= 0) checkedRoleIds.value.splice(idx, 1)
  else checkedRoleIds.value.push(id)
}

/** 数据权限摘要（只读）：按数据源聚合，展示绑了几类范围 */
const scopeSummary = computed(() =>
  scopeBindings.value.map((b) => ({
    label: b.datasource_code,
    text: `${b.scope_type === 'stock' ? '仓库' : b.scope_type === 'dept' ? '部门' : b.scope_type} · ${b.scope_values.length} 项`,
  })),
)

function validate(): boolean {
  const errors: Record<string, string> = {}
  if (props.mode === 'create') {
    if (username.value.trim() === '') errors.username = t.users.v_username_required
    else if (!USERNAME_RE.test(username.value.trim())) errors.username = t.users.v_username_pattern
    if (password.value === '') errors.password = t.users.v_password_required
  }
  if (name.value.trim() === '') errors.name = t.users.v_name_required
  fieldErrors.value = errors
  return Object.keys(errors).length === 0
}

async function onSave(): Promise<void> {
  if (saving.value || !validate()) return
  saving.value = true
  try {
    if (props.mode === 'create') {
      await createUser({
        username: username.value.trim(),
        name: name.value.trim(),
        password: password.value,
        role_ids: [...checkedRoleIds.value],
        dept_id: selDeptId.value,
      })
      toast.show(t.users.create_success, 'success')
    } else if (props.user) {
      await updateUser(props.user.id, {
        name: name.value.trim(),
        dept_id: selDeptId.value,
        web_search_enabled: webSearch.value,
        chat_input_enabled: chatInput.value,
      })
      await assignUserRoles(props.user.id, [...checkedRoleIds.value])
      toast.show(t.users.update_success, 'success')
    }
    emit('saved')
  } catch (e) {
    if (e instanceof ApiError && e.code === BIZ.BAD_REQUEST) {
      // 密码类/参数类 40001 行内明细（服务端 message 含当前策略描述，D5-2 特许）
      fieldErrors.value = { form: e.message }
    } else {
      toast.show(adminErrorText(e instanceof ApiError ? e.code : -1), 'error')
    }
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <div class="fixed inset-0 z-50 flex justify-end bg-black/30" @click.self="emit('close')">
    <div class="drawer">
      <div class="flex items-center justify-between border-b border-line px-5 py-4">
        <div class="text-body font-medium text-ink">{{ title }}</div>
        <button
          type="button"
          class="rounded-control px-2 py-1 text-[12px] text-ink-secondary transition-colors hover:bg-sidebar"
          @click="emit('close')"
        >
          {{ t.common.close }}
        </button>
      </div>

      <!-- 四组字段（P09b）：身份 / 组织 / 权限与开关 / 数据权限，组间用分隔线代替小标题 -->
      <div class="min-h-0 flex-1 overflow-y-auto px-5 py-4">
        <!-- ① 身份 -->
        <div v-if="mode === 'create'" class="mb-4">
          <label class="mb-1 block text-[13px] text-ink-secondary">{{ t.users.field_username }}</label>
          <input
            v-model="username"
            type="text"
            class="w-full rounded-control border border-line px-3 py-2 text-body text-ink outline-none transition-colors focus:border-primary"
          />
          <div class="mt-1 text-[11px] text-ink-faint">{{ t.users.username_hint }}</div>
          <div v-if="fieldErrors.username" class="mt-1 text-[12px] text-[#c0342b]">{{ fieldErrors.username }}</div>
        </div>
        <div class="mb-4">
          <label class="mb-1 block text-[13px] text-ink-secondary">{{ t.users.field_name }}</label>
          <input
            v-model="name"
            type="text"
            class="w-full rounded-control border border-line px-3 py-2 text-body text-ink outline-none transition-colors focus:border-primary"
          />
          <div v-if="fieldErrors.name" class="mt-1 text-[12px] text-[#c0342b]">{{ fieldErrors.name }}</div>
        </div>
        <div v-if="mode === 'create'" class="mb-4">
          <label class="mb-1 block text-[13px] text-ink-secondary">{{ t.users.field_password }}</label>
          <input
            v-model="password"
            type="password"
            autocomplete="new-password"
            class="w-full rounded-control border border-line px-3 py-2 text-body text-ink outline-none transition-colors focus:border-primary"
          />
          <div class="mt-1 text-[11px] text-ink-faint">{{ t.users.pwd_policy_prefix }}{{ policyText }}</div>
          <div v-if="fieldErrors.password" class="mt-1 text-[12px] text-[#c0342b]">{{ fieldErrors.password }}</div>
        </div>

        <!-- ② 组织 -->
        <div class="mt-4 border-t border-line pt-4">
          <label class="mb-1 block text-[13px] text-ink-secondary">所属组织（集团 / 公司 / 部门）</label>
          <div class="flex gap-2">
            <select
              v-model="selGroupId"
              class="min-w-0 flex-1 rounded-control border border-line bg-white px-2 py-2 text-[12px] text-ink outline-none focus:border-primary"
              @change="onGroupChange"
            >
              <option :value="null">全部集团</option>
              <option v-for="g in groupOptions" :key="g.id" :value="g.id">{{ g.name }}</option>
            </select>
            <select
              v-model="selCompanyId"
              class="min-w-0 flex-1 rounded-control border border-line bg-white px-2 py-2 text-[12px] text-ink outline-none focus:border-primary"
              :disabled="selGroupId === null"
              @change="onCompanyChange"
            >
              <option :value="null">全部公司</option>
              <option v-for="c in companyOptions" :key="c.id" :value="c.id">{{ c.name }}</option>
            </select>
            <select
              v-model="selDeptId"
              class="min-w-0 flex-1 rounded-control border border-line bg-white px-2 py-2 text-[12px] text-ink outline-none focus:border-primary"
              :disabled="selCompanyId === null"
            >
              <option :value="null">全部部门</option>
              <option v-for="d in deptOptions" :key="d.id" :value="d.id">{{ d.name }}</option>
            </select>
          </div>
          <div class="mt-1 text-[11px] text-ink-faint">集团/公司由所选部门自动带出；用户保留到部门级。</div>
        </div>

        <!-- ③ 权限与开关 -->
        <div class="mt-4 border-t border-line pt-4">
          <label class="mb-1 block text-[13px] text-ink-secondary">{{ t.users.field_roles }}</label>
          <div v-if="roles.length === 0" class="text-[12px] text-ink-faint">{{ t.users.roles_empty }}</div>
          <label
            v-for="r in roles"
            :key="r.id"
            class="flex cursor-pointer items-center gap-2 rounded-control px-2 py-1.5 text-body text-ink transition-colors hover:bg-sidebar"
          >
            <input
              type="checkbox"
              class="h-3.5 w-3.5 accent-primary"
              :checked="checkedRoleIds.includes(r.id)"
              @change="toggleRole(r.id)"
            />
            <span>{{ r.name }}</span>
            <span class="text-[11px] text-ink-faint">{{ r.code }}</span>
          </label>

          <!-- 两个逐人开关：一律在下方带一行灰底说明（P09b） -->
          <div class="mt-3 space-y-2">
            <div class="flex items-center gap-3">
              <div class="min-w-0 flex-1">
                <div class="text-[13px] text-ink">{{ t.users.field_web_search }}</div>
                <div class="mt-0.5 rounded-control bg-muted px-2 py-1 text-[11px] leading-4 text-ink-faint">
                  {{ t.users.note_web_search }}
                </div>
              </div>
              <ToggleSwitch v-model="webSearch" />
            </div>
            <div class="flex items-center gap-3">
              <div class="min-w-0 flex-1">
                <div class="text-[13px] text-ink">{{ t.users.field_chat_input }}</div>
                <div class="mt-0.5 rounded-control bg-muted px-2 py-1 text-[11px] leading-4 text-ink-faint">
                  {{ t.users.note_chat_input }}
                </div>
              </div>
              <ToggleSwitch v-model="chatInput" />
            </div>
          </div>
        </div>

        <!-- ④ 数据权限（只读：改口径走对话内 save_data_scope，管理页不开第二个写入口） -->
        <div v-if="mode === 'edit' && !scopeDenied" class="mt-4 border-t border-line pt-4">
          <label class="mb-1 block text-[13px] text-ink-secondary">{{ t.users.field_data_scope }}</label>
          <div v-if="scopeSummary.length === 0" class="rounded-control bg-muted px-2 py-1.5 text-[11px] text-ink-faint">
            {{ t.users.scope_empty }}
          </div>
          <div
            v-for="s in scopeSummary"
            :key="s.label + s.text"
            class="flex items-center gap-2 border-t border-line py-1.5 text-[12px] first:border-t-0"
          >
            <span class="min-w-0 flex-1 truncate font-mono text-ink">{{ s.label }}</span>
            <span class="shrink-0 text-ink-faint">{{ s.text }}</span>
          </div>
          <div class="mt-1.5 rounded-control bg-muted px-2 py-1 text-[11px] leading-4 text-ink-faint">
            {{ t.users.scope_note }}
          </div>
        </div>

        <div v-if="fieldErrors.form" class="mb-2 mt-4 rounded-control border border-[#f5c2c7] bg-[#fef2f2] px-3 py-2 text-[12px] text-[#c0342b]">
          {{ fieldErrors.form }}
        </div>
      </div>

      <!-- 底部动作右靠：取消 · 重置密码（危险）· 保存（近黑主按钮） -->
      <div class="flex shrink-0 justify-end gap-2 border-t border-line px-5 py-3">
        <button
          type="button"
          class="rounded-control border border-line bg-white px-4 py-2 text-[13px] text-ink-secondary transition-colors hover:bg-sidebar"
          @click="emit('close')"
        >
          {{ t.common.cancel }}
        </button>
        <button
          v-if="mode === 'edit' && user"
          type="button"
          class="rounded-control border border-[#f5c2c7] px-4 py-2 text-[13px] font-medium text-[#c0342b] transition-colors hover:bg-[#fef2f2]"
          @click="emit('reset-pwd')"
        >
          {{ t.users.btn_reset_pwd }}
        </button>
        <button
          type="button"
          class="rounded-control bg-primary px-4 py-2 text-[13px] font-medium text-white transition-colors hover:bg-primary-hover disabled:opacity-60"
          :disabled="saving"
          @click="onSave"
        >
          {{ saving ? t.common.saving : t.common.save }}
        </button>
      </div>
    </div>
  </div>
</template>
