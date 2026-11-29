<script setup lang="ts">
/**
 * 技能候选浮层（迭代 10 D10-21①；2026-10-16 方案 B 改版）。两种模式：
 * - mention：文本敲 @ 唤起（词元即查询，不出搜索框以免抢输入框焦点）；选中=插入词元并关闭
 * - menu：+ 菜单「技能」行唤起（搜索框 + 最近使用分组 + 多选勾选不关 + 已选汇总条）
 * 行改两层内容（名称 / 描述·触发词）：实测 43 个候选里 42 个 name 与 code 同名，
 * 原「code 圆徽 + 名称」等于把同一串字写两遍，故去掉圆徽。
 * 纯渲染件：候选集/高亮索引/加载态/多选状态由 InputCard 持有（键位亦在 InputCard 拦截）。
 * 文案全部来自 ./texts-skill.json。
 */
import { computed } from 'vue'
import texts from './texts-skill.json'
import PickerPopup from './PickerPopup.vue'
import PickerRow from './PickerRow.vue'
import type { SkillCandidate } from '../../types'

const ICON_SKILL = 'M12 2l3 7h7l-5.5 4 2 7L12 16l-6.5 4 2-7L2 9h7z'

const props = withDefaults(
  defineProps<{
    items: SkillCandidate[]
    activeIndex: number
    loading: boolean
    canUpload: boolean
    mode?: 'mention' | 'menu'
    keyword?: string
    recentCount?: number
    selectedCodes?: string[]
  }>(),
  { mode: 'mention', keyword: '', recentCount: 0, selectedCodes: () => [] },
)

const emit = defineEmits<{
  select: [SkillCandidate]
  upload: []
  clear: []
  done: []
  'update:keyword': [string]
}>()

const t = texts.mention
const isMenu = computed(() => props.mode === 'menu')
const recent = computed(() => (isMenu.value ? props.items.slice(0, props.recentCount) : []))
const rest = computed(() => (isMenu.value ? props.items.slice(props.recentCount) : props.items))
const isEmpty = computed(() => !props.loading && props.items.length === 0)
/** 搜索框由宿主决定：menu 模式且候选 ≥8 才出（<8 条不必多一次点击） */
const searchPlaceholder = computed(() => (isMenu.value && props.items.length >= 8 ? t.search_placeholder : ''))
const meta = computed(() => (isEmpty.value || props.loading ? '' : t.meta_count.replace('{n}', String(props.items.length))))

function subOf(item: SkillCandidate): string {
  const d = item.description ?? ''
  return d.length > 0 ? d : item.triggers.join('、')
}
</script>

<template>
  <PickerPopup
    :width="380"
    :title="isMenu ? t.title : ''"
    :meta="meta"
    :keyword="keyword"
    :search-placeholder="searchPlaceholder"
    :loading="loading"
    :loading-text="t.loading"
    :empty="isEmpty"
    :empty-text="t.empty"
    :hint="isMenu ? t.hint_multi : t.hint_nav"
    @update:keyword="emit('update:keyword', $event)"
  >
    <template v-if="isMenu && recent.length > 0">
      <div class="pk-gl">{{ t.group_recent }}</div>
      <PickerRow
        v-for="(item, i) in recent"
        :key="item.code"
        :label="item.name"
        :sub="subOf(item)"
        :icon="ICON_SKILL"
        icon-class="text-[#6b3fd4]"
        checkable
        :checked="selectedCodes.includes(item.code)"
        :active="i === activeIndex"
        @select="emit('select', item)"
      />
      <div class="pk-gl">{{ t.group_all }}</div>
      <PickerRow
        v-for="(item, i) in rest"
        :key="item.code"
        :label="item.name"
        :sub="subOf(item)"
        :icon="ICON_SKILL"
        icon-class="text-[#6b3fd4]"
        checkable
        :checked="selectedCodes.includes(item.code)"
        :active="recent.length + i === activeIndex"
        @select="emit('select', item)"
      />
    </template>
    <template v-else>
      <PickerRow
        v-for="(item, i) in items"
        :key="item.code"
        :label="item.name"
        :sub="subOf(item)"
        :icon="ICON_SKILL"
        icon-class="text-[#6b3fd4]"
        :checkable="isMenu"
        :checked="isMenu && selectedCodes.includes(item.code)"
        :active="i === activeIndex"
        @select="emit('select', item)"
      />
    </template>

    <template #foot>
      <div v-if="isMenu" class="pk-bar">
        <span class="pk-bar-l">{{ t.selected_count.replace('{n}', String(selectedCodes.length)) }} · {{ t.selected_hint }}</span>
        <span class="pk-acts">
          <button type="button" class="pk-btn-ghost" @mousedown.prevent="emit('clear')">{{ t.clear }}</button>
          <button type="button" class="pk-btn-dark" @mousedown.prevent="emit('done')">{{ t.done }}</button>
        </span>
      </div>
      <!-- 上传行常驻列表下方（不随 43 条一起滚出可视区，保持现网可发现性） -->
      <div v-if="canUpload" class="pk-upload">
        <button type="button" class="pk-upload-btn" @mousedown.prevent="emit('upload')">
          <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" /><path d="M17 8l-5-5-5 5" /><path d="M12 3v12" /></svg>
          <span>{{ t.upload_action }}</span>
        </button>
      </div>
    </template>
  </PickerPopup>
</template>

<style scoped>
.pk-upload {
  border-top: 1px solid rgb(var(--c-line));
  padding: 3px 6px;
}
.pk-upload-btn {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  padding: 5px 8px;
  border: 0;
  border-radius: 8px;
  background: transparent;
  font-size: 12.5px;
  text-align: left;
  color: rgb(var(--c-ink-secondary));
  cursor: pointer;
}
.pk-upload-btn:hover {
  background: rgb(var(--c-primary-light));
  color: rgb(var(--c-ink));
}
</style>
