<script setup lang="ts">
/**
 * P08 功能页分页器（设计稿「共 N 条 … ‹ 1 2 3 › 每页 N」）。
 * 纯展示件：页码窗口化（当前页前后各 1，首页/末页常驻，中缝 …），
 * 页面自己决定服务端翻页还是客户端切片——组件不持有列表。
 */
import { computed } from 'vue'

const props = withDefaults(
  defineProps<{
    total: number
    page: number
    size: number
    loading?: boolean
    sizeOptions?: number[]
  }>(),
  { loading: false, sizeOptions: () => [10, 20, 50] },
)

const emit = defineEmits<{ (e: 'change', page: number, size: number): void }>()

const totalPages = computed(() => Math.max(1, Math.ceil(props.total / props.size)))

const pages = computed<(number | '…')[]>(() => {
  const n = totalPages.value
  const cur = props.page
  if (n <= 7) return Array.from({ length: n }, (_, i) => i + 1)
  const set = new Set<number>([1, n, cur - 1, cur, cur + 1].filter((p) => p >= 1 && p <= n))
  const list = [...set].sort((a, b) => a - b)
  const out: (number | '…')[] = []
  let prev = 0
  for (const p of list) {
    if (p - prev > 1) out.push('…')
    out.push(p)
    prev = p
  }
  return out
})

function go(p: number): void {
  if (p < 1 || p > totalPages.value || p === props.page || props.loading) return
  emit('change', p, props.size)
}

function onSize(e: Event): void {
  const size = Number((e.target as HTMLSelectElement).value)
  emit('change', 1, size)
}
</script>

<template>
  <div class="flex flex-wrap items-center gap-2 text-[13px] text-ink-secondary">
    <span>共 {{ total }} 条</span>
    <div class="flex-1"></div>
    <button
      type="button"
      aria-label="上一页"
      class="rounded-control border border-line bg-white px-2.5 py-1 transition-colors hover:border-primary hover:text-primary disabled:opacity-50"
      :disabled="page <= 1 || loading"
      @click="go(page - 1)"
    >
      ‹
    </button>
    <template v-for="(p, i) in pages" :key="i">
      <span v-if="p === '…'" class="px-1">…</span>
      <button
        v-else
        type="button"
        class="min-w-[30px] rounded-control border px-2 py-1 transition-colors disabled:opacity-50"
        :class="p === page ? 'border-primary bg-primary-soft text-primary' : 'border-line bg-white hover:border-primary hover:text-primary'"
        :disabled="loading"
        @click="go(p)"
      >
        {{ p }}
      </button>
    </template>
    <button
      type="button"
      aria-label="下一页"
      class="rounded-control border border-line bg-white px-2.5 py-1 transition-colors hover:border-primary hover:text-primary disabled:opacity-50"
      :disabled="page >= totalPages || loading"
      @click="go(page + 1)"
    >
      ›
    </button>
    <label class="ml-1 flex items-center gap-1">
      每页
      <select
        class="rounded-control border border-line bg-white px-1.5 py-1 text-[13px] text-ink outline-none focus:border-primary"
        :value="size"
        @change="onSize"
      >
        <option v-for="s in sizeOptions" :key="s" :value="s">{{ s }}</option>
      </select>
      条
    </label>
  </div>
</template>
