<script setup lang="ts">
/**
 * 智能体整页详情（2026-10-16 能力目录改版，设计稿 §4-2 `/dev/agents/:id`）。
 * 只读口径：改版前智能体的提示词/护栏/能力开关只有进编辑抽屉或版本抽屉才看得到，
 * 本页目标是「不点编辑就能读完一个对象」——「编辑」按钮只负责唤起现有 AgentFormDrawer。
 * 数据源：契约无 GET /agents/{id}，摘要行取 GET /agents 全量列表命中 id，
 * 内容字段（欢迎语/系统提示词/护栏）取 GET /agents/{id}/versions 最新快照（与编辑预填同源，改动最小）。
 */
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ApiError } from '../api/http'
import { exportAgentManifest, getAgentVersions, listAgents, listAppCategories, listApps } from '../api/agent'
import CatalogDetail from '../components/catalog/CatalogDetail.vue'
import type { CatalogTag } from '../components/catalog/CatalogCard.vue'
import { CAT_ICON, CAT_ICON_CLASS } from '../components/catalog/catalogShared'
import { useToast } from '../composables/useToast'
import { fmtDateTime } from '../utils/format'
import texts from '../components/agent/texts.json'
import AgentFormDrawer from '../components/agent/AgentFormDrawer.vue'
import SvgIcon from '../components/common/SvgIcon.vue'
import type { AgentDefinition, AgentItem, AgentVersionItem, AppCategoryOption, AppItem } from '../types'

const route = useRoute()
const router = useRouter()
const toast = useToast()
const t = texts
const d = t.detail

const agent = ref<AgentItem | null>(null)
const versions = ref<AgentVersionItem[]>([])
const apps = ref<AppItem[]>([])
const categories = ref<AppCategoryOption[]>([])
const loading = ref(true)
const errorText = ref('')
const tab = ref('overview')
const formOpen = ref(false)

const ERROR_TEXTS = t.errors as Record<string, string>
function errorTextOf(code: number): string {
  return ERROR_TEXTS[String(code)] ?? t.errors.fallback
}

const tabs = [
  { key: 'overview', label: d.tab_overview },
  { key: 'prompt', label: d.tab_prompt },
  { key: 'skills', label: d.tab_skills },
  { key: 'webapps', label: d.tab_webapps },
  { key: 'runtime', label: d.tab_runtime },
  { key: 'versions', label: d.tab_versions },
]

const definition = computed<AgentDefinition | null>(() => versions.value[0]?.definition_json ?? null)

/** 护栏既可能是 JSON 文本（mock/表单口径）也可能是解析后对象（真实后端口径） */
const guardrails = computed<Record<string, unknown> | null>(() => {
  const def = definition.value
  if (!def) return null
  if (def.guardrails && typeof def.guardrails === 'object') return def.guardrails
  const raw = def.guardrails_json
  if (typeof raw !== 'string' || raw.trim() === '') return null
  try {
    const parsed = JSON.parse(raw) as unknown
    return parsed && typeof parsed === 'object' ? (parsed as Record<string, unknown>) : null
  } catch {
    return null
  }
})

const TOOL_ROWS = computed(() => {
  const a = agent.value
  const record = (a ?? {}) as unknown as Record<string, unknown>
  const on = (v: unknown): boolean => v === true
  return [
    { label: d.tool_report, on: on(record.report_enabled) },
    { label: d.tool_kb_write, on: on(record.kb_write_enabled) },
    { label: d.tool_user_pref, on: on(record.user_pref_enabled) },
    { label: d.tool_memory, on: on(record.memory_enabled) },
    { label: d.tool_skill_write, on: on(record.skill_write_enabled) },
    { label: d.tool_skill_install, on: on(record.skill_install_enabled) },
    { label: d.tool_api_write, on: on(record.api_write_enabled) },
    { label: d.tool_mcp_write, on: on(record.mcp_write_enabled) },
    { label: d.tool_alert_write, on: on(record.alert_write_enabled) },
    { label: d.tool_task_write, on: on(record.task_write_enabled) },
  ]
})
const toolsOn = computed(() => TOOL_ROWS.value.filter((x) => x.on).length)

/** 护栏已知键优先按语义行展示，其余键只列 JSON 原文（不猜语义） */
const guardRows = computed(() => {
  const g = guardrails.value
  if (!g) return []
  const out: { k: string; v: string }[] = []
  if (typeof g.max_steps === 'number') out.push({ k: d.guard_max_steps, v: String(g.max_steps) })
  if (typeof g.timeout_sec === 'number') out.push({ k: d.guard_timeout_sec, v: String(g.timeout_sec) })
  if (typeof g.max_length === 'number') out.push({ k: d.guard_max_length, v: String(g.max_length) })
  if (typeof g.readonly === 'boolean') out.push({ k: d.guard_readonly, v: g.readonly ? d.guard_readonly_on : d.guard_readonly_off })
  return out
})

