<script setup lang="ts">
/**
 * MCP 服务器整页详情（2026-10-16 能力目录改版，设计稿 §12-2 /dev/mcp/:id）。
 * 现网该页只有列表、无任何只读详情——本视图补齐「不点编辑就能读完一个对象」。
 *
 * 数据源：GET /mcp-servers 摘要行按 id 命中（服务端无单条端点，列表即全量）；
 * 工具清单接 GET /mcp-servers/{id}/tools（listMcpTools 前端此前全站零调用，本页首次接入），进「工具清单」页签懒加载。
 *
 * 只读：不提供启停/删除等写操作；#actions 仅「编辑」（唤起现有抽屉）+「测试连通」。
 * 零回显：绝不显示 token/密钥/凭证明文——凭据分节只按 has_auth 显示「已配置（密文不回显）/未配置」；
 * 接入地址（endpoint）非凭证、与列表页同源可见，故照常呈现。
 */
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { listMcpServers, listMcpTools, testMcpServer } from '../api/mcp'
import CatalogDetail from '../components/catalog/CatalogDetail.vue'
import type { CatalogTag } from '../components/catalog/CatalogCard.vue'
import { CAT_ICON, CAT_ICON_CLASS } from '../components/catalog/catalogShared'
import McpFormDrawer from '../components/mcp/McpFormDrawer.vue'
import { mcpTexts, mcpToastText } from '../components/mcp/mcpShared'
import { useToast } from '../composables/useToast'
import { fmtDateTime } from '../utils/format'
import type { McpServerItem, McpServerStatus, McpToolItem } from '../types'

const route = useRoute()
const router = useRouter()
const toast = useToast()
const t = mcpTexts
const d = t.detail

const item = ref<McpServerItem | null>(null)
const loading = ref(true)
const errorText = ref('')
const tab = ref('overview')

const tabs = [
  { key: 'overview', label: d.tab_overview },
  { key: 'tools', label: d.tab_tools },
  { key: 'trace', label: d.tab_trace },
]

/** 工具清单：进页签懒加载，连通/编辑后重置以便重新拉取 */
const tools = ref<McpToolItem[]>([])
const toolsLoading = ref(false)
const toolsError = ref('')
const toolsLoaded = ref(false)

async function fetchOne(): Promise<void> {
  loading.value = true
  errorText.value = ''
  try {
    const id = Number(route.params.id)
    const rows = await listMcpServers()
    item.value = rows.find((r) => r.id === id) ?? null
    if (!item.value) errorText.value = d.not_found
  } catch (e) {
    errorText.value = e instanceof Error ? e.message : d.not_found
  } finally {
    loading.value = false
  }
}

async function loadTools(): Promise<void> {
  if (!item.value || toolsLoading.value) return
  toolsLoading.value = true
  toolsError.value = ''
  try {
    const out = await listMcpTools(item.value.id)
    tools.value = out.tools ?? []
    toolsLoaded.value = true
  } catch (e) {
    toolsError.value = `${d.tools_fail_prefix}${mcpToastText(e)}`
  } finally {
    toolsLoading.value = false
  }
}

watch(tab, (v) => {
  if (v === 'tools' && !toolsLoaded.value) void loadTools()
})

const testing = ref(false)
async function onTest(): Promise<void> {
  if (!item.value || testing.value) return
  testing.value = true
  try {
    const res = await testMcpServer(item.value.id)
    if (res.ok) toast.show(t.list.test_success, 'success')
    else toast.show(`${t.list.test_fail_prefix}${res.reason ?? ''}`, 'error')
    toolsLoaded.value = false // 连通态变化，工具清单需重取
    if (tab.value === 'tools') void loadTools()
    await fetchOne()
  } catch (e) {
    toast.show(mcpToastText(e), 'error')
  } finally {
    testing.value = false
  }
}

const drawerOpen = ref(false)
function openEdit(): void {
  if (item.value) drawerOpen.value = true
}
function onSaved(): void {
  toolsLoaded.value = false
  void fetchOne()
}

function statusText(status: McpServerStatus): string {
  if (status === 'connected') return t.list.status_connected
  if (status === 'error') return t.list.status_error
  return t.list.status_unconfigured
}
function statusTone(status: McpServerStatus): CatalogTag['tone'] {
  if (status === 'connected') return 'ok'
  if (status === 'error') return 'err'
  return 'muted'
}
function protocolOf(endpoint: string): string {
  return /^https?:\/\//i.test(endpoint) ? t.catalog.tag_http : '—'
}
function visText(s: McpServerItem): string {
  const ids = s.visibility?.user_ids
  return ids && ids.length ? d.vis_n.replace('{n}', String(ids.length)) : d.vis_all
}

const statusTags = computed<CatalogTag[]>(() => {
  const s = item.value
  if (!s) return []
  return [{ text: statusText(s.status), tone: statusTone(s.status) }]
})
const isConnector = computed(() => item.value?.code === 'tencent-docs')
const subtitle = computed(() => {
  const s = item.value
  if (!s) return ''
  return d.hero_sub.replace('{code}', s.code).replace('{time}', s.last_test_at ? fmtDateTime(s.last_test_at) : t.common.never)
})

function back(): void {
  void router.push('/dev/mcp')
}

onMounted(fetchOne)
</script>

