<script setup lang="ts">
/**
 * 用户「企业应用分类授权」抽屉（039）：按分组勾选该用户可见的分类（allow-list 口径）。
 * 语义：保存非空名单=该用户企业应用态仅见名单内分类；清空保存=无授权行=可见全部分类。
 * admin（catalog:manage 持有者）不受授权约束（服务端豁免），保存不报错但对其不生效。
 */
import { computed, onMounted, ref } from 'vue'
import {
  getUserCategoryGrants,
  listAdminCategories,
  setUserCategoryGrants,
  type AdminCategory,
} from '../../api/sysCatalog'
import { ApiError } from '../../api/http'
import { useToast } from '../../composables/useToast'
import { adminErrorText } from './adminShared'

const toast = useToast()

const props = defineProps<{ userId: number; userName: string }>()
const emit = defineEmits<{ close: []; saved: [] }>()

const loading = ref(false)
const categories = ref<AdminCategory[]>([])
const checked = ref<Set<string>>(new Set())
const saving = ref(false)

const aiBrainCats = computed(() => categories.value.filter((c) => c.group_code === 'ai-brain'))
const bizCats = computed(() => categories.value.filter((c) => c.group_code === null))

const allCodes = computed(() => categories.value.map((c) => c.code))
const allChecked = computed(() => allCodes.value.length > 0 && allCodes.value.every((c) => checked.value.has(c)))

function toggle(code: string): void {
  const next = new Set(checked.value)
  if (next.has(code)) next.delete(code)
  else next.add(code)
  checked.value = next
}

function toggleAll(): void {
  checked.value = allChecked.value ? new Set() : new Set(allCodes.value)
}

async function onSave(): Promise<void> {
  if (saving.value) return
  saving.value = true
  const codes = allCodes.value.filter((c) => checked.value.has(c))
  try {
    await setUserCategoryGrants(props.userId, codes)
    toast.show(codes.length === 0 ? '已清空授权：该用户将可见全部分类' : '分类授权已保存', 'success')
    emit('saved')
  } catch (e) {
    toast.show(e instanceof ApiError ? adminErrorText(e.code) : adminErrorText(-1), 'error')
  } finally {
    saving.value = false
  }
}

onMounted(async () => {
  loading.value = true
  try {
    const [cats, grants] = await Promise.all([listAdminCategories(), getUserCategoryGrants(props.userId)])
    categories.value = cats.items
    checked.value = new Set(grants.items)
  } catch (e) {
    toast.show(e instanceof ApiError ? adminErrorText(e.code) : adminErrorText(-1), 'error')
  } finally {
    loading.value = false
  }
})
</script>

<template>
  <div class="fixed inset-0 z-50 flex justify-end bg-black/30" @click.self="emit('close')">
    <div class="drawer">
      <div class="flex items-center gap-2 border-b border-line px-5 py-4">
        <div class="text-title text-ink">企业应用分类授权 · {{ userName }}</div>
        <div class="flex-1"></div>
        <button
          type="button"
          class="rounded-control px-2 py-1 text-[13px] text-ink-secondary hover:bg-sidebar"
          @click="emit('close')"
        >
          关闭
        </button>
      </div>

      <div class="min-h-0 flex-1 overflow-y-auto px-5 py-4">
        <div class="rounded-control bg-sidebar px-3 py-2 text-[12px] text-ink-secondary">
          名单口径：勾选并保存后，该用户在企业应用态仅可见勾选的分类；不勾选任何分类（默认）= 可见全部分类。
        </div>

        <div v-if="loading" class="mt-4 text-center text-[13px] text-ink-faint">加载中…</div>
        <template v-else>
          <div class="mt-4 flex items-center">
            <button
              type="button"
              class="rounded-control border border-line bg-white px-2 py-1 text-[12px] text-ink-secondary hover:border-primary hover:text-primary"
              @click="toggleAll"
            >
              {{ allChecked ? '全不选' : '全选' }}
            </button>
            <span class="ml-2 text-[11px] text-ink-faint">已选 {{ checked.size }} / {{ allCodes.length }}</span>
          </div>

          <div class="mt-4 text-[13px] font-semibold text-ink">AI大脑</div>
          <div class="mt-2 flex flex-col gap-1">
            <label
              v-for="c in aiBrainCats"
              :key="c.code"
              class="flex cursor-pointer items-center gap-2 rounded-control px-2 py-1.5 text-[13px] hover:bg-sidebar"
            >
              <input
                type="checkbox"
                class="h-4 w-4 accent-primary"
                :checked="checked.has(c.code)"
                @change="toggle(c.code)"
              />
              <span class="text-ink">{{ c.name }}</span>
              <span v-if="!c.enabled" class="text-[11px] text-ink-faint">（已停用）</span>
            </label>
            <div v-if="aiBrainCats.length === 0" class="px-2 text-[12px] text-ink-faint">暂无</div>
          </div>

          <div class="mt-4 text-[13px] font-semibold text-ink">业务分类</div>
          <div class="mt-2 flex flex-col gap-1">
            <label
              v-for="c in bizCats"
              :key="c.code"
              class="flex cursor-pointer items-center gap-2 rounded-control px-2 py-1.5 text-[13px] hover:bg-sidebar"
            >
              <input
                type="checkbox"
                class="h-4 w-4 accent-primary"
                :checked="checked.has(c.code)"
                @change="toggle(c.code)"
              />
              <span class="text-ink">{{ c.name }}</span>
              <span v-if="!c.enabled" class="text-[11px] text-ink-faint">（已停用）</span>
            </label>
            <div v-if="bizCats.length === 0" class="px-2 text-[12px] text-ink-faint">暂无</div>
          </div>
        </template>
      </div>

      <div class="flex justify-end gap-2 border-t border-line px-5 py-3">
        <button
          type="button"
          class="rounded-control border border-line bg-white px-3 py-1.5 text-[13px] text-ink-secondary hover:bg-sidebar"
          @click="emit('close')"
        >
          取消
        </button>
        <button
          type="button"
          class="rounded-control bg-primary px-3 py-1.5 text-[13px] font-medium text-white hover:bg-primary-hover disabled:opacity-60"
          :disabled="saving || loading"
          @click="onSave"
        >
          {{ saving ? '保存中…' : '保存' }}
        </button>
      </div>
    </div>
  </div>
</template>