const guardJson = computed(() => {
  const g = guardrails.value
  return g === null ? '' : JSON.stringify(g)
})

const promptChars = computed(() => (definition.value?.system_prompt ?? '').length)

function categoryName(code: string | null): string {
  if (code === null) return t.page.category_none
  return categories.value.find((x) => x.code === code)?.name ?? code
}

function statusTagOf(a: AgentItem): CatalogTag[] {
  const tone: CatalogTag['tone'] = a.status === 'published' ? 'ok' : a.status === 'offline' ? 'muted' : 'warn'
  const map: Record<string, string> = {
    published: t.page.status_published,
    draft: t.page.status_draft,
    offline: t.page.status_offline,
  }
  const out: CatalogTag[] = [{ text: map[a.status] ?? a.status, tone }]
  out.push({ text: `${t.page.version_prefix}${a.version}`, mono: true })
  return out
}

const emojiIcon = computed(() => {
  for (const app of apps.value) {
    const raw = app.icon_svg
    if (raw !== null && raw !== '' && !raw.startsWith('<')) return raw
  }
  return null
})
const svgIcon = computed(() => {
  for (const app of apps.value) {
    const raw = app.icon_svg
    if (raw !== null && raw !== '' && raw.startsWith('<')) return raw
  }
  return null
})

const heroSub = computed(() => {
  const a = agent.value
  if (!a) return ''
  return d.hero_sub
    .replace('{code}', a.code)
    .replace('{category}', categoryName(a.category_code))
    .replace('{apps}', String(a.entry_count))
    .replace('{updated}', fmtDateTime(a.updated_at))
    .replace('{model}', a.model ?? d.model_default)
})

async function fetchAll(): Promise<void> {
  loading.value = true
  errorText.value = ''
  const id = Number(route.params.id)
  try {
    const [rows, snap] = await Promise.all([
      listAgents({ page: 1, size: 100 }),
      getAgentVersions(id),
    ])
    const hit = rows.items.find((r) => r.id === id) ?? null
    if (!hit) {
      errorText.value = d.not_found
      return
    }
    agent.value = hit
    versions.value = snap.items
  } catch (e) {
    errorText.value = e instanceof ApiError ? errorTextOf(e.code) : d.not_found
    return
  } finally {
    loading.value = false
  }
  // 附加信息（图标/应用条目/分类名）失败不阻塞详情主体
  try {
    apps.value = (await listApps({ agent_code: agent.value?.code, size: 50 })).items
  } catch {
    apps.value = []
  }
  try {
    categories.value = (await listAppCategories()).items
  } catch {
    categories.value = []
  }
}

function back(): void {
  void router.push('/dev/agents')
}

function appStatusText(status: string): string {
  const map: Record<string, string> = {
    draft: t.publish.entry_status_draft,
    published: t.publish.entry_status_published,
    offline: t.publish.entry_status_offline,
  }
  return map[status] ?? status
}

async function onExport(): Promise<void> {
  const a = agent.value
  if (!a) return
  try {
    await exportAgentManifest(a.id)
    toast.show(t.page.export_success, 'success')
  } catch (e) {
    toast.show(e instanceof ApiError ? errorTextOf(e.code) : t.errors.fallback, 'error')
  }
}

onMounted(fetchAll)
</script>

