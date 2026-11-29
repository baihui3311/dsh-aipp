<script setup lang="ts">
/**
 * 模型通道选择浮层（2026-09-12 / 027 会话级通道绑定；2026-10-16 方案 B 改版）：
 * - 触发位=工具行右侧两层胶囊（通道从 + 菜单独立出来）；候选源 listModelChannelOptions
 *   （闸=agent:chat，仅 active，默认通道置顶；零 base_url/零密钥回显）
 * - 两层行：第一层通道名（+「默认」徽标），第二层 <code>model_name</code> · provider · code
 *   —— 库里通道名与模型名并不相同（如 GLM-5.3-Flash 打的是 glm-5.3-flash），同行挤压会丢信息
 * - 分组「默认 / 其他通道」；续聊锁定态非选中行置灰并说明「切换仅在新聊天可用」
 * 纯渲染件：候选集/高亮索引/加载态/错误态由 InputCard 持有。文案全部来自 ./texts-channel.json。
 */
import { computed } from 'vue'
import texts from './texts-channel.json'
import PickerPopup from './PickerPopup.vue'
import PickerRow from './PickerRow.vue'
import type { ModelChannelOption } from '../../types'

const ICON_CHANNEL = 'M3 5h18v6H3zM3 14h18v6H3z'

const props = withDefaults(
  defineProps<{
    items: ModelChannelOption[]
    loading: boolean
    error: boolean
    currentCode: string | null
    locked?: boolean
    activeIndex?: number
    splitIndex?: number
  }>(),
  { locked: false, activeIndex: -1, splitIndex: 0 },
)

const t = texts.picker
const emit = defineEmits<{ select: [ModelChannelOption] }>()
const isEmpty = computed(() => !props.loading && !props.error && props.items.length === 0)
const meta = computed(() =>
  props.loading || props.error || isEmpty.value ? '' : props.locked ? t.meta_locked : t.meta.replace('{n}', String(props.items.length)),
)
const searchPlaceholder = computed(() => (props.items.length >= 8 ? t.search_placeholder : ''))
const head = computed(() => (props.splitIndex > 0 ? props.items.slice(0, props.splitIndex) : []))
const tail = computed(() => (props.splitIndex > 0 ? props.items.slice(props.splitIndex) : props.items))

/** 第二层：模型名 · provider · code（锁定态改说沿用/可换的时机） */
function subOf(item: ModelChannelOption): string {
  const base = `${item.model_name} · ${item.provider} · ${item.code}`
  if (!props.locked) return base
  return item.code === props.currentCode ? `${base} · ${t.sub_follow}` : t.sub_locked_row
}
</script>

<template>
  <PickerPopup
    :width="326"
    :title="t.title"
    :meta="meta"
    :keyword="''"
    :search-placeholder="searchPlaceholder"
    :loading="loading"
    :loading-text="t.loading"
    :error-text="error ? t.error : ''"
    :empty="isEmpty"
    :empty-text="t.empty"
    :hint="locked ? t.hint_locked : t.hint"
    :hint-warn="locked ? t.hint_locked_cta : ''"
  >
    <template v-if="splitIndex > 0">
      <div class="pk-gl">{{ t.group_default }}</div>
      <PickerRow
        v-for="(item, i) in head"
        :key="item.id"
        :label="item.name"
        :sub="subOf(item)"
        :icon="ICON_CHANNEL"
        :badge="item.is_default ? t.badge_default : ''"
        :badge-class="item.is_default ? 'text-[#157eec]' : ''"
        :selected="item.code === currentCode"
        :disabled="locked && item.code !== currentCode"
        :active="i === activeIndex"
        @select="emit('select', item)"
      />
      <div class="pk-gl">{{ t.group_others }}</div>
      <PickerRow
        v-for="(item, i) in tail"
        :key="item.id"
        :label="item.name"
        :sub="subOf(item)"
        :icon="ICON_CHANNEL"
        :selected="item.code === currentCode"
        :disabled="locked"
        :active="head.length + i === activeIndex"
        @select="emit('select', item)"
      />
    </template>
    <template v-else>
      <PickerRow
        v-for="(item, i) in tail"
        :key="item.id"
        :label="item.name"
        :sub="subOf(item)"
        :icon="ICON_CHANNEL"
        :selected="item.code === currentCode"
        :disabled="locked"
        :active="i === activeIndex"
        @select="emit('select', item)"
      />
    </template>
  </PickerPopup>
</template>
