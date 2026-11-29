<script setup lang="ts">
/**
 * 智能体选择浮层（2026-09-09 改浮层；2026-10-16 方案 B 改版）：
 * - 触发位=+ 菜单「智能体」行（二级浮层）或文本 @ 同位先例；候选源 listAgentOptions（闸=agent:chat，仅 published）
 * - 两层行（名称 / code）+ 搜索（≥8 项）+ 分组「当前对话 / 其他智能体」+ ↑↓/Enter/Esc 键位
 * - 切换会另起新对话（丢当前上下文）→ 底部常驻琥珀警告；现网零提示
 * 纯渲染件：候选集/高亮索引/加载态/错误态由 InputCard 持有。文案全部来自 ./texts-agent.json。
 */
import { computed } from 'vue'
import texts from './texts-agent.json'
import PickerPopup from './PickerPopup.vue'
import PickerRow from './PickerRow.vue'
import type { AgentOption } from '../../types'

const ICON_AGENT = 'M12 4a4 4 0 1 1 0 8 4 4 0 0 1 0-8M4 20c0-4 4-6 8-6s8 2 8 6'

const props = withDefaults(
  defineProps<{
    items: AgentOption[]
    loading: boolean
    error: boolean
    currentCode: string | null
    activeIndex?: number
    keyword?: string
    splitIndex?: number
  }>(),
  { activeIndex: -1, keyword: '', splitIndex: 0 },
)

const emit = defineEmits<{ select: [AgentOption]; 'update:keyword': [string] }>()

const t = texts.picker
const isEmpty = computed(() => !props.loading && !props.error && props.items.length === 0)
const meta = computed(() => (props.loading || props.error || isEmpty.value ? '' : t.meta_count.replace('{n}', String(props.items.length))))
const searchPlaceholder = computed(() => (props.items.length >= 8 ? t.search_placeholder : ''))
const head = computed(() => (props.splitIndex > 0 ? props.items.slice(0, props.splitIndex) : []))
const tail = computed(() => (props.splitIndex > 0 ? props.items.slice(props.splitIndex) : props.items))
</script>

<template>
  <PickerPopup
    :width="320"
    :title="t.title"
    :meta="meta"
    :keyword="keyword"
    :search-placeholder="searchPlaceholder"
    :loading="loading"
    :loading-text="t.loading"
    :error-text="error ? t.error : ''"
    :empty="isEmpty"
    :empty-text="t.empty"
    :hint="t.hint_nav"
    :hint-warn="t.warn_switch"
    @update:keyword="emit('update:keyword', $event)"
  >
    <template v-if="splitIndex > 0">
      <div class="pk-gl">{{ t.group_current }}</div>
      <PickerRow
        v-for="(item, i) in head"
        :key="item.id"
        :label="item.name"
        :sub="item.code"
        :icon="ICON_AGENT"
        icon-class="text-[#157eec]"
        :selected="item.code === currentCode"
        :active="i === activeIndex"
        @select="emit('select', item)"
      />
      <div class="pk-gl">{{ t.group_others }}</div>
      <PickerRow
        v-for="(item, i) in tail"
        :key="item.id"
        :label="item.name"
        :sub="item.code"
        :icon="ICON_AGENT"
        icon-class="text-[#157eec]"
        :selected="item.code === currentCode"
        :active="head.length + i === activeIndex"
        @select="emit('select', item)"
      />
    </template>
    <template v-else>
      <PickerRow
        v-for="(item, i) in tail"
        :key="item.id"
        :label="item.name"
        :sub="item.code"
        :icon="ICON_AGENT"
        icon-class="text-[#157eec]"
        :selected="item.code === currentCode"
        :active="i === activeIndex"
        @select="emit('select', item)"
      />
    </template>
  </PickerPopup>
</template>
