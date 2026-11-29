<script setup lang="ts">
/**
 * 企业应用浏览页（2026-10-14 第 6 期，设计稿 P07）：分类「应用详情横幅 + 卡片墙」。
 * 数据全部来自已加载的 /app-catalog 目录（零新接口、零后端改动）：
 * 横幅取该分类首个条目（服务端 sort 序），卡片墙列该分类全部条目。
 * 卡片不渲染看板缩略图：一个 iframe 就是一份完整发布快照（含脚本），
 * 一屏 17 张同时执行会拖垮首屏——缩略图仍只在条目对话欢迎态出现（ChatHome）。
 */
import { computed, ref } from 'vue'
import { useCatalogStore } from '../../stores/catalog'
import { useLocaleStore } from '../../stores/locale'
import type { CatalogCategory, CatalogEntry } from '../../types'
import SvgIcon from '../common/SvgIcon.vue'
import texts from './texts.json'

const emit = defineEmits<{ start: [entry: CatalogEntry]; open: [entry: CatalogEntry] }>()
const catalog = useCatalogStore()
const localeStore = useLocaleStore()

const t = texts.browse
const view = ref<'card' | 'list'>('card')

const category = computed<CatalogCategory | null>(
  () => catalog.categories.find((c) => c.code === catalog.browseCategory) ?? null,
)
const entries = computed<CatalogEntry[]>(() => category.value?.entries ?? [])
const featured = computed<CatalogEntry | null>(() => entries.value[0] ?? null)
const title = computed(() =>
  category.value ? localeStore.t('menu', `cat:${category.value.code}`, category.value.name) : '',
)

/** 条目说明：欢迎语首段（横幅用整段，卡片用首行摘要） */
function descOf(entry: CatalogEntry, max: number): string {
  const first = (entry.welcome_prompt ?? '').split('\n').map((s) => s.trim()).filter(Boolean)[0] ?? ''
  return first.length > max ? `${first.slice(0, max)}…` : first
}

/** 图标：entry 覆盖（'<' 开头按 SVG，否则按 emoji 文本），null 回落分类图标 */
function iconOf(entry: CatalogEntry): { kind: 'svg' | 'emoji'; value: string } {
  const raw = entry.icon_svg
  if (raw !== null && raw !== '') {
    return raw.startsWith('<') ? { kind: 'svg', value: raw } : { kind: 'emoji', value: raw }
  }
  return { kind: 'svg', value: category.value?.icon_svg ?? '' }
}
</script>

