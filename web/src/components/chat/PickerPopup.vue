<script setup lang="ts">
/**
 * 对话选择器浮层壳（2026-10-16 方案 B）：标题行 + 搜索框 + 内滚列表 + 底部提示。
 * 四个选择器（技能/智能体/专家套件/模型通道）共用；定位由宿主 InputCard 的 composer-layer 负责。
 * 样式全部走 CSS 变量令牌（--c-panel/--c-line/--c-ink…），深色主题自动跟随，无需重定向块。
 */
import { computed } from 'vue'

const props = withDefaults(
  defineProps<{
    title?: string
    meta?: string
    width?: number
    keyword?: string
    searchPlaceholder?: string
    loading?: boolean
    loadingText?: string
    errorText?: string
    empty?: boolean
    emptyText?: string
    hint?: string
    hintWarn?: string
  }>(),
  { width: 320, title: '', meta: '', keyword: '', searchPlaceholder: '', loading: false, loadingText: '', errorText: '', empty: false, emptyText: '', hint: '', hintWarn: '' },
)

const emit = defineEmits<{ 'update:keyword': [string] }>()

/** 有 placeholder 才出搜索框（@文本触发模式下词元本身即查询，不抢输入框焦点） */
const showSearch = computed(() => props.searchPlaceholder.length > 0)
/** 状态行只在 loading / error / empty 三种态出现——有候选时留空，让列表插槽渲染 */
const stateText = computed(() => {
  if (props.loading) return props.loadingText
  if (props.errorText) return props.errorText
  return props.empty ? props.emptyText : ''
})
</script>

<template>
  <div class="pk-pop" :style="{ width: width + 'px' }" role="listbox">
    <div v-if="title || meta" class="pk-hd">
      <slot name="title">
        <span v-if="title" class="pk-hd-t">{{ title }}</span>
      </slot>
      <span v-if="meta" class="pk-hd-s">{{ meta }}</span>
    </div>
    <label v-if="showSearch" class="pk-srch">
      <svg viewBox="0 0 24 24" class="pk-ic" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><circle cx="11" cy="11" r="7" /><path d="M20 20l-3.5-3.5" /></svg>
      <input
        class="pk-srch-in"
        type="text"
        :value="keyword"
        :placeholder="searchPlaceholder"
        @input="emit('update:keyword', ($event.target as HTMLInputElement).value)"
      />
      <span v-if="meta && !title" class="pk-hd-s">{{ meta }}</span>
    </label>
    <div v-if="stateText" class="pk-msg">{{ stateText }}</div>
    <div v-else class="pk-list"><slot /></div>
    <slot name="foot" />
    <div v-if="hint || hintWarn" class="pk-foot">
      <span>{{ hint }}</span>
      <span v-if="hintWarn" class="pk-warn text-[#b25e09]">{{ hintWarn }}</span>
    </div>
  </div>
</template>

<style scoped>
.pk-pop {
  display: flex;
  flex-direction: column;
  overflow: hidden;
  border: 1px solid rgb(var(--c-line));
  border-radius: 14px;
  background: rgb(var(--c-panel));
  box-shadow: 0 8px 28px rgb(0 0 0 / 14%);
}
.pk-hd {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 9px 12px 7px;
  border-bottom: 1px solid rgb(var(--c-line));
}
.pk-hd-t {
  font-size: 12.5px;
  font-weight: 600;
  color: rgb(var(--c-ink));
}
.pk-hd-s {
  margin-left: auto;
  font-size: 11px;
  color: rgb(var(--c-ink-faint));
  white-space: nowrap;
}
.pk-srch {
  display: flex;
  align-items: center;
  gap: 8px;
  height: 34px;
  margin: 8px;
  padding: 0 10px;
  border-radius: 10px;
  background: rgb(var(--c-primary-light));
}
.pk-srch-in {
  flex: 1;
  min-width: 0;
  border: 0;
  background: transparent;
  font-size: 13px;
  line-height: 1.4;
  color: rgb(var(--c-ink));
  outline: none;
}
.pk-srch-in::placeholder {
  color: rgb(var(--c-ink-faint));
}
.pk-ic {
  width: 14px;
  height: 14px;
  flex: none;
  color: rgb(var(--c-ink-faint));
}
.pk-list {
  /* 4 行可见 + 内滚：整层高度须落在输入卡上方可用空间内（before 无上限撑到 2822px 顶出视口） */
  max-height: 196px;
  overflow-y: auto;
  flex: 0 1 auto;
}
.pk-msg {
  padding: 12px;
  font-size: 12px;
  color: rgb(var(--c-ink-faint));
}
.pk-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 7px 12px;
  border-top: 1px solid rgb(var(--c-line));
  background: rgb(var(--c-sidebar));
  font-size: 11px;
  line-height: 1.5;
  color: rgb(var(--c-ink-faint));
}
.pk-warn {
  white-space: nowrap;
}
</style>
