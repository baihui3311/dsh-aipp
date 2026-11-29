<script setup lang="ts">
/**
 * 选中部门成员右侧面板（迭代 10 T18，PRD §7.1 右列契约）：
 * 成员表（姓名/账号/状态）+「添加用户」（候选=未挂本部门的用户）+「移出」（行内二次确认）。
 * 挂接/移出走契约既有扩展 PUT /users/{id} +dept_id（api/org.ts assignUserDept）；
 * mock 模式候选与生效部门经 deptOverlay 镜像计算（封盘 mock 用户接口不持久 dept_id 的边界口径）。
 */
import { computed, ref, watch } from 'vue'
import { ApiError } from '../../api/http'
import { assignUserDept, deptOverlay, listOrgUsers } from '../../api/org'
import { listUsers } from '../../api/user'
import { useToast } from '../../composables/useToast'
import type { AdminUserOut, OrgNode, OrgUserItem } from '../../types'
import { orgErrorText, orgTexts, orgToastText } from './orgShared'

const t = orgTexts.panel
const tc = orgTexts.common
const toast = useToast()

const props = defineProps<{
  dept: OrgNode | null
}>()

const emit = defineEmits<{
  /** 成员挂接关系已变化（父级刷新树的 user_count） */
  changed: []
}>()

const users = ref<OrgUserItem[]>([])
const loading = ref(false)
const errorCode = ref<number | null>(null)

async function loadUsers(): Promise<void> {
  if (props.dept === null) {
    users.value = []
    return
  }
  loading.value = true
  errorCode.value = null
  try {
    users.value = await listOrgUsers(props.dept.id)
  } catch (e) {
    errorCode.value = e instanceof ApiError ? e.code : -1
  } finally {
    loading.value = false
  }
}

watch(
  () => props.dept?.id,
  () => {
    void loadUsers()
  },
  { immediate: true },
)

// ---------- 添加用户 ----------
const addOpen = ref(false)
const allUsers = ref<AdminUserOut[]>([])
const allUsersFailed = ref(false)
const candidateId = ref<number | null>(null)
const submitting = ref(false)

/** 用户生效部门（mock 覆盖表优先，real 取接口回显 dept_id） */
function effectiveDeptId(u: AdminUserOut): number | null {
  const overlay = deptOverlay()
  if (u.id in overlay) return overlay[u.id]
  return u.dept_id
}

const candidates = computed<AdminUserOut[]>(() => {
  if (props.dept === null) return []
  return allUsers.value.filter((u) => effectiveDeptId(u) !== props.dept!.id)
})

async function openAdd(): Promise<void> {
  addOpen.value = true
  candidateId.value = null
  allUsersFailed.value = false
  try {
    const data = await listUsers({ page: 1, size: 100 })
    allUsers.value = data.items
  } catch {
    allUsers.value = []
    allUsersFailed.value = true
  }
}

async function submitAdd(): Promise<void> {
  if (props.dept === null || candidateId.value === null || submitting.value) return
  submitting.value = true
  try {
    await assignUserDept(candidateId.value, props.dept.id)
    toast.show(t.add_success, 'success')
    addOpen.value = false
    await loadUsers()
    emit('changed')
  } catch (e) {
    toast.show(orgToastText(e), 'error')
  } finally {
    submitting.value = false
  }
}

// ---------- 移出 ----------
const removingId = ref<number | null>(null)

async function confirmRemove(): Promise<void> {
  const u = users.value.find((x) => x.id === removingId.value)
  removingId.value = null
  if (!u || submitting.value) return
  submitting.value = true
  try {
    await assignUserDept(u.id, null)
    toast.show(t.remove_success, 'success')
    await loadUsers()
    emit('changed')
  } catch (e) {
    toast.show(orgToastText(e), 'error')
  } finally {
    submitting.value = false
  }
}
</script>

