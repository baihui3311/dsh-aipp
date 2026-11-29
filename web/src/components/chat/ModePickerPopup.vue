<script setup lang="ts">
/**
 * 权限档位选择浮层（2.1.48 三档权限，codex approval-presets 对照）：
 * 触发位=+ 菜单「权限档位」行；三档静态项（readonly/auto/full），续聊锁定态非选中行
 * 置灰并说明「切换仅在新聊天可用」。纯渲染件：当前值/锁定态由宿主 InputCard 持有。
 * 文案全部来自 ./texts-mode.json。
 */
import { computed } from 'vue'
import texts from './texts-mode.json'
import PickerPopup from './PickerPopup.vue'
import PickerRow from './PickerRow.vue'

const ICON_SHIELD = 'M12 2l8 4v6c0 5-3.5 8-8 10-4.5-2-8-5-8-10V6l8-4z'

const props = withDefaults(
  defineProps<{
    currentMode: string | null
    locked?: boolean
  }>(),
  { currentMode: null, locked: false },
)

const t = texts.picker
const emit = defineEmits<{ select: [mode: string] }>()

const items = computed(() => [
  { mode: 'readonly', label: t.readonly_label, sub: t.readonly_sub },
  { mode: 'auto', label: t.auto_label, sub: t.auto_sub },
  { mode: 'full', label: t.full_label, sub: t.full_sub },
])

function subOf(mode: string): string {
  const item = items.value.find((i) => i.mode === mode)
  const base = item?.sub ?? ''
  if (!props.locked) return base
  return mode === (props.currentMode ?? 'auto') ? `${base} · ${t.sub_follow}` : t.sub_locked_row
}
</script>

<template>
  <PickerPopup
    :width="326"
    :title="t.title"
    :meta="locked ? t.meta_locked : t.meta"
    :keyword="''"
    :search-placeholder="''"
    :loading="false"
    :error-text="''"
    :empty="false"
    :hint="locked ? t.hint_locked : t.hint"
    :hint-warn="locked ? t.hint_locked_cta : ''"
  >
    <PickerRow
      v-for="item in items"
      :key="item.mode"
      :label="item.label"
      :sub="subOf(item.mode)"
      :icon="ICON_SHIELD"
      :selected="item.mode === (currentMode ?? 'auto')"
      :disabled="locked && item.mode !== (currentMode ?? 'auto')"
      @select="emit('select', item.mode)"
    />
  </PickerPopup>
</template>
