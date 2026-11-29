<script setup lang="ts">
/**
 * 表格行操作溢出菜单（第 8 期，设计稿 P09：操作列收为「主操作 · 主操作 · ···」）。
 * 浮层用 fixed 定位：功能页表格外层普遍是 `overflow-x-auto`（10 个视图），
 * 绝对定位会被容器裁掉；这里按触发器矩形算坐标，下方放不下就向上翻。
 * 全局监听只在展开期间挂（每页几十行，不能每行常驻一个 pointerdown 监听）。
 */
import { onBeforeUnmount, ref, watch } from 'vue'

export interface RowMenuItem {
  key: string
  label: string
  /** 危险动作（停用/删除）：红色字 */
  danger?: boolean
  disabled?: boolean
}

const props = withDefaults(defineProps<{ items: RowMenuItem[]; title?: string }>(), { title: '更多操作' })
const emit = defineEmits<{ select: [key: string] }>()

const MENU_W = 148
const ITEM_H = 30

const wrap = ref<HTMLDivElement | null>(null)
const open = ref(false)
const pos = ref({ top: 0, left: 0 })

function toggle(): void {
  open.value = !open.value
  if (!open.value) return
  const r = wrap.value?.getBoundingClientRect()
  if (!r) return
  const h = props.items.length * ITEM_H + 8
  const below = r.bottom + 4
  pos.value = {
    top: below + h > window.innerHeight ? Math.max(8, r.top - 4 - h) : below,
    left: Math.max(8, Math.min(r.right - MENU_W, window.innerWidth - MENU_W - 8)),
  }
}

function pick(it: RowMenuItem): void {
  if (it.disabled) return
  open.value = false
  emit('select', it.key)
}

function close(): void {
  open.value = false
}

function onDocPointerDown(e: PointerEvent): void {
  if (wrap.value && !wrap.value.contains(e.target as Node)) close()
}

function onKey(e: KeyboardEvent): void {
  if (e.key === 'Escape') close()
}

watch(open, (v) => {
  if (v) {
    document.addEventListener('pointerdown', onDocPointerDown)
    document.addEventListener('keydown', onKey)
    window.addEventListener('resize', close)
  } else {
    document.removeEventListener('pointerdown', onDocPointerDown)
    document.removeEventListener('keydown', onKey)
    window.removeEventListener('resize', close)
  }
})

onBeforeUnmount(() => {
  document.removeEventListener('pointerdown', onDocPointerDown)
  document.removeEventListener('keydown', onKey)
  window.removeEventListener('resize', close)
})
</script>

<template>
  <span ref="wrap" class="row-menu relative inline-flex">
    <button
      type="button"
      class="row-menu__trigger flex h-6 w-7 items-center justify-center rounded-control text-[14px] leading-none text-ink-secondary transition-colors hover:bg-sidebar hover:text-ink"
      :class="open ? 'bg-sidebar text-ink' : ''"
      :aria-haspopup="'menu'"
      :aria-expanded="open"
      :title="title"
      @click="toggle"
    >···</button>
    <span
      v-if="open"
      class="row-menu__pop flex flex-col"
      role="menu"
      :style="{ position: 'fixed', top: `${pos.top}px`, left: `${pos.left}px`, width: `${MENU_W}px` }"
    >
      <button
        v-for="it in items"
        :key="it.key"
        type="button"
        role="menuitem"
        class="row-menu__item flex h-[30px] items-center px-3 text-left text-[12.5px] transition-colors hover:bg-sidebar"
        :class="it.danger ? 'text-[#c0342b]' : 'text-ink'"
        :disabled="it.disabled"
        @click="pick(it)"
      >{{ it.label }}</button>
    </span>
  </span>
</template>

<style scoped>
.row-menu__pop {
  z-index: 60;
  border-radius: 12px;
  border: 1px solid rgb(var(--c-line));
  background: rgb(var(--c-panel));
  padding: 4px 0;
  box-shadow: 0 8px 30px rgba(0, 0, 0, 0.12);
}
.row-menu__item:disabled {
  opacity: 0.5;
}
</style>
