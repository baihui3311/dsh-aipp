<script setup lang="ts">
/**
 * 配置值输入控件（迭代 10 T21，PRD §7.4）：按 value_type 渲染——
 * string 文本 / int 数字 / bool 开关（写出 'true'/'false'）/ json 多行文本（本地 JSON.parse 预校验由父级负责）。
 * 模型统一为字符串（契约 cfg_value 恒为 string，服务端写路径做类型校验）。
 */
import { computed } from 'vue'
import type { ConfigValueType } from '../../types'
import { isBoolOn, sysconfigTexts } from './sysconfigShared'

const props = defineProps<{
  valueType: ConfigValueType
  modelValue: string
  disabled?: boolean
}>()

const emit = defineEmits<{
  'update:modelValue': [string]
}>()

const t = sysconfigTexts

const boolOn = computed(() => isBoolOn(props.modelValue))

function onToggle(): void {
  if (props.disabled) return
  emit('update:modelValue', boolOn.value ? 'false' : 'true')
}
</script>

<template>
  <!-- bool：开关（写出 'true'/'false'，词表同服务端） -->
  <button
    v-if="valueType === 'bool'"
    type="button"
    class="flex h-6 w-11 items-center rounded-full px-0.5 transition-colors"
    :class="[boolOn ? 'bg-primary justify-end' : 'bg-line justify-start', disabled ? 'opacity-60' : '']"
    :disabled="disabled"
    @click="onToggle"
  >
    <span class="h-5 w-5 rounded-full bg-white shadow-sm"></span>
    <span class="sr-only">{{ boolOn ? t.view.bool_on : t.view.bool_off }}</span>
  </button>

  <!-- int：数字输入（模型保持字符串） -->
  <input
    v-else-if="valueType === 'int'"
    :value="modelValue"
    type="number"
    step="1"
    :disabled="disabled"
    class="w-40 rounded-control border border-line px-3 py-1.5 text-body text-ink outline-none transition-colors focus:border-primary disabled:bg-sidebar disabled:text-ink-faint"
    @input="emit('update:modelValue', ($event.target as HTMLInputElement).value)"
  />

  <!-- json：多行文本 -->
  <textarea
    v-else-if="valueType === 'json'"
    :value="modelValue"
    rows="3"
    :disabled="disabled"
    class="w-full resize-y rounded-control border border-line px-3 py-1.5 font-mono text-[12px] text-ink outline-none transition-colors focus:border-primary disabled:bg-sidebar disabled:text-ink-faint"
    @input="emit('update:modelValue', ($event.target as HTMLTextAreaElement).value)"
  ></textarea>

  <!-- string：单行文本 -->
  <input
    v-else
    :value="modelValue"
    type="text"
    :disabled="disabled"
    class="w-full max-w-[320px] rounded-control border border-line px-3 py-1.5 text-body text-ink outline-none transition-colors focus:border-primary disabled:bg-sidebar disabled:text-ink-faint"
    @input="emit('update:modelValue', ($event.target as HTMLInputElement).value)"
  />
</template>
