<script setup lang="ts">
/**
 * 数据表局部注册选择弹窗（2026-09-10 数据表页签「局部」模式）。
 * - 全表清单勾选（复用 store.tables，与「全部」模式同源）+ 名称搜索 + 已选计数
 * - 保存=PUT 全量替换（store.saveTableRegs），成功 toast 后关闭；错误 toast 留在弹窗
 * 文案全部来自 texts.json（UI 框架层常量，JSON 豁免硬编码扫描同 mock 数据口径）。
 */
import { computed, ref } from 'vue'
import { ApiError } from '../../api/http'
import { dsErrorText, useDatasourceStore } from '../../stores/datasource'
import { useToast } from '../../composables/useToast'
import texts from './texts.json'

const emit = defineEmits<{ close: [] }>()

const store = useDatasourceStore()
const toast = useToast()
const t = texts

const keyword = ref('')
const saving = ref(false)

/** 打开时以当前注册清单为初始勾选态；键=lower 对齐比较，值=原始表名（保存不丢大小写） */
const selected = ref<Map<string, string>>(
  new Map(store.tableRegs.map((r) => [r.table_name.toLowerCase(), r.table_name])),
)

const filtered = computed(() => {
  const kw = keyword.value.trim().toLowerCase()
  if (!kw) return store.tables
  return store.tables.filter((x) => x.name.toLowerCase().includes(kw))
})

const selectedCount = computed(() => selected.value.size)

function isChecked(name: string): boolean {
  return selected.value.has(name.toLowerCase())
}

function toggle(name: string): void {
  const next = new Map(selected.value)
  const key = name.toLowerCase()
  if (next.has(key)) next.delete(key)
  else next.set(key, name)
  selected.value = next
}

async function onSave(): Promise<void> {
  if (saving.value) return
  saving.value = true
  try {
    await store.saveTableRegs([...selected.value.values()])
    toast.show(t.tables.saved_toast, 'success')
    emit('close')
  } catch (e) {
    toast.show(dsErrorText(e instanceof ApiError ? e.code : -1), 'error')
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <!-- 遮罩 + 居中弹窗 -->
  <div class="fixed inset-0 z-40 bg-black/30" @click="emit('close')"></div>
  <div
    class="fixed left-1/2 top-1/2 z-50 flex max-h-[78vh] w-[560px] max-w-[94vw] -translate-x-1/2 -translate-y-1/2 flex-col rounded-card bg-white shadow-pop"
  >
    <!-- 头部：标题 + 关闭 -->
    <div class="flex items-center gap-3 border-b border-line px-5 py-4">
      <span class="text-title text-ink">{{ t.tables.pick_title }}</span>
      <div class="flex-1"></div>
      <button
        type="button"
        class="flex h-8 w-8 items-center justify-center rounded-full text-ink-faint transition-colors hover:bg-sidebar hover:text-ink"
        @click="emit('close')"
      >
        <svg viewBox="0 0 24 24" class="h-4 w-4" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M18 6 6 18M6 6l12 12" /></svg>
      </button>
    </div>

    <!-- 工具条：搜索 + 已选计数 -->
    <div class="flex items-center gap-3 border-b border-line px-5 py-3">
      <input
        v-model="keyword"
        type="text"
        :placeholder="t.tables.pick_search_placeholder"
        class="w-56 rounded-control border border-line bg-white px-3 py-1.5 text-[12px] text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
      />
      <div class="flex-1"></div>
      <span class="text-[12px] text-ink-secondary">
        {{ t.tables.pick_count_prefix }}{{ selectedCount }}{{ t.tables.pick_count_suffix }}
      </span>
    </div>

    <!-- 全表勾选清单 -->
    <div class="min-h-[200px] flex-1 overflow-auto px-5 py-3">
      <div v-if="store.tablesLoading" class="py-8 text-center text-[12px] text-ink-faint">
        {{ t.tables.loading }}
      </div>
      <div v-else-if="filtered.length === 0" class="py-8 text-center text-[12px] text-ink-faint">
        {{ store.tables.length === 0 ? t.tables.pick_empty : t.tables.pick_filter_empty }}
      </div>
      <label
        v-for="item in filtered"
        :key="item.name"
        class="flex cursor-pointer items-center gap-3 rounded-control px-2 py-1.5 transition-colors hover:bg-sidebar"
      >
        <input
          type="checkbox"
          class="h-4 w-4 rounded border-line accent-primary"
          :checked="isChecked(item.name)"
          @change="toggle(item.name)"
        />
        <span class="font-mono text-[12px] text-ink">{{ item.name }}</span>
        <div class="flex-1"></div>
        <span class="text-[11px] text-ink-faint">{{ item.row_count === null ? '-' : item.row_count.toLocaleString() }}</span>
      </label>
    </div>

    <!-- 底部：取消 + 保存 -->
    <div class="flex items-center justify-end gap-3 border-t border-line px-5 py-3">
      <button
        type="button"
        class="rounded-control border border-line bg-white px-4 py-1.5 text-[12px] text-ink-secondary transition-colors hover:bg-sidebar"
        @click="emit('close')"
      >
        {{ t.tables.btn_cancel }}
      </button>
      <button
        type="button"
        class="rounded-control bg-primary px-4 py-1.5 text-[12px] font-medium text-white transition-colors hover:bg-primary-hover disabled:opacity-60"
        :disabled="saving"
        @click="onSave"
      >
        {{ saving ? t.tables.saving : t.tables.btn_save }}
      </button>
    </div>
  </div>
</template>
