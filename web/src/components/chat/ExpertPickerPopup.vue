<script setup lang="ts">
/**
 * 专家套件选择浮层（迭代 10 D10-22；2026-10-16 方案 B 改版）：
 * - 触发位=+ 菜单「专家套件」行；候选源 listExpertOptions（闸=agent:chat，仅 active）
 * - 两层行（名称 / code）+ 搜索（≥8 项）+ 分组「本会话已绑定 / 可切换为」；
 *   契约无解绑语义 → 不提供清除入口，底部说明「仅可切换，不可解绑」
 * 纯渲染件：候选集/高亮索引/加载态/错误态由 InputCard 持有。文案全部来自 ./texts-expert.json。
 */
import { computed } from 'vue'
import texts from './texts-expert.json'
import PickerPopup from './PickerPopup.vue'
import PickerRow from './PickerRow.vue'
import type { ExpertOption } from '../../types'

const ICON_EXPERT = 'M12 2l8 4v6c0 5-3.5 8-8 10-4.5-2-8-5-8-10V6l8-4z'

const props = withDefaults(
  defineProps<{
    items: ExpertOption[]
    loading: boolean
    error: boolean
    currentId: number | null
    activeIndex?: number
    keyword?: string
    splitIndex?: number
  }>(),
  { activeIndex: -1, keyword: '', splitIndex: 0 },
)

const emit = defineEmits<{ select: [ExpertOption]; 'update:keyword': [string] }>()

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
    :hint-warn="t.hint_lock"
  >
    <template v-if="splitIndex > 0">
      <div class="pk-gl">{{ t.group_bound }}</div>
      <PickerRow
        v-for="(item, i) in head"
        :key="item.id"
        :label="item.name"
        :sub="item.code"
        :icon="ICON_EXPERT"
        icon-class="text-[#12805c]"
        :badge="item.id === currentId ? t.badge_bound : ''"
        :selected="item.id === currentId"
        :active="i === activeIndex"
        @select="emit('select', item)"
      />
      <div class="pk-gl">{{ t.group_others }}</div>
      <PickerRow
        v-for="(item, i) in tail"
        :key="item.id"
        :label="item.name"
        :sub="item.code"
        :icon="ICON_EXPERT"
        icon-class="text-[#12805c]"
        :selected="item.id === currentId"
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
        :icon="ICON_EXPERT"
        icon-class="text-[#12805c]"
        :selected="item.id === currentId"
        :active="i === activeIndex"
        @select="emit('select', item)"
      />
    </template>
  </PickerPopup>
</template>
