<script setup lang="ts">
/**
 * 对话选择器行（2026-10-16 方案 B）：两层内容 = 第一层名称(+徽标) / 第二层副信息，
 * 右侧状态按 checkable 切「勾选框」或「✓」。四个选择器共用，差异只由 props 表达。
 * 语义色走 text-[#hex] 工具类（深色主题由 main.css 末尾重定向块接管）。
 */
withDefaults(
  defineProps<{
    label: string
    sub?: string
    icon?: string
    iconClass?: string
    badge?: string
    badgeClass?: string
    selected?: boolean
    active?: boolean
    disabled?: boolean
    checkable?: boolean
    checked?: boolean
  }>(),
  { sub: '', icon: '', iconClass: '', badge: '', badgeClass: '', selected: false, active: false, disabled: false, checkable: false, checked: false },
)

const emit = defineEmits<{ select: [] }>()
</script>

<template>
  <button
    type="button"
    role="option"
    class="pk-row"
    :class="[selected || checked ? 'pk-row-sel' : '', active && !selected && !checked ? 'pk-row-act' : '', disabled ? 'pk-row-dis' : '']"
    :aria-selected="selected || checked"
    :aria-disabled="disabled"
    @mousedown.prevent="!disabled && emit('select')"
  >
    <span v-if="checkable" class="pk-chk" :class="checked ? 'pk-chk-on' : ''">
      <svg v-if="checked" viewBox="0 0 24 24" width="11" height="11" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"><path d="M5 13l4 4 10-10" /></svg>
    </span>
    <svg v-else-if="icon" viewBox="0 0 24 24" class="pk-ic" :class="iconClass" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path :d="icon" /></svg>
    <span class="pk-two">
      <span class="pk-l1">
        {{ label }}
        <span v-if="badge" class="pk-bdg" :class="badgeClass">{{ badge }}</span>
      </span>
      <span v-if="sub" class="pk-l2">{{ sub }}</span>
    </span>
    <span v-if="!checkable && selected" class="pk-mark">
      <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 13l4 4 10-10" /></svg>
    </span>
    <slot name="right" />
  </button>
</template>

<style scoped>
.pk-row {
  display: flex;
  align-items: center;
  gap: 10px;
  width: 100%;
  padding: 9px 12px;
  text-align: left;
  background: transparent;
  border: 0;
  cursor: pointer;
  transition: background-color 0.12s ease;
}
.pk-two {
  flex: 1;
  min-width: 0;
  line-height: 1.3;
}
.pk-l1 {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13.5px;
  font-weight: 500;
  color: rgb(var(--c-ink));
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.pk-l2 {
  display: block;
  margin-top: 1px;
  font-size: 11.5px;
  font-weight: 400;
  color: rgb(var(--c-ink-faint));
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.pk-ic {
  width: 16px;
  height: 16px;
  flex: none;
  color: rgb(var(--c-ink-secondary));
}
.pk-chk {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 16px;
  height: 16px;
  flex: none;
  border: 1.5px solid rgb(var(--c-line-strong));
  border-radius: 5px;
  background: rgb(var(--c-panel));
  color: rgb(var(--c-panel));
}
.pk-chk-on {
  background: rgb(var(--c-ink));
  border-color: rgb(var(--c-ink));
  color: rgb(var(--c-primary-light));
}
.pk-bdg {
  flex: none;
  padding: 3px 5px;
  border-radius: 999px;
  background: rgb(var(--c-primary-light));
  font-size: 10px;
  line-height: 1;
  font-weight: 400;
  color: rgb(var(--c-ink-secondary));
}
.pk-mark {
  display: flex;
  flex: none;
  color: rgb(var(--c-ink));
}
.pk-row-sel {
  background: rgb(var(--c-primary-light));
}
.pk-row-act {
  background: rgb(var(--c-sidebar));
}
.pk-row:hover:not(.pk-row-sel):not(.pk-row-dis) {
  background: rgb(var(--c-sidebar));
}
.pk-row-dis {
  cursor: not-allowed;
}
.pk-row-dis .pk-l1 {
  color: rgb(var(--c-ghost));
}
.pk-row-dis .pk-l2 {
  color: rgb(var(--c-line-strong));
}
</style>
