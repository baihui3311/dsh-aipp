<script setup lang="ts">
/**
 * 智能体版本历史抽屉（PRD 5.1；契约 §7.2 GET /agents/{id}/versions）。
 * - 版本列表（v 倒序）：版本号 / 变更说明 / 操作者 / 时间，行内展开 definition_json 字段快照
 * - 快照对比（v1/v2…）：两个版本下拉逐字段对比，差异行高亮
 * 文案全部来自 texts.json（UI 框架层常量）。
 */
import { computed, onMounted, ref } from 'vue'
import { ApiError } from '../../api/http'
import { getAgentVersions } from '../../api/agent'
import { fmtDateTime } from '../../utils/format'
import texts from './texts.json'
import type { AgentDefinition, AgentItem, AgentVersionItem } from '../../types'

const props = defineProps<{ agent: AgentItem }>()
const emit = defineEmits<{ close: [] }>()

const t = texts

const items = ref<AgentVersionItem[]>([])
const loading = ref(true)
const errorCode = ref<number | null>(null)
/** 展开 definition 的版本号集合 */
const expanded = ref<Record<number, boolean>>({})
/** 对比两侧版本号（默认=最新与次新） */
const compareLeft = ref<number | null>(null)
const compareRight = ref<number | null>(null)

/** 对比字段清单（定义快照六内容字段 + code，共享约定 46） */
const compareFields = computed(() => [
  { key: 'name', label: t.versions.field_name },
  { key: 'category_code', label: t.versions.field_category },
  { key: 'model', label: t.versions.field_model },
  { key: 'system_prompt', label: t.versions.field_system_prompt },
  { key: 'welcome_prompt', label: t.versions.field_welcome_prompt },
  { key: 'guardrails_json', label: t.versions.field_guardrails },
])

function definitionOf(version: number | null): AgentDefinition | null {
  if (version === null) return null
  return items.value.find((x) => x.version === version)?.definition_json ?? null
}

interface CompareRow {
  key: string
  label: string
  left: string
  right: string
  changed: boolean
}

const compareRows = computed<CompareRow[]>(() => {
  const left = definitionOf(compareLeft.value)
  const right = definitionOf(compareRight.value)
  if (!left || !right) return []
  return compareFields.value.map((f) => {
    const lv = (left as unknown as Record<string, string | null>)[f.key]
    const rv = (right as unknown as Record<string, string | null>)[f.key]
    return {
      key: f.key,
      label: f.label,
      left: lv ?? '',
      right: rv ?? '',
      changed: (lv ?? '') !== (rv ?? ''),
    }
  })
})

const compareIdentical = computed(
  () => compareRows.value.length > 0 && compareRows.value.every((r) => !r.changed),
)

function toggleExpand(version: number): void {
  expanded.value[version] = !expanded.value[version]
}

function definitionRows(def: AgentDefinition): Array<{ label: string; value: string }> {
  return compareFields.value.map((f) => ({
    label: f.label,
    value: (def as unknown as Record<string, string | null>)[f.key] ?? '',
  }))
}

async function load(): Promise<void> {
  loading.value = true
  errorCode.value = null
  try {
    const data = await getAgentVersions(props.agent.id)
    items.value = data.items
    compareLeft.value = data.items.length > 1 ? data.items[1].version : (data.items[0]?.version ?? null)
    compareRight.value = data.items[0]?.version ?? null
  } catch (e) {
    errorCode.value = e instanceof ApiError ? e.code : -1
  } finally {
    loading.value = false
  }
}

onMounted(() => {
  void load()
})
</script>