<template>
  <CatalogDetail
    :title="agent?.name ?? '—'"
    :subtitle="heroSub"
    :status-tags="agent ? statusTagOf(agent) : []"
    :icon-class="emojiIcon || svgIcon ? undefined : CAT_ICON_CLASS.agent"
    :tabs="tabs"
    :back-label="d.back"
    :loading="loading"
    :loading-text="t.page.loading"
    :error-text="errorText"
    v-model:tab="tab"
    @back="back"
    @retry="fetchAll"
  >
    <template #icon>
      <!-- 图标三态与列表页一致；#icon 一旦提供就顶掉组件内兜底，兜底也得写进插槽 -->
      <span v-if="emojiIcon" class="text-[22px] leading-none">{{ emojiIcon }}</span>
      <SvgIcon v-else-if="svgIcon" :svg="svgIcon" :size="22" />
      <svg v-else viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path :d="CAT_ICON.agent" /></svg>
    </template>

    <template #actions>
      <button
        v-if="agent"
        type="button"
        class="cat-btn cat-btn--dark"
        @click="formOpen = true"
      >
        {{ d.op_edit }}
      </button>
      <button v-if="agent" type="button" class="cat-btn" @click="onExport">{{ d.op_export }}</button>
    </template>

    <template #content>
      <template v-if="agent">
        <div v-if="tab === 'overview'" class="flex flex-col gap-3">
          <div class="cat-sec">
            <div class="cat-sec__h">{{ d.sec_welcome }}</div>
            <div class="cat-sec__b" :class="{ 'text-ink-faint': !definition?.welcome_prompt }">
              {{ definition?.welcome_prompt || d.sec_welcome_empty }}
            </div>
          </div>
          <div class="cat-sec">
            <div class="cat-sec__h">
              {{ d.sec_tools }}<span>{{ d.sec_tools_hint.replace('{on}', String(toolsOn)).replace('{total}', String(TOOL_ROWS.length)) }}</span>
            </div>
            <div class="cat-sec__b">
              <div class="grid grid-cols-2 gap-1.5 text-[12.5px]">
                <div v-for="row in TOOL_ROWS" :key="row.label" class="flex items-center gap-2">
                  <span>{{ row.label }}</span>
                  <span class="cat-tag" :class="row.on ? 'bg-[#ecfdf3] text-[#12805c]' : 'bg-sidebar text-ink-faint'">
                    {{ row.on ? d.tool_on : d.tool_off }}
                  </span>
                </div>
              </div>
            </div>
          </div>
          <div class="cat-sec">
            <div class="cat-sec__h">
              {{ d.sec_guard }}<span>{{ guardRows.length }}</span>
            </div>
            <div class="cat-sec__b" :class="{ 'text-ink-faint': !guardRows.length }">
              <template v-if="guardRows.length">
                <div class="flex flex-wrap gap-x-4 gap-y-1 text-[12.5px]">
                  <span v-for="row in guardRows" :key="row.k">{{ row.k }}：{{ row.v }}</span>
                </div>
              </template>
              <span v-else>{{ d.sec_guard_empty }}</span>
            </div>
          </div>
        </div>

        <div v-if="tab === 'prompt'" class="flex flex-col gap-3">
          <div class="cat-sec">
            <div class="cat-sec__h">
              {{ d.sec_prompt }}<span>{{ d.sec_prompt_chars.replace('{n}', String(promptChars)) }}</span>
            </div>
            <div class="cat-sec__b whitespace-pre-wrap font-mono text-[12px] leading-relaxed" :class="{ 'text-ink-faint': promptChars === 0 }">
              {{ definition?.system_prompt || d.sec_prompt_empty }}
            </div>
          </div>
          <div class="cat-sec">
            <div class="cat-sec__h">{{ d.sec_guard }}<span>JSON</span></div>
            <div class="cat-sec__b">
              <p class="text-[11.5px] text-ink-faint">{{ d.sec_guard_note }}</p>
              <div v-if="guardJson" class="mt-2 whitespace-pre-wrap break-all font-mono text-[12px]">{{ guardJson }}</div>
              <div v-else class="mt-2 text-[12px] text-ink-faint">{{ d.sec_guard_empty }}</div>
            </div>
          </div>
        </div>

        <div v-if="tab === 'skills'" class="cat-sec">
          <div class="cat-sec__h">
            {{ d.sec_skills }}<span>{{ agent.skills?.length ?? 0 }}</span>
          </div>
          <div class="cat-sec__b">
            <p class="text-[11.5px] text-ink-faint">{{ d.sec_skills_hint }}</p>
            <div v-if="(agent.skills?.length ?? 0) === 0" class="mt-2 text-[12px] text-ink-faint">{{ d.sec_skills_empty }}</div>
            <ul v-else class="mt-2 flex flex-col gap-1.5">
              <li v-for="s in agent.skills" :key="s.id" class="flex items-center gap-2">
                <span class="cat-tag bg-[#f7f0fd] text-[#6b3fd4] font-mono">@{{ s.code }}</span>
                <span class="flex-1 truncate text-[12.5px]">{{ s.name }}</span>
                <button type="button" class="cat-btn" @click="router.push(`/dev/skills/${s.code}`)">{{ d.skill_view }}</button>
              </li>
            </ul>
          </div>
        </div>

        <div v-if="tab === 'webapps'" class="cat-sec">
          <div class="cat-sec__h">
            {{ d.sec_webapps }}<span>{{ agent.webapps?.length ?? 0 }}</span>
          </div>
          <div class="cat-sec__b">
            <div v-if="(agent.webapps?.length ?? 0) === 0" class="text-[12px] text-ink-faint">{{ d.sec_webapps_empty }}</div>
            <ul v-else class="flex flex-col gap-1.5">
              <li v-for="w in agent.webapps" :key="w.id" class="flex items-center gap-2">
                <span class="cat-tag">WEB</span>
                <span class="flex-1 truncate text-[12.5px]">{{ w.title }}</span>
              </li>
            </ul>
          </div>
        </div>

        <div v-if="tab === 'runtime'" class="flex flex-col gap-3">
          <div class="cat-sec">
            <div class="cat-sec__h">
              {{ d.sec_tools }}<span>{{ d.sec_tools_hint.replace('{on}', String(toolsOn)).replace('{total}', String(TOOL_ROWS.length)) }}</span>
            </div>
            <div class="cat-sec__b">
              <div class="grid grid-cols-2 gap-1.5 text-[12.5px]">
                <div v-for="row in TOOL_ROWS" :key="row.label" class="flex items-center gap-2">
                  <span>{{ row.label }}</span>
                  <span class="cat-tag" :class="row.on ? 'bg-[#ecfdf3] text-[#12805c]' : 'bg-sidebar text-ink-faint'">
                    {{ row.on ? d.tool_on : d.tool_off }}
                  </span>
                </div>
              </div>
            </div>
          </div>
          <div class="cat-sec">
            <div class="cat-sec__h">{{ d.kv_channel }}</div>
            <div class="cat-sec__b text-[12.5px]">
              {{ agent.channel_code ?? d.channel_default }}
              <span class="text-ink-faint">· {{ agent.model ?? d.model_default }}</span>
            </div>
          </div>
          <div class="cat-sec">
            <div class="cat-sec__h">
              {{ d.sec_apps }}<span>{{ apps.length }}</span>
            </div>
            <div class="cat-sec__b">
              <div v-if="apps.length === 0" class="text-[12px] text-ink-faint">{{ d.sec_apps_empty }}</div>
              <ul v-else class="flex flex-col gap-1.5">
                <li v-for="app in apps" :key="app.id" class="flex items-center gap-2 text-[12.5px]">
                  <span class="flex-1 truncate">{{ app.display_name ?? agent.name }}</span>
                  <span class="cat-tag">{{ app.category_name }}</span>
                  <span class="cat-tag" :class="app.publish_status === 'published' ? 'bg-[#ecfdf3] text-[#12805c]' : 'bg-sidebar text-ink-faint'">
                    {{ appStatusText(app.publish_status) }}
                  </span>
                </li>
              </ul>
            </div>
          </div>
        </div>

        <div v-if="tab === 'versions'" class="cat-sec">
          <div class="cat-sec__h">{{ d.tab_versions }}<span>{{ versions.length }}</span></div>
          <div class="cat-sec__b">
            <table class="tbl w-full border-collapse text-[12.5px]">
              <thead>
                <tr class="bg-sidebar text-left text-[11.5px] text-ink-secondary">
                  <th class="px-3 py-2 font-medium">{{ d.version_col_version }}</th>
                  <th class="px-3 py-2 font-medium">{{ d.version_col_note }}</th>
                  <th class="px-3 py-2 font-medium">{{ d.kv_created_by }}</th>
                  <th class="px-3 py-2 font-medium">{{ d.version_col_time }}</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="v in versions" :key="v.version" class="border-t border-line">
                  <td class="px-3 py-2 font-mono">{{ t.versions.version_prefix }}{{ v.version }}</td>
                  <td class="px-3 py-2 text-ink-secondary">{{ v.change_note ?? t.versions.change_note_empty }}</td>
                  <td class="px-3 py-2 text-ink-secondary">{{ v.created_by ?? d.value_empty }}</td>
                  <td class="px-3 py-2 text-[12px] text-ink-faint">{{ fmtDateTime(v.created_at) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </template>
    </template>

    <template #aside>
      <div v-if="agent" class="cat-kv">
        <div>
          <div class="cat-kv__k">{{ d.kv_code }}</div>
          <div class="cat-kv__v font-mono text-[12px]">{{ agent.code }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_category }}</div>
          <div class="cat-kv__v">{{ categoryName(agent.category_code) }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_channel }}</div>
          <div class="cat-kv__v">{{ agent.channel_code ?? d.channel_default }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_model }}</div>
          <div class="cat-kv__v">{{ agent.model ?? d.model_default }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_version }}</div>
          <div class="cat-kv__v">{{ t.page.version_prefix }}{{ agent.version }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_updated }}</div>
          <div class="cat-kv__v">{{ fmtDateTime(agent.updated_at) }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_created_by }}</div>
          <div class="cat-kv__v">{{ versions[0]?.created_by ?? d.value_empty }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_change_note }}</div>
          <div class="cat-kv__v">{{ versions[0]?.change_note ?? t.versions.change_note_empty }}</div>
        </div>
      </div>
    </template>
  </CatalogDetail>

  <!-- 编辑仍走现有抽屉：definition 用本页已拉到的最新快照预填，与列表页 openEdit 同一份数据口径 -->
  <AgentFormDrawer
    v-if="formOpen && agent"
    :mode="'edit'"
    :agent="agent"
    :definition="definition"
    :categories="categories"
    @close="formOpen = false"
    @saved="fetchAll"
  />
</template>