<template>
  <div class="flex min-w-0 flex-1 flex-col overflow-hidden">
    <div v-if="dept === null" class="flex flex-1 items-center justify-center text-body text-ink-faint">
      {{ t.no_select }}
    </div>

    <template v-else>
      <div class="flex items-center gap-3 border-b border-line px-4 py-3">
        <div class="text-[13px] font-medium text-ink">{{ t.title_prefix }}{{ dept.name }}</div>
        <div class="flex-1"></div>
        <button
          type="button"
          class="rounded-control bg-primary px-3 py-1.5 text-[12px] font-medium text-white transition-colors hover:bg-primary-hover"
          @click="openAdd"
        >
          {{ t.add_user }}
        </button>
      </div>

      <div class="min-h-0 flex-1 overflow-y-auto px-4 py-3">
        <div v-if="errorCode !== null" class="py-10 text-center text-body text-ink-secondary">
          {{ orgErrorText(errorCode) }}
          <button
            type="button"
            class="ml-3 rounded-control border border-line bg-white px-3 py-1 text-[12px] text-ink-secondary hover:border-primary hover:text-primary"
            @click="loadUsers"
          >
            {{ tc.retry }}
          </button>
        </div>
        <div v-else-if="loading" class="py-10 text-center text-body text-ink-faint">{{ tc.loading }}</div>
        <div v-else-if="users.length === 0" class="py-10 text-center text-body text-ink-faint">
          {{ t.empty_users }}
        </div>
        <table v-else class="w-full border-collapse text-[13px]">
          <thead>
            <tr class="bg-sidebar text-left text-[12px] text-ink-secondary">
              <th class="px-3 py-2 font-medium">{{ t.col_name }}</th>
              <th class="px-3 py-2 font-medium">{{ t.col_username }}</th>
              <th class="px-3 py-2 font-medium">{{ tc.col_status }}</th>
              <th class="px-3 py-2 font-medium">{{ tc.col_actions }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="u in users" :key="u.id" class="border-t border-line">
              <td class="px-3 py-2 text-ink">{{ u.name }}</td>
              <td class="px-3 py-2 font-mono text-[12px] text-ink">{{ u.username }}</td>
              <td class="px-3 py-2">
                <span
                  class="rounded-full px-2 py-0.5 text-[11px] font-medium"
                  :class="u.status === 'active' ? 'bg-[#ecfdf3] text-[#12805c]' : 'bg-muted text-ink-faint'"
                >
                  {{ u.status === 'active' ? tc.status_active : tc.status_disabled }}
                </span>
              </td>
              <td class="px-3 py-2">
                <button
                  type="button"
                  class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-[#c0342b]"
                  @click="removingId = u.id"
                >
                  {{ t.remove }}
                </button>
              </td>
            </tr>
          </tbody>
        </table>

        <!-- 移出二次确认 -->
        <div
          v-if="removingId !== null"
          class="mt-3 flex items-center gap-3 rounded-control border border-[#f5c2c7] bg-[#fef2f2] px-3 py-2"
        >
          <span class="flex-1 text-[12px] text-[#c0342b]">
            {{ t.remove_confirm_prefix }}{{ users.find((x) => x.id === removingId)?.name }}{{ t.remove_confirm_suffix }}
          </span>
          <button
            type="button"
            class="rounded-control bg-[#c0342b] px-3 py-1 text-[12px] font-medium text-white hover:bg-[#c0342b] disabled:opacity-60"
            :disabled="submitting"
            @click="confirmRemove"
          >
            {{ tc.confirm }}
          </button>
          <button
            type="button"
            class="rounded-control border border-line bg-white px-3 py-1 text-[12px] text-ink-secondary hover:bg-sidebar"
            @click="removingId = null"
          >
            {{ tc.cancel }}
          </button>
        </div>
      </div>
    </template>

    <!-- 添加用户对话框 -->
    <div v-if="addOpen" class="fixed inset-0 z-50 flex items-center justify-center bg-black/30" @click.self="addOpen = false">
      <div class="w-[380px] rounded-card bg-white p-5 shadow-lg">
        <div class="text-title text-ink">{{ t.add_dialog_title }}</div>
        <div class="mt-4">
          <label class="mb-1 block text-[12px] text-ink-secondary">{{ t.add_select_label }}</label>
          <div v-if="allUsersFailed" class="text-[12px] text-[#c0342b]">{{ t.load_users_failed }}</div>
          <div v-else-if="candidates.length === 0" class="text-[12px] text-ink-faint">{{ t.add_no_candidate }}</div>
          <select
            v-else
            v-model="candidateId"
            class="w-full rounded-control border border-line bg-white px-2 py-1.5 text-[13px] text-ink outline-none focus:border-primary"
          >
            <option :value="null" disabled>{{ t.add_select_label }}</option>
            <option v-for="u in candidates" :key="u.id" :value="u.id">{{ u.name }}（{{ u.username }}）</option>
          </select>
        </div>
        <div class="mt-5 flex justify-end gap-2">
          <button
            type="button"
            class="rounded-control border border-line bg-white px-4 py-1.5 text-[13px] text-ink-secondary hover:bg-sidebar"
            @click="addOpen = false"
          >
            {{ tc.cancel }}
          </button>
          <button
            type="button"
            class="rounded-control bg-primary px-4 py-1.5 text-[13px] font-medium text-white hover:bg-primary-hover disabled:opacity-50"
            :disabled="candidateId === null || submitting"
            @click="submitAdd"
          >
            {{ submitting ? tc.saving : t.add_submit }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>
