<script setup lang="ts">
/**
 * 目录卡片（2026-10-16 能力目录改版，设计稿 §2 卡片 anatomy）：固定 6 槽，
 * ① 图标 32（`#icon` 插槽可换真实缩略图/头像）② 名称 14/500 + 副行 11
 * ③ 描述两行 line-clamp ④ 标签行 ≤4（可点即筛选）⑤ meta = 关系计数 + 时间 ⑥ 右上状态位。
 *
 * 操作分层口径：卡上只留「开关 + 一个高频动作」，其余走 `menu`（RowMenu）或详情 hero；
 * 开关是即时动作不弹确认，需要确认的停用/删除一律进 ··· 菜单。
 * 整卡可点进详情（`clickable`），hover 右下浮出「详情 →」。
 */
import RowMenu, { type RowMenuItem } from '../common/RowMenu.vue'
import SvgIcon from '../common/SvgIcon.vue'

export type CatalogTone = 'muted' | 'ok' | 'warn' | 'err' | 'info' | 'skill' | 'ink'

export interface CatalogTag {
  text: string
  tone?: CatalogTone
  mono?: boolean
  /** 传了 key 即可点（页面把它写进搜索框或筛选器） */
  key?: string
}

export interface CatalogAction {
  key: string
  label: string
  danger?: boolean
  disabled?: boolean
}

const props = withDefaults(
  defineProps<{
    name: string
    sub?: string
    desc?: string
    /** 元数据图标内部标记（SvgIcon 口径）；`#icon` 插槽优先 */
    icon?: string | null
    iconPath?: string
    iconClass?: string
    tags?: CatalogTag[]
    meta?: string[]
    status?: string
    statusTone?: CatalogTone
    /** 传了即渲染右上开关（即时动作） */
    switchOn?: boolean | null
    switchDisabled?: boolean
    switchTitle?: string
    actions?: CatalogAction[]
    menu?: RowMenuItem[]
    detailLabel?: string
    clickable?: boolean
  }>(),
  { switchOn: null, clickable: true, detailLabel: '详情' },
)

const emit = defineEmits<{
  open: []
  toggle: []
  action: [key: string]
  menu: [key: string]
  tag: [key: string]
}>()

const TONE: Record<CatalogTone, string> = {
  muted: 'bg-sidebar text-ink-secondary',
  ok: 'bg-[#ecfdf3] text-[#12805c]',
  warn: 'bg-[#fffaeb] text-[#b25e09]',
  err: 'bg-[#fef2f2] text-[#c0342b]',
  info: 'bg-[#eff6ff] text-[#157eec]',
  skill: 'bg-[#f7f0fd] text-[#6b3fd4]',
  ink: 'bg-ink text-white',
}
function toneClass(tone?: CatalogTone): string {
  return TONE[tone ?? 'muted']
}

function onCardClick(): void {
  if (props.clickable) emit('open')
}
</script>

<template>
  <div
    class="cat-card group"
    :class="{ 'cat-card--link': clickable }"
    :role="clickable ? 'button' : undefined"
    :tabindex="clickable ? 0 : undefined"
    @click="onCardClick"
    @keydown.enter.prevent="onCardClick"
  >
    <!-- ⑥ 右上状态位 -->
    <div v-if="status || switchOn !== null" class="cat-card__badge">
      <span v-if="status" class="cat-tag" :class="toneClass(statusTone)">{{ status }}</span>
      <button
        v-if="switchOn !== null"
        type="button"
        class="cat-sw"
        :class="{ 'is-on': switchOn }"
        :disabled="switchDisabled"
        :title="switchTitle"
        @click.stop="emit('toggle')"
      >
        <i></i>
      </button>
    </div>

    <!-- ① 图标 + ② 名称/副行 -->
    <div class="cat-card__r1">
      <span class="cat-card__ic" :class="iconClass">
        <slot name="icon">
          <SvgIcon v-if="icon" :svg="icon" :size="16" />
          <svg v-else-if="iconPath" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path :d="iconPath" /></svg>
        </slot>
      </span>
      <span class="cat-card__nm">
        <span class="t">{{ name }}</span>
        <span v-if="sub" class="s">{{ sub }}</span>
      </span>
    </div>

    <!-- ③ 描述 -->
    <p v-if="desc" class="cat-card__ds">{{ desc }}</p>
    <p v-else class="cat-card__ds cat-card__ds--empty">—</p>

    <!-- ④ 标签行 -->
    <div v-if="tags?.length" class="cat-card__tags">
      <button
        v-for="(tg, i) in tags.slice(0, 4)"
        :key="i"
        type="button"
        class="cat-tag"
        :class="[toneClass(tg.tone), tg.mono ? 'font-mono' : '', tg.key ? 'cat-tag--btn' : '']"
        @click.stop="tg.key && emit('tag', tg.key)"
      >
        {{ tg.text }}
      </button>
    </div>

    <!-- ⑤ meta + 操作 -->
    <div class="cat-card__ft">
      <span v-for="(m, i) in meta ?? []" :key="i" class="truncate">{{ m }}</span>
      <span
        v-for="a in actions ?? []"
        :key="a.key"
        class="cat-btn"
        :class="{ 'cat-btn--danger': a.danger }"
        role="button"
        tabindex="0"
        @click.stop="!a.disabled && emit('action', a.key)"
        @keydown.enter.stop.prevent="!a.disabled && emit('action', a.key)"
      >{{ a.label }}</span>
      <span v-if="menu?.length" class="inline-flex" @click.stop><RowMenu :items="menu" @select="(k) => emit('menu', k)" /></span>
      <span v-if="clickable && detailLabel" class="cat-card__go">{{ detailLabel }} →</span>
    </div>

    <slot name="foot" />
  </div>
</template>
