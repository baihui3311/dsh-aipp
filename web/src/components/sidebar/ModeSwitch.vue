<script setup lang="ts">
/**
 * 工作区切换（2026-10-14 第 2.5 期）：由「企业应用 / 开发」左右分段改 ChatGPT 式上下下拉。
 * 触发器（图标 + 当前工作区名 + 箭头）→ 菜单（图标 / 名称 / 一行说明 / 选中对勾 / 键位脚注）。
 * 键盘可达：触发器 ↑↓ Enter 空格展开并聚焦选中项，菜单内 ↑↓ 移动、Enter 确认、Esc 关闭并交还焦点。
 * 模式选择沿用 catalog.setMode（persistPanelMode 按用户记忆）；无开发面板权限时整个组件
 * 不渲染（MainView 的 v-if="catalog.hasDevPanel" 闸口）。
 */
import { computed, nextTick, onBeforeUnmount, ref } from 'vue'
import { useCatalogStore } from '../../stores/catalog'
import { useLocaleStore } from '../../stores/locale'
import type { PanelMode } from '../../stores/catalog'

const catalog = useCatalogStore()
const localeStore = useLocaleStore()

// 042：模式名走 sys_i18n（main.mode_app/mode_dev + 044 补描述与脚注），fallback 中文
const options = computed(() => [
  {
    key: 'app' as PanelMode,
    label: localeStore.t('main', 'mode_app', '企业应用'),
    desc: localeStore.t('main', 'mode_app_desc', '授权可用的业务应用与智能体'),
  },
  {
    key: 'dev' as PanelMode,
    label: localeStore.t('main', 'mode_dev', '开发'),
    desc: localeStore.t('main', 'mode_dev_desc', '构建、资源、观测与同步配置'),
  },
])

const current = computed(() => options.value.find((o) => o.key === catalog.mode) ?? options.value[0])

const open = ref(false)
const wrap = ref<HTMLElement | null>(null)
const trigger = ref<HTMLElement | null>(null)
const itemEls = ref<HTMLElement[]>([])

function setItems(el: unknown, i: number) {
  if (el) itemEls.value[i] = el as HTMLElement
}

function focusItem(key: PanelMode) {
  const idx = options.value.findIndex((o) => o.key === key)
  if (idx >= 0) void nextTick(() => itemEls.value[idx]?.focus())
}

function toggle() {
  open.value = !open.value
  if (open.value) focusItem(catalog.mode)
  else trigger.value?.focus()
}

function pick(key: PanelMode) {
  if (catalog.mode !== key) catalog.setMode(key)
  open.value = false
  void nextTick(() => trigger.value?.focus())
}

function onKeydown(e: KeyboardEvent) {
  if (e.key === 'Escape') {
    if (!open.value) return
    e.stopPropagation()
    open.value = false
    trigger.value?.focus()
    return
  }
  if (!open.value) {
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp' || e.key === 'Enter' || e.key === ' ') {
      open.value = true
      focusItem(catalog.mode)
    }
    return
  }
  const idx = options.value.findIndex((o) => o.key === catalog.mode)
  if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
    e.preventDefault()
    const step = e.key === 'ArrowDown' ? 1 : -1
    const active = document.activeElement
    const at = itemEls.value.findIndex((el) => el === active)
    const next = at < 0 ? (idx + step + options.value.length) % options.value.length : (at + step + options.value.length) % options.value.length
    itemEls.value[next]?.focus()
  } else if (e.key === 'Tab') {
    open.value = false
  }
}

// 点击组件外收起（菜单挂在侧栏内，不能用 focusout 判定——焦点在子树间移动会误关）
function onDocPointerDown(e: PointerEvent) {
  if (open.value && wrap.value && !wrap.value.contains(e.target as Node)) open.value = false
}
document.addEventListener('pointerdown', onDocPointerDown)
onBeforeUnmount(() => document.removeEventListener('pointerdown', onDocPointerDown))
</script>

