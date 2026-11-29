<script setup lang="ts">
/**
 * 权限矩阵编辑器（迭代 5，PRD §5 角色页；第 12 期按设计稿 P17 改控件语言）：
 * 按权限点 code 前缀分组（分组名 texts.roles.perm_groups）；r_admin 只读（装配 40303，与后端口径一致——
 * r_user 等其余内置角色可授权，A2③ 可授权性实证依赖此口径）；
 * 保存 = PUT /roles/{id}/permissions 全量覆盖式。
 * P17 三条：分组分块卡片化 + 组头轻灰条、勾选框换中性近黑开关、顶部角色分段器横切
 * （分段器取代"左侧角色长列表"，切换角色经 switch-role 由父级换 role prop）。
 */
import { computed, ref, watch } from 'vue'
import { ApiError } from '../../api/http'
import { assignRolePermissions } from '../../api/user'
import { useToast } from '../../composables/useToast'
import ToggleSwitch from '../common/ToggleSwitch.vue'
import type { PermissionOut, RoleOut } from '../../types'
import { adminErrorText, adminTexts } from './adminShared'

const props = defineProps<{
  role: RoleOut
  permissions: PermissionOut[]
  /** 全量角色（>1 时顶部出分段器；缺省=只编辑当前角色，不出分段器） */
  roles?: RoleOut[]
}>()
const emit = defineEmits<{ close: []; saved: []; 'switch-role': [role: RoleOut] }>()

const t = adminTexts
const toast = useToast()

const checkedIds = ref<number[]>([...props.role.permission_ids])
const saving = ref(false)

// 分段器切角色：重挂勾选态并退回可编辑判定（否则留着上一个角色的未保存勾选）
watch(
  () => props.role.id,
  () => {
    checkedIds.value = [...props.role.permission_ids]
    saving.value = false
  },
)

interface PermGroup {
  key: string
  label: string
  items: PermissionOut[]
}

/** 按 code 前缀分组（分组顺序跟随接口返回序，组内同序） */
const groups = computed<PermGroup[]>(() => {
  const labels = t.roles.perm_groups as Record<string, string>
  const map = new Map<string, PermissionOut[]>()
  for (const p of props.permissions) {
    const key = p.code.split(':')[0]
    const list = map.get(key) ?? []
    list.push(p)
    map.set(key, list)
  }
  return [...map.entries()].map(([key, items]) => ({ key, label: labels[key] ?? key, items }))
})

/** 只读口径 = r_admin（后端 40303 唯一保护点；r_user 等其余内置角色可授权，A2③） */
const readonly = computed(() => props.role.code === 'r_admin')

function toggle(id: number): void {
  if (readonly.value) return
  const idx = checkedIds.value.indexOf(id)
  if (idx >= 0) checkedIds.value.splice(idx, 1)
  else checkedIds.value.push(id)
}

async function onSave(): Promise<void> {
  if (saving.value || readonly.value) return
  saving.value = true
  try {
    await assignRolePermissions(props.role.id, [...checkedIds.value])
    toast.show(t.roles.matrix_success, 'success')
    emit('saved')
  } catch (e) {
    toast.show(adminErrorText(e instanceof ApiError ? e.code : -1), 'error')
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <div class="fixed inset-0 z-50 flex justify-end bg-black/30" @click.self="emit('close')">
    <div class="drawer drawer--wide">
      <div class="shrink-0 border-b border-line px-5 pb-3 pt-4">
        <div class="flex items-center justify-between">
          <div class="text-body font-medium text-ink">{{ t.roles.matrix_title_prefix }}{{ role.name }}</div>
          <button
            type="button"
            class="rounded-control px-2 py-1 text-[12px] text-ink-secondary transition-colors hover:bg-sidebar"
            @click="emit('close')"
          >
            {{ t.common.close }}
          </button>
        </div>
        <!-- 角色分段器横切（P17：取代左侧角色长列表） -->
        <div
          v-if="roles !== undefined && roles.length > 1"
          class="mt-3 flex gap-1 overflow-x-auto rounded-control bg-muted p-1"
          role="tablist"
        >
          <button
            v-for="r in roles"
            :key="r.id"
            type="button"
            role="tab"
            class="shrink-0 whitespace-nowrap rounded-control px-3 py-1 text-[12.5px] transition-colors"
            :class="r.id === role.id ? 'bg-white font-medium text-ink shadow-card' : 'text-ink-secondary hover:text-ink'"
            :aria-selected="r.id === role.id"
            @click="emit('switch-role', r)"
          >
            {{ r.name }}
          </button>
        </div>
      </div>

      <div class="min-h-0 flex-1 overflow-y-auto px-5 py-4">
        <div v-if="readonly" class="mb-3 rounded-control border border-line bg-sidebar px-3 py-2 text-[12px] text-ink-faint">
          {{ t.roles.matrix_builtin_hint }}
        </div>
        <div v-if="permissions.length === 0" class="py-10 text-center text-body text-ink-faint">
          {{ t.roles.matrix_empty }}
        </div>
        <!-- 分组分块卡片化：组头轻灰条 + 12px 灰字，行内开关为中性近黑 -->
        <div v-for="g in groups" :key="g.key" class="mb-3 overflow-hidden rounded-card border border-line">
          <div class="flex items-center gap-1.5 bg-muted px-3 py-1.5 text-[12px] font-medium text-ink-faint">
            {{ g.label }}<span class="text-[11px] text-ghost">{{ g.items.length }}</span>
          </div>
          <div class="divide-y divide-line">
            <div
              v-for="p in g.items"
              :key="p.id"
              class="flex items-center gap-3 px-3 py-2 transition-colors"
              :class="readonly ? 'opacity-70' : 'cursor-pointer hover:bg-sidebar'"
              @click="readonly ? null : toggle(p.id)"
            >
              <div class="min-w-0 flex-1">
                <span class="text-[13px] text-ink">{{ p.name }}</span>
                <span class="ml-2 truncate font-mono text-[11px] text-ink-faint">{{ p.code }}</span>
              </div>
              <ToggleSwitch :model-value="checkedIds.includes(p.id)" :disabled="readonly" @update:model-value="toggle(p.id)" />
            </div>
          </div>
        </div>
      </div>

      <div v-if="!readonly" class="flex justify-end gap-2 border-t border-line px-5 py-3">
        <button
          type="button"
          class="rounded-control border border-line bg-white px-4 py-2 text-[13px] text-ink-secondary transition-colors hover:bg-sidebar"
          @click="emit('close')"
        >
          {{ t.common.cancel }}
        </button>
        <button
          type="button"
          class="rounded-control bg-primary px-4 py-2 text-[13px] font-medium text-white transition-colors hover:bg-primary-hover disabled:opacity-60"
          :disabled="saving"
          @click="onSave"
        >
          {{ saving ? t.common.saving : t.roles.matrix_save }}
        </button>
      </div>
    </div>
  </div>
</template>
