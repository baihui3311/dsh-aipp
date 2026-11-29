<script setup lang="ts">
/**
 * 开关（第 12 期，设计稿 P17/P09b 的控件语言）：布尔设置一律用它，不再用原生复选框。
 * 选中态走中性近黑（`--c-primary`），不用品牌蓝——严格 ChatGPT 口径下彩色只留给
 * 成功/警告/危险这类数据语义。带 `role=switch` + `aria-checked`，键盘 Space/Enter 可切。
 */
const props = defineProps<{ modelValue: boolean; disabled?: boolean }>()
const emit = defineEmits<{ 'update:modelValue': [value: boolean] }>()

function toggle(): void {
  if (props.disabled) return
  emit('update:modelValue', !props.modelValue)
}
</script>

<template>
  <button
    type="button"
    role="switch"
    class="ui-switch"
    :class="modelValue ? 'ui-switch-on' : ''"
    :aria-checked="modelValue"
    :disabled="disabled"
    @click="toggle"
  >
    <span class="ui-switch-knob" />
  </button>
</template>

<style scoped>
.ui-switch {
  @apply relative inline-flex h-[20px] w-[34px] shrink-0 cursor-pointer items-center rounded-full border transition-colors duration-150;
  border-color: rgb(var(--c-line-strong));
  background: rgb(var(--c-muted));
}
.ui-switch-on {
  border-color: rgb(var(--c-primary));
  background: rgb(var(--c-primary));
}
.ui-switch-knob {
  @apply block h-[14px] w-[14px] rounded-full transition-transform duration-150;
  background: rgb(var(--c-panel));
  transform: translateX(2px);
}
.ui-switch-on .ui-switch-knob {
  transform: translateX(16px);
}
.ui-switch:disabled {
  @apply cursor-not-allowed opacity-45;
}
</style>