<template>
  <div class="app-browse mx-auto flex w-full max-w-[1080px] flex-col gap-4">
    <!-- 浏览页头：分类名 + 应用数 + 卡片/列表切换 -->
    <div class="app-browse__head flex items-center gap-2">
      <span class="text-title text-ink">{{ title }}</span>
      <span class="rounded-full bg-primary-light px-2 py-0.5 text-[11px] text-ink-secondary">
        {{ entries.length }} {{ t.count }}
      </span>
      <span class="flex-1"></span>
      <div class="flex items-center rounded-control border border-line bg-white p-0.5 text-[12px]">
        <button
          v-for="v in (['card', 'list'] as const)"
          :key="v"
          type="button"
          class="rounded-[6px] px-2.5 py-1 transition-colors"
          :class="view === v ? 'bg-primary text-white' : 'text-ink-secondary hover:bg-sidebar'"
          @click="view = v"
        >{{ v === 'card' ? t.view_card : t.view_list }}</button>
      </div>
    </div>

    <!-- 应用详情横幅：能问什么 + 绑了什么看板 + 工具闸口，右侧两个动作 -->
    <div
      v-if="featured"
      class="app-browse__banner flex flex-wrap items-center gap-4 rounded-card border border-line px-5 py-4"
      style="background: linear-gradient(120deg, rgb(var(--c-primary-light)) 0%, rgb(var(--c-panel)) 60%)"
    >
      <div class="min-w-[260px] flex-1">
        <div class="text-[16px] font-semibold text-ink">{{ featured.name }}</div>
        <div class="mt-1 max-w-[560px] text-[12.5px] leading-[1.6] text-ink-secondary">
          {{ descOf(featured, 120) || t.no_desc }}
        </div>
        <div class="mt-3 flex flex-wrap items-center gap-2 text-[11px]">
          <span v-if="featured.webapp" class="rounded-full bg-primary-soft px-2 py-0.5 text-ink-secondary">
            {{ t.tag_webapp }}
          </span>
          <span
            v-for="sk in featured.skills"
            :key="sk.code"
            class="rounded-full border border-line bg-white px-2 py-0.5 text-ink-secondary"
          >@{{ sk.code }}</span>
          <span class="rounded-full border border-line bg-white px-2 py-0.5 text-ink-faint">
            {{ featured.tools_enabled ? t.tag_tools_on : t.tag_tools_off }}
          </span>
        </div>
      </div>
      <div class="flex shrink-0 items-center gap-2">
        <button
          type="button"
          class="h-[34px] rounded-control bg-primary px-4 text-[13px] font-medium text-white transition-colors hover:bg-primary-hover"
          @click="emit('start', featured)"
        >{{ t.btn_start }}</button>
        <button
          v-if="featured.webapp"
          type="button"
          class="h-[34px] rounded-control border border-line bg-white px-4 text-[13px] text-ink-secondary transition-colors hover:border-primary hover:text-primary"
          @click="emit('open', featured)"
        >{{ t.btn_open }}</button>
      </div>
    </div>

    <!-- 空分类 -->
    <div v-if="entries.length === 0" class="rounded-card border border-dashed border-line px-5 py-8 text-center text-[13px] text-ink-faint">
      {{ t.empty }}
    </div>

    <!-- 卡片墙 -->
    <div v-else-if="view === 'card'" class="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-3">
      <div
        v-for="entry in entries"
        :key="entry.entry_id"
        class="app-browse__card group flex cursor-pointer flex-col rounded-card border border-line bg-white p-4 transition-shadow hover:shadow-card"
        @click="emit('start', entry)"
      >
        <div class="flex items-start gap-2.5">
          <span class="flex h-9 w-9 shrink-0 items-center justify-center rounded-control bg-sidebar text-ink-secondary">
            <span v-if="iconOf(entry).kind === 'emoji'" class="text-[18px] leading-none">{{ iconOf(entry).value }}</span>
            <SvgIcon v-else :svg="iconOf(entry).value" :size="18" />
          </span>
          <span class="min-w-0 flex-1">
            <span class="block truncate text-[14px] font-medium text-ink">{{ entry.name }}</span>
            <span v-if="entry.webapp" class="mt-0.5 block truncate text-[11px] text-ink-faint">{{ entry.webapp.title }}</span>
          </span>
        </div>
        <p class="mt-2.5 line-clamp-2 min-h-[34px] text-[12px] leading-[1.5] text-ink-secondary">
          {{ descOf(entry, 64) || t.no_desc }}
        </p>
        <div class="mt-2.5 flex items-center gap-1.5 border-t border-line pt-2.5 text-[11px] text-ink-faint">
          <span v-if="entry.skills[0]" class="truncate">@{{ entry.skills[0].code }}</span>
          <span v-if="entry.skills.length > 1" class="shrink-0">+{{ entry.skills.length - 1 }}</span>
          <span v-if="!entry.skills.length" class="shrink-0">{{ entry.tools_enabled ? t.tag_tools_on : t.tag_tools_off }}</span>
          <span class="ml-auto shrink-0 opacity-0 transition-opacity group-hover:opacity-100">{{ t.btn_start }} →</span>
        </div>
      </div>
    </div>

    <!-- 列表态 -->
    <div v-else class="overflow-hidden rounded-card border border-line bg-white">
      <div
        v-for="entry in entries"
        :key="entry.entry_id"
        class="app-browse__row flex cursor-pointer items-center gap-3 border-t border-line px-4 py-2.5 first:border-t-0 hover:bg-sidebar"
        @click="emit('start', entry)"
      >
        <span class="flex h-7 w-7 shrink-0 items-center justify-center rounded-control bg-sidebar text-ink-secondary">
          <span v-if="iconOf(entry).kind === 'emoji'" class="text-[15px] leading-none">{{ iconOf(entry).value }}</span>
          <SvgIcon v-else :svg="iconOf(entry).value" :size="15" />
        </span>
        <span class="w-[180px] shrink-0 truncate text-[13px] font-medium text-ink">{{ entry.name }}</span>
        <span class="min-w-0 flex-1 truncate text-[12px] text-ink-secondary">{{ descOf(entry, 64) }}</span>
        <span v-if="entry.webapp" class="shrink-0 truncate text-[11px] text-ink-faint">{{ t.tag_webapp }}</span>
        <button
          v-if="entry.webapp"
          type="button"
          class="shrink-0 rounded-control border border-line px-2.5 py-1 text-[12px] text-ink-secondary transition-colors hover:border-primary hover:text-primary"
          @click.stop="emit('open', entry)"
        >{{ t.btn_open }}</button>
      </div>
    </div>
  </div>
</template>