<template>
  <!-- 遮罩 + 右侧抽屉 -->
  <div class="fixed inset-0 z-40 bg-black/30" @click="emit('close')"></div>
  <aside class="drawer drawer--wide">
    <!-- 头部 -->
    <div class="flex items-center justify-between border-b border-line px-5 py-4">
      <div class="text-title text-ink">{{ t.versions.title_prefix }}{{ agent.name }}</div>
      <button
        type="button"
        class="flex h-8 w-8 items-center justify-center rounded-full text-ink-faint transition-colors hover:bg-sidebar hover:text-ink"
        @click="emit('close')"
      >
        <svg viewBox="0 0 24 24" class="h-4 w-4" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M18 6 6 18M6 6l12 12" /></svg>
      </button>
    </div>

    <div class="min-h-0 flex-1 overflow-y-auto px-5 py-4">
      <div v-if="loading" class="py-16 text-center text-body text-ink-faint">{{ t.versions.loading }}</div>
      <div v-else-if="errorCode !== null" class="py-16 text-center">
        <div class="text-body text-ink-secondary">{{ (texts.errors as Record<string, string>)[String(errorCode)] ?? texts.errors.fallback }}</div>
        <button
          type="button"
          class="mt-4 rounded-control border border-line bg-white px-5 py-2 text-[13px] text-ink-secondary hover:border-primary hover:text-primary"
          @click="load"
        >
          {{ t.page.retry }}
        </button>
      </div>
      <div v-else-if="items.length === 0" class="py-16 text-center text-body text-ink-faint">{{ t.versions.empty }}</div>

      <template v-else>
        <!-- 快照对比区 -->
        <div class="mb-4 rounded-card border border-line bg-sidebar p-3">
          <div class="mb-2 flex items-center gap-2 text-[12px] font-medium text-ink-secondary">
            {{ t.versions.compare_title }}
            <span class="font-normal text-ink-faint">{{ t.versions.compare_hint }}</span>
          </div>
          <div class="flex items-center gap-2">
            <select
              v-model="compareLeft"
              class="rounded-control border border-line bg-white px-2 py-1.5 text-[12px] text-ink outline-none focus:border-primary"
            >
              <option v-for="v in items" :key="v.version" :value="v.version">
                {{ t.versions.version_prefix }}{{ v.version }}
              </option>
            </select>
            <span class="text-[12px] text-ink-faint">⇄</span>
            <select
              v-model="compareRight"
              class="rounded-control border border-line bg-white px-2 py-1.5 text-[12px] text-ink outline-none focus:border-primary"
            >
              <option v-for="v in items" :key="v.version" :value="v.version">
                {{ t.versions.version_prefix }}{{ v.version }}
              </option>
            </select>
          </div>
          <div v-if="compareIdentical" class="mt-2 text-[12px] text-ink-faint">{{ t.versions.compare_same }}</div>
          <div v-else class="mt-2 flex flex-col gap-1.5">
            <div
              v-for="row in compareRows.filter((r) => r.changed)"
              :key="row.key"
              class="rounded-control border border-[#fde68a] bg-[#fffbeb] px-2 py-1.5"
            >
              <div class="text-[11px] font-medium text-ink-secondary">{{ row.label }}</div>
              <div class="mt-0.5 grid grid-cols-2 gap-2">
                <pre class="whitespace-pre-wrap break-all font-mono text-[11px] text-ink-faint">{{ row.left || t.versions.value_empty }}</pre>
                <pre class="whitespace-pre-wrap break-all font-mono text-[11px] text-ink">{{ row.right || t.versions.value_empty }}</pre>
              </div>
            </div>
          </div>
        </div>

        <!-- 版本列表 -->
        <div
          v-for="v in items"
          :key="v.version"
          class="mb-2 rounded-card border border-line bg-white p-3"
        >
          <div class="flex items-center gap-2">
            <span class="rounded-full bg-primary-light px-2 py-0.5 text-[11px] font-medium text-primary">
              {{ t.versions.version_prefix }}{{ v.version }}
            </span>
            <span class="flex-1 truncate text-[13px] text-ink-secondary">
              {{ v.change_note ?? t.versions.change_note_empty }}
            </span>
            <span class="text-[12px] text-ink-faint">{{ v.created_by }}</span>
            <span class="text-[12px] text-ink-faint">{{ fmtDateTime(v.created_at) }}</span>
            <button
              type="button"
              class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary"
              @click="toggleExpand(v.version)"
            >
              {{ expanded[v.version] ? t.versions.collapse_definition : t.versions.expand_definition }}
            </button>
          </div>
          <div v-if="expanded[v.version]" class="mt-2 flex flex-col gap-1.5 border-t border-line pt-2">
            <div v-for="row in definitionRows(v.definition_json)" :key="row.label">
              <div class="text-[11px] font-medium text-ink-faint">{{ row.label }}</div>
              <pre class="mt-0.5 whitespace-pre-wrap break-all rounded-control bg-sidebar px-2 py-1 font-mono text-[11px] text-ink-secondary">{{ row.value || t.versions.value_empty }}</pre>
            </div>
          </div>
        </div>
      </template>
    </div>

    <!-- 底部 -->
    <div class="flex items-center justify-end border-t border-line px-5 py-3">
      <button
        type="button"
        class="rounded-control border border-line bg-white px-4 py-2 text-[13px] text-ink-secondary transition-colors hover:bg-sidebar"
        @click="emit('close')"
      >
        {{ t.versions.btn_close }}
      </button>
    </div>
  </aside>
</template>
