<script setup lang="ts">
/**
 * 用户「部门与范围」抽屉（迭代 10 T18，PRD §7.1 用户编辑页部门下拉 + §7.1b 数据范围 Tab）：
 * Tab1 所属部门=树形选择器（/orgs/options 平铺缩进，仅 active 部门，「未分配」=null）；
 * Tab2 数据范围=UserScopePanel（按 DS 分行绑定/解绑）。
 * UsersView 既有编辑抽屉（components/admin/UserFormDrawer）为封盘资产，本抽屉为其外追加入口。
 */
import { computed, ref } from 'vue'
import { assignUserDept } from '../../api/org'
import { useToast } from '../../composables/useToast'
import type { AdminUserOut, OrgOption } from '../../types'
import { orgTexts, orgToastText } from './orgShared'
import UserScopePanel from './UserScopePanel.vue'

const t = orgTexts.users_ext
const tc = orgTexts.common
const toast = useToast()

const props = defineProps<{
  user: AdminUserOut
  deptOptions: OrgOption[]
  /** 当前生效部门（父级已按 mock 覆盖表/real dept_id 口径计算） */
  currentDeptId: number | null
}>()

const emit = defineEmits<{
  close: []
  saved: [deptId: number | null]
}>()

const tab = ref<'dept' | 'scope'>('dept')
const deptId = ref<number | null>(props.currentDeptId)
const saving = ref(false)

interface FlatOption {
  id: number
  label: string
}

/** 树形选择器素材：按 parent 链计算深度，全角空格缩进（同级按 options 返回序=sort/id） */
const flatOptions = computed<FlatOption[]>(() => {
  const byParent = new Map<number | null, OrgOption[]>()
  for (const o of props.deptOptions) {
    const list = byParent.get(o.parent_id) ?? []
    list.push(o)
    byParent.set(o.parent_id, list)
  }
  const out: FlatOption[] = []
  const walk = (parentId: number | null, depth: number): void => {
    for (const o of byParent.get(parentId) ?? []) {
      out.push({ id: o.id, label: `${'　'.repeat(depth)}${o.name}` })
      walk(o.id, depth + 1)
    }
  }
  walk(null, 0)
  return out
})

async function saveDept(): Promise<void> {
  if (saving.value) return
  saving.value = true
  try {
    await assignUserDept(props.user.id, deptId.value)
    toast.show(t.dept_save_success, 'success')
    emit('saved', deptId.value)
  } catch (e) {
    toast.show(orgToastText(e), 'error')
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <div class="fixed inset-0 z-50 flex justify-end bg-black/30" @click.self="emit('close')">
    <div class="drawer">
      <div class="flex items-center gap-2 border-b border-line px-5 py-4">
        <div class="text-title text-ink">{{ t.drawer_title_prefix }}{{ user.name }}</div>
        <div class="flex-1"></div>
        <button
          type="button"
          class="rounded-control px-2 py-1 text-[13px] text-ink-secondary hover:bg-sidebar"
          @click="emit('close')"
        >
          {{ tc.close }}
        </button>
      </div>

      <div class="flex gap-1 border-b border-line px-5 pt-2">
        <button
          type="button"
          class="rounded-t-control px-3 py-1.5 text-[13px]"
          :class="tab === 'dept' ? 'bg-sidebar font-medium text-primary' : 'text-ink-secondary hover:text-primary'"
          @click="tab = 'dept'"
        >
          {{ t.tab_dept }}
        </button>
        <button
          type="button"
          class="rounded-t-control px-3 py-1.5 text-[13px]"
          :class="tab === 'scope' ? 'bg-sidebar font-medium text-primary' : 'text-ink-secondary hover:text-primary'"
          @click="tab = 'scope'"
        >
          {{ t.tab_scope }}
        </button>
      </div>

      <div class="min-h-0 flex-1 overflow-y-auto px-5 py-4">
        <div v-if="tab === 'dept'" class="flex flex-col gap-3">
          <label class="text-[12px] text-ink-secondary">{{ t.dept_select_label }}</label>
          <select
            v-model="deptId"
            class="w-full rounded-control border border-line bg-white px-2 py-1.5 text-[13px] text-ink outline-none focus:border-primary"
          >
            <option :value="null">{{ t.dept_none_option }}</option>
            <option v-for="o in flatOptions" :key="o.id" :value="o.id">{{ o.label }}</option>
          </select>
          <div class="flex justify-end">
            <button
              type="button"
              class="rounded-control bg-primary px-4 py-1.5 text-[13px] font-medium text-white hover:bg-primary-hover disabled:opacity-50"
              :disabled="saving"
              @click="saveDept"
            >
              {{ saving ? tc.saving : tc.save }}
            </button>
          </div>
        </div>
        <UserScopePanel v-else :user="user" />
      </div>
    </div>
  </div>
</template>