<template>
  <CatalogDetail
    :title="item?.name ?? '—'"
    :subtitle="subtitle"
    :status-tags="statusTags"
    :icon-path="CAT_ICON.mcp"
    :icon-class="CAT_ICON_CLASS.mcp"
    :tabs="tabs"
    :back-label="d.back"
    :loading="loading"
    :loading-text="t.common.loading"
    :error-text="errorText"
    v-model:tab="tab"
    @back="back"
  >
    <template #actions>
      <button
        v-if="item"
        type="button"
        class="cat-btn cat-btn--dark"
        @click="openEdit"
      >
        {{ d.op_edit }}
      </button>
      <button
        v-if="item"
        type="button"
        class="cat-btn"
        :disabled="testing"
        @click="onTest"
      >
        {{ testing ? d.op_testing : d.op_test }}
      </button>
    </template>

    <template #content>
      <template v-if="item">
        <!-- 概览：连通状态 + 凭据（零回显）+ 定向下发 -->
        <div v-if="tab === 'overview'" class="cat-sec">
          <div class="cat-sec__h">
            {{ d.sec_conn }}
            <span v-if="item.status === 'error' && item.last_error">{{ item.last_error }}</span>
          </div>
          <div class="cat-sec__b">
            <div class="flex flex-wrap gap-x-6 gap-y-1.5">
              <span>{{ d.sec_endpoint }} <span class="font-mono text-[12px]">{{ item.endpoint }}</span></span>
              <span>{{ d.sec_protocol }} {{ protocolOf(item.endpoint) }}</span>
            </div>
          </div>
        </div>

        <div v-if="tab === 'overview'" class="cat-sec">
          <div class="cat-sec__h">{{ d.sec_credential }}</div>
          <div class="cat-sec__b">
            <span class="cat-tag" :class="item.has_auth ? 'bg-[#ecfdf3] text-[#12805c]' : 'bg-sidebar text-ink-secondary'">
              {{ item.has_auth ? d.credential_configured : d.credential_none }}
            </span>
            <p class="mt-2 text-[12px] text-ink-faint">{{ d.credential_note }}</p>
          </div>
        </div>

        <div v-if="tab === 'overview'" class="cat-sec">
          <div class="cat-sec__h">{{ d.sec_visibility }}</div>
          <div class="cat-sec__b">{{ visText(item) }}</div>
        </div>

        <!-- 工具清单：listMcpTools 前端首次接入 -->
        <div v-if="tab === 'tools'" class="cat-sec">
          <div class="cat-sec__h">
            {{ d.tab_tools }}
            <span v-if="toolsLoaded && !toolsError">{{ tools.length }}</span>
          </div>
          <div class="cat-sec__b">
            <div v-if="toolsLoading" class="text-ink-faint">{{ d.tools_loading }}</div>
            <div v-else-if="toolsError" class="text-[#c0342b]">{{ toolsError }}</div>
            <div v-else-if="tools.length === 0" class="text-ink-faint">{{ d.tools_empty }}</div>
            <ul v-else class="flex flex-col gap-2">
              <li v-for="tool in tools" :key="tool.name" class="flex items-start gap-2">
                <span class="cat-tag font-mono">{{ tool.name }}</span>
                <span class="min-w-0 flex-1 text-[12.5px] text-ink-secondary">
                  {{ tool.description || '—' }}
                </span>
                <span class="cat-tag shrink-0" :class="tool.readonly ? 'bg-[#ecfdf3] text-[#12805c]' : 'bg-[#fffaeb] text-[#b25e09]'">
                  {{ tool.readonly ? d.tool_readonly : d.tool_write }}
                </span>
              </li>
            </ul>
          </div>
        </div>

        <!-- 连通与留痕 -->
        <div v-if="tab === 'trace'" class="cat-sec">
          <div class="cat-sec__h">{{ d.sec_trace }}</div>
          <div class="cat-sec__b">
            <div class="grid grid-cols-2 gap-3">
              <div>
                <div class="cat-kv__k">{{ d.trace_last_test }}</div>
                <div class="cat-kv__v">{{ item.last_test_at ? fmtDateTime(item.last_test_at) : t.common.never }}</div>
              </div>
              <div>
                <div class="cat-kv__k">{{ d.kv_status }}</div>
                <div class="cat-kv__v">{{ statusText(item.status) }}</div>
              </div>
            </div>
            <div class="mt-3">
              <div class="cat-kv__k">{{ d.trace_last_error }}</div>
              <div class="cat-kv__v" :class="{ 'text-ink-faint': !item.last_error }">
                {{ item.last_error || d.trace_none }}
              </div>
            </div>
          </div>
        </div>
      </template>
    </template>

    <template #aside>
      <div v-if="item" class="cat-kv">
        <div>
          <div class="cat-kv__k">{{ d.kv_code }}</div>
          <div class="cat-kv__v font-mono text-[12px]">{{ item.code }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_type }}</div>
          <div class="cat-kv__v">{{ isConnector ? d.kv_type_connector : d.kv_type_self }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_status }}</div>
          <div class="cat-kv__v">{{ statusText(item.status) }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_credential }}</div>
          <div class="cat-kv__v">{{ item.has_auth ? d.credential_configured : d.credential_none }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_visibility }}</div>
          <div class="cat-kv__v">{{ visText(item) }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_last_test }}</div>
          <div class="cat-kv__v">{{ item.last_test_at ? fmtDateTime(item.last_test_at) : t.common.never }}</div>
        </div>
      </div>
    </template>
  </CatalogDetail>

  <!-- 编辑仍走现有抽屉（详情只读） -->
  <McpFormDrawer v-if="drawerOpen && item" :server="item" @close="drawerOpen = false" @saved="onSaved" />
</template>