<template>
  <div ref="wrap" class="relative mx-3 mt-1" @keydown="onKeydown">
    <button
      ref="trigger"
      type="button"
      aria-haspopup="listbox"
      :aria-expanded="open"
      class="flex h-[34px] w-full items-center gap-2 rounded-control px-2 text-left text-[13.5px] font-medium text-ink transition-colors duration-150 hover:bg-muted"
      @click="toggle"
      @keydown.enter.prevent="toggle"
      @keydown.space.prevent="toggle"
    >
      <span class="flex h-5 w-5 shrink-0 items-center justify-center rounded-md bg-muted text-ink-secondary">
        <!-- 企业应用=四方格 / 开发=积木；两态图标区分工作区，切换时不跳动 -->
        <svg v-if="current.key === 'app'" viewBox="0 0 24 24" class="h-3.5 w-3.5" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
          <rect x="3.5" y="3.5" width="7" height="7" rx="1.8" />
          <rect x="13.5" y="3.5" width="7" height="7" rx="1.8" />
          <rect x="3.5" y="13.5" width="7" height="7" rx="1.8" />
          <rect x="13.5" y="13.5" width="7" height="7" rx="1.8" />
        </svg>
        <svg v-else viewBox="0 0 24 24" class="h-3.5 w-3.5" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
          <rect x="3.5" y="12.5" width="8" height="8" rx="1.8" />
          <path d="M13 16.5h7.5M16.75 12.5v8" />
          <path d="M6.5 3.5l3 3-3 3-3-3z" />
        </svg>
      </span>
      <span class="min-w-0 flex-1 truncate">{{ current.label }}</span>
      <svg
        viewBox="0 0 24 24"
        class="h-3.5 w-3.5 shrink-0 text-ink-faint transition-transform duration-150"
        :class="open ? 'rotate-180' : ''"
        fill="none"
        stroke="currentColor"
        stroke-width="2"
        stroke-linecap="round"
        stroke-linejoin="round"
      >
        <path d="M6 9.5l6 6 6-6" />
      </svg>
    </button>

    <div
      v-if="open"
      role="listbox"
      :aria-label="localeStore.t('main', 'mode_switch', '切换工作区')"
      class="absolute left-0 right-0 top-full z-40 mt-1 rounded-card border border-line bg-white p-1.5 shadow-pop"
    >
      <div class="px-2 pb-1 pt-1.5 text-[11px] font-semibold tracking-[0.4px] text-ink-faint">
        {{ localeStore.t('main', 'mode_switch', '切换工作区') }}
      </div>
      <button
        v-for="(opt, i) in options"
        :key="opt.key"
        :ref="(el) => setItems(el as HTMLElement, i)"
        type="button"
        role="option"
        :aria-selected="catalog.mode === opt.key"
        class="flex w-full items-start gap-2.5 rounded-control px-2 py-2 text-left transition-colors duration-150 hover:bg-primary-light focus:bg-primary-light"
        :class="catalog.mode === opt.key ? 'bg-primary-light' : ''"
        @click="pick(opt.key)"
        @keydown.enter.prevent="pick(opt.key)"
        @keydown.space.prevent="pick(opt.key)"
      >
        <span class="mt-[1px] flex h-5 w-5 shrink-0 items-center justify-center rounded-md bg-muted text-ink-secondary">
          <svg v-if="opt.key === 'app'" viewBox="0 0 24 24" class="h-3.5 w-3.5" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
            <rect x="3.5" y="3.5" width="7" height="7" rx="1.8" />
            <rect x="13.5" y="3.5" width="7" height="7" rx="1.8" />
            <rect x="3.5" y="13.5" width="7" height="7" rx="1.8" />
            <rect x="13.5" y="13.5" width="7" height="7" rx="1.8" />
          </svg>
          <svg v-else viewBox="0 0 24 24" class="h-3.5 w-3.5" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
            <rect x="3.5" y="12.5" width="8" height="8" rx="1.8" />
            <path d="M13 16.5h7.5M16.75 12.5v8" />
            <path d="M6.5 3.5l3 3-3 3-3-3z" />
          </svg>
        </span>
        <span class="min-w-0 flex-1">
          <span class="block text-[13.5px] font-medium leading-[18px] text-ink">{{ opt.label }}</span>
          <span class="mt-0.5 block text-[11.5px] leading-[16px] text-ink-faint">{{ opt.desc }}</span>
        </span>
        <svg
          v-if="catalog.mode === opt.key"
          viewBox="0 0 24 24"
          class="mt-[2px] h-4 w-4 shrink-0 text-ink"
          fill="none"
          stroke="currentColor"
          stroke-width="2"
          stroke-linecap="round"
          stroke-linejoin="round"
        >
          <path d="M5 12.5l4.5 4.5L19 7.5" />
        </svg>
      </button>
      <div class="mt-1.5 border-t border-line px-2 pb-1 pt-1.5 text-[11px] text-ink-faint">
        {{ localeStore.t('main', 'mode_switch_hint', '↑↓ 选择 · Enter 确认 · Esc 关闭') }}
      </div>
    </div>
  </div>
</template>
