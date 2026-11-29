<script setup lang="ts">
/**
 * MCP 服务管理页（迭代 10，R10-10；PRD §7.5，契约 §7.7，挂 mcp:manage）。
 * 2026-10-16 能力目录改版（设计稿 §12-1）：升级为目录外壳标准页——卡片墙（默认）+ 表格（可切）
 * + 搜索/状态页签/协议筛选/排序/分页，整页详情见 McpDetailView（/dev/mcp/:id）。
 *
 * 内置连接器独立卡位：腾讯文档官方连接器不再与自建服务混排同表首行硬编码，
 * 卡片视图里作为固定首张卡（徽「官方连接器」+ 不同操作集：扫码连接/连接设置），自建服务随后。
 *
 * 现网能力一项不减：新建/编辑抽屉、测试连通、扫码连接轮询、连接器定点设置、删除、40301 错误面板。
 * 操作分层：卡上只留「测试连通」+ ···（编辑/删除），删除走内联确认条（.cat-confirm，文案语义不变）。
 *
 * tool_count 为后端在补的可选字段：前端按 tool_count?: number | null 消费，null 时该槽留空，
 * 不显示「0」误导成「没有工具」。协议标签由 endpoint 方案推导（stdio/sse 需后端补 transport 字段）。
 * 页面文案全部来自 components/mcp/texts.json（JSON 豁免硬编码扫描，同 kb 口径）。
 */
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ApiError } from '../api/http'
import { deleteMcpServer, listMcpServers, startTencentDocsConnect, testMcpServer } from '../api/mcp'
import CatalogCard, { type CatalogAction, type CatalogTag } from '../components/catalog/CatalogCard.vue'
import CatalogShell from '../components/catalog/CatalogShell.vue'
import { CAT_ICON, CAT_ICON_CLASS, catalogTexts } from '../components/catalog/catalogShared'
import { useCatalog, byDateDesc, byNameAsc } from '../composables/useCatalog'
import McpConnectorSettingsDrawer from '../components/mcp/McpConnectorSettingsDrawer.vue'
import McpFormDrawer from '../components/mcp/McpFormDrawer.vue'
import McpStatusBadge from '../components/mcp/McpStatusBadge.vue'
import { mcpErrorText, mcpTexts, mcpToastText } from '../components/mcp/mcpShared'
import { useToast } from '../composables/useToast'
import { fmtDateTime } from '../utils/format'
import type { McpServerItem, McpServerStatus } from '../types'

const toast = useToast()
const router = useRouter()
const t = mcpTexts
const c = t.catalog

const items = ref<McpServerItem[]>([])
const loaded = ref(false)
const loading = ref(false)
const loadErrorCode = ref<number | null>(null)

/** 测试连通进行中的服务 id */
const testingId = ref<number | null>(null)

/** 删除二次确认进行中的服务 id（卡片/表格共用一条内联确认态） */
const confirmingId = ref<number | null>(null)
const deleting = ref(false)

/** 抽屉态（null + open=新建；server + open=编辑） */
const drawerServer = ref<McpServerItem | null>(null)
const drawerOpen = ref(false)

async function fetchList(): Promise<void> {
  loading.value = true
  try {
    items.value = await listMcpServers()
    loaded.value = true
    loadErrorCode.value = null
  } catch (e) {
    loadErrorCode.value = e instanceof ApiError ? e.code : -1
  } finally {
    loading.value = false
  }
}

function openCreate(): void {
  drawerServer.value = null
  drawerOpen.value = true
}

function openEdit(server: McpServerItem): void {
  drawerServer.value = server
  drawerOpen.value = true
}

function onSaved(): void {
  void fetchList()
}

/** 测试连通：成功绿 toast / 失败红 toast + 服务端 reason（四分类脱敏文案）；结束后整表再拉取 */
async function onTest(server: McpServerItem): Promise<void> {
  if (testingId.value !== null) return
  testingId.value = server.id
  try {
    const res = await testMcpServer(server.id)
    if (res.ok) {
      toast.show(t.list.test_success, 'success')
    } else {
      toast.show(`${t.list.test_fail_prefix}${res.reason ?? ''}`, 'error')
    }
    void fetchList()
  } catch (e) {
    toast.show(mcpToastText(e), 'error')
  } finally {
    testingId.value = null
  }
}

function askDelete(server: McpServerItem): void {
  confirmingId.value = server.id
}

/** 腾讯文档连接器真实服务器行（已扫码落库后存在）——驱动连接器卡/行的状态徽 */
const tencentRow = computed<McpServerItem | null>(
  () => items.value.find((s) => s.code === 'tencent-docs') ?? null,
)

/** 连接器定点设置抽屉（client_id/secret/redirect_uri，挂 config:manage） */
const connectorSettingsOpen = ref(false)

/** 扫码连接进行中（UI 态）与轮询句柄（连接完成/超时/离页即停） */
const connecting = ref(false)
let connectTimer: ReturnType<typeof setInterval> | null = null

function stopConnectPolling(): void {
  if (connectTimer !== null) {
    clearInterval(connectTimer)
    connectTimer = null
  }
  connecting.value = false
}

/**
 * 微信扫码连接腾讯文档：后端生成授权页 URL（OAuth2.0，授权页自带微信扫码登录），
 * 新开页扫码；期间每 4s 轮询列表，检测到 tencent-docs 已连通即提示并停止。
 */
async function onTencentDocsConnect(): Promise<void> {
  if (connectTimer !== null) return
  try {
    const { authorize_url } = await startTencentDocsConnect()
    window.open(authorize_url, '_blank', 'noopener')
    toast.show(t.list.connect_opened, 'success')
  } catch (e) {
    toast.show(
      e instanceof ApiError
        ? `${t.list.connect_fail_prefix}${e.message || mcpToastText(e)}`
        : mcpToastText(e),
      'error',
    )
    return
  }
  connecting.value = true
  toast.show(t.list.connect_waiting, 'info')
  let waitedMs = 0
  connectTimer = setInterval(() => {
    waitedMs += 4000
    const srv = items.value.find((s) => s.code === 'tencent-docs')
    if (srv && srv.status === 'connected') {
      stopConnectPolling()
      toast.show(`${t.list.title}：${srv.name} ${t.list.status_connected}`, 'success')
      return
    }
    void fetchList()
    if (waitedMs >= 180000) {
      stopConnectPolling()
      toast.show(t.list.connect_timeout, 'info')
    }
  }, 4000)
}

onUnmounted(() => {
  stopConnectPolling()
})

async function confirmDelete(server: McpServerItem): Promise<void> {
  if (deleting.value) return
  deleting.value = true
  try {
    await deleteMcpServer(server.id)
    confirmingId.value = null
    toast.show(t.list.delete_success, 'success')
    void fetchList()
  } catch (e) {
    toast.show(mcpToastText(e), 'error')
  } finally {
    deleting.value = false
  }
}

onMounted(() => {
  // 加载失败由 loadErrorCode 驱动错误面板（含 40301 越权直达），无需 toast
  void fetchList()
})

// ---------- 目录外壳状态（设计稿 §12-1） ----------

/** 协议由 endpoint 方案推导；stdio/sse 无字段可判（需后端补 transport），暂只识别 HTTP */
function protocolOf(endpoint: string): 'http' | null {
  return /^https?:\/\//i.test(endpoint) ? 'http' : null
}

const filterOptions = [
  { value: '', label: c.filter_protocol_all },
  { value: 'http', label: c.filter_protocol_http },
]

const { keyword, tab, filter, sort, view, page, size, paged, total, tabCounts, sortDefs, tabs } =
  useCatalog<McpServerItem>(items, {
    text: (s) => `${s.name} ${s.code} ${s.endpoint}`,
    tabs: [
      { key: '', label: c.tab_all },
      { key: 'connected', label: c.tab_connected },
      { key: 'error', label: c.tab_error },
      { key: 'unconfigured', label: c.tab_unconfigured },
    ],
    tabOf: (s) => s.status,
    filterOf: (s) => protocolOf(s.endpoint) ?? '',
    sorts: [
      { key: 'last_test', label: c.sort_last_test, cmp: byDateDesc((s) => s.last_test_at) },
      { key: 'name', label: c.sort_name, cmp: byNameAsc((s) => s.name) },
    ],
    defaultSort: 'last_test',
    storageKey: 'mcp',
  })

/** 卡片视图自建服务：连接器已作为固定首张卡呈现，此处剔除其库内行避免重复卡位 */
const cardRows = computed<McpServerItem[]>(() => paged.value.filter((s) => s.code !== 'tencent-docs'))

const meta = computed(() => {
  const connected = items.value.filter((s) => s.status === 'connected').length
  const error = items.value.filter((s) => s.status === 'error').length
  return c.meta_count
    .replace('{connected}', String(connected))
    .replace('{error}', String(error))
    .replace('{total}', String(items.value.length))
})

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

function visTag(s: McpServerItem): CatalogTag {
  const ids = s.visibility?.user_ids
  return ids && ids.length
    ? { text: c.tag_vis_n.replace('{n}', String(ids.length)), tone: 'info' }
    : { text: c.tag_vis_all, tone: 'info' }
}

function cardTags(s: McpServerItem): CatalogTag[] {
  const out: CatalogTag[] = []
  if (protocolOf(s.endpoint)) out.push({ text: c.tag_http, mono: true })
  out.push(visTag(s))
  // tool_count 未就绪（null/undefined）时该标签留空，不显示「工具 0」
  if (s.tool_count != null) out.push({ text: c.tag_tool.replace('{n}', String(s.tool_count)), mono: true })
  return out
}

function cardMeta(s: McpServerItem): string[] {
  const out: string[] = []
  if (s.tool_count != null) out.push(c.meta_tool.replace('{n}', String(s.tool_count)))
  out.push(c.meta_last_test.replace('{time}', s.last_test_at ? fmtDateTime(s.last_test_at) : t.common.never))
  return out
}

function cardDesc(s: McpServerItem): string {
  // 无独立「用途说明」字段：异常态回落 last_error（对齐 §12-1 ERP 卡文案），否则兜底占位
  if (s.status === 'error' && s.last_error) return s.last_error
  return c.desc_fallback
}

function cardActions(s: McpServerItem): CatalogAction[] {
  return [
    {
      key: 'test',
      label: testingId.value === s.id ? t.list.op_testing : t.list.op_test,
      disabled: testingId.value !== null,
    },
  ]
}

const cardMenu = [
  { key: 'edit', label: t.list.op_edit },
  { key: 'delete', label: t.list.op_delete, danger: true },
]

function onCardAction(key: string, s: McpServerItem): void {
  if (key === 'test') void onTest(s)
}
function onCardMenu(key: string, s: McpServerItem): void {
  if (key === 'edit') openEdit(s)
  else if (key === 'delete') askDelete(s)
}
function openDetail(s: McpServerItem): void {
  void router.push(`/dev/mcp/${s.id}`)
}

// ---------- 连接器卡（内置独立卡位）派生态 ----------
const connectorTags = computed<CatalogTag[]>(() => {
  const row = tencentRow.value
  const out: CatalogTag[] = []
  out.push(
    row
      ? { text: statusText(row.status), tone: statusTone(row.status) }
      : { text: t.list.connector_not_connected, tone: 'warn' },
  )
  if (row?.tool_count != null) out.push({ text: c.tag_tool.replace('{n}', String(row.tool_count)), mono: true })
  if (row) out.push(visTag(row))
  return out
})
const connectorMeta = computed<string[]>(() => (tencentRow.value ? cardMeta(tencentRow.value) : []))
const connectorActions = computed<CatalogAction[]>(() => [
  {
    key: 'connect',
    label: connecting.value
      ? t.list.connect_waiting
      : tencentRow.value
        ? t.list.connector_reconnect
        : t.list.connector_connect,
    disabled: connecting.value,
  },
])
const connectorMenu = [{ key: 'settings', label: t.list.connector_settings }]

function onConnectorAction(key: string): void {
  if (key === 'connect') void onTencentDocsConnect()
}
function onConnectorMenu(key: string): void {
  if (key === 'settings') connectorSettingsOpen.value = true
}
</script>

<template>
  <CatalogShell
    :title="t.list.title"
    :desc="t.list.subtitle"
    :meta="meta"
    :search-placeholder="c.search_placeholder"
    :tabs="tabs"
    :tab-counts="tabCounts"
    :filter-options="filterOptions"
    :filter-label="c.filter_protocol_all"
    :sort-options="sortDefs.map((s) => ({ value: s.key, label: s.label }))"
    :loading="loading"
    :loading-text="t.common.loading"
    :error-text="loadErrorCode !== null ? mcpErrorText(loadErrorCode) : ''"
    :retry-text="t.common.retry"
    :empty="false"
    :total="total"
    v-model:keyword="keyword"
    v-model:tab="tab"
    v-model:filter="filter"
    v-model:sort="sort"
    v-model:view="view"
    v-model:page="page"
    v-model:size="size"
    @retry="fetchList"
  >
    <template #actions>
      <button
        v-if="loadErrorCode === null"
        type="button"
        class="rounded-control bg-primary px-4 py-2 text-[13px] font-medium text-white transition-colors hover:bg-primary-hover"
        @click="openCreate"
      >
        {{ t.list.new_button }}
      </button>
    </template>

    <!-- 卡片视图：内置连接器固定首张卡 + 自建服务卡墙 -->
    <template #cards>
      <CatalogCard
        :name="t.list.connector_name"
        :sub="t.list.connector_code"
        :desc="c.connector_desc"
        :icon-path="CAT_ICON.mcp"
        :icon-class="CAT_ICON_CLASS.mcp"
        :tags="connectorTags"
        :meta="connectorMeta"
        :status="c.tag_official"
        status-tone="info"
        :switch-on="null"
        :actions="connectorActions"
        :menu="connectorMenu"
        :clickable="!!tencentRow"
        :detail-label="catalogTexts.detail"
        @open="tencentRow && openDetail(tencentRow)"
        @action="onConnectorAction"
        @menu="onConnectorMenu"
      />
      <CatalogCard
        v-for="s in cardRows"
        :key="s.id"
        :name="s.name"
        :sub="s.code"
        :desc="cardDesc(s)"
        :icon-path="CAT_ICON.mcp"
        :icon-class="CAT_ICON_CLASS.mcp"
        :tags="cardTags(s)"
        :meta="cardMeta(s)"
        :status="statusText(s.status)"
        :status-tone="statusTone(s.status)"
        :switch-on="null"
        :actions="cardActions(s)"
        :menu="cardMenu"
        :detail-label="catalogTexts.detail"
        @open="openDetail(s)"
        @action="(k: string) => onCardAction(k, s)"
        @menu="(k: string) => onCardMenu(k, s)"
      >
        <!-- 删除二次确认：内联确认条（.cat-confirm），文案语义与改版前一致 -->
        <template #foot>
          <div v-if="confirmingId === s.id" class="cat-confirm mt-1 w-full">
            <span class="flex-1">{{ t.list.delete_confirm_text }}</span>
            <button
              type="button"
              class="rounded-control bg-[#c0342b] px-3 py-1 text-[12px] font-medium text-white disabled:opacity-60"
              :disabled="deleting"
              @click.stop="confirmDelete(s)"
            >
              {{ t.list.delete_confirm_yes }}
            </button>
            <button
              type="button"
              class="rounded-control border border-line bg-white px-3 py-1 text-[12px] text-ink-secondary hover:bg-sidebar"
              :disabled="deleting"
              @click.stop="confirmingId = null"
            >
              {{ t.common.cancel }}
            </button>
          </div>
        </template>
      </CatalogCard>
      <p v-if="cardRows.length === 0" class="col-span-full py-6 text-center text-[12.5px] text-ink-faint">
        {{ c.self_empty }}
      </p>
    </template>

    <!-- 表格视图：现有六列一列不减，首行仍为连接器入口 -->
    <template #table>
      <table class="tbl w-full border-collapse text-[13px]">
        <thead>
          <tr class="bg-sidebar text-left text-[12px] text-ink-secondary">
            <th class="px-4 py-2.5 font-medium">{{ t.list.col_name }}</th>
            <th class="w-32 px-4 py-2.5 font-medium">{{ t.list.col_code }}</th>
            <th class="px-4 py-2.5 font-medium">{{ t.list.col_endpoint }}</th>
            <th class="w-24 px-4 py-2.5 font-medium">{{ t.list.col_status }}</th>
            <th class="w-40 px-4 py-2.5 font-medium">{{ t.list.col_last_test }}</th>
            <th class="w-48 px-4 py-2.5 font-medium">{{ t.list.col_actions }}</th>
          </tr>
        </thead>
        <tbody>
          <!-- 腾讯文档官方连接器入口行（内置，非库内行；扫码落库后其真实状态由下方同 code 行呈现） -->
          <tr class="border-t border-line bg-sidebar/40">
            <td class="px-4 py-2.5">
              <div class="flex items-center gap-2 whitespace-nowrap">
                <span class="font-medium text-ink">{{ t.list.connector_name }}</span>
                <span class="whitespace-nowrap rounded-full border border-primary/30 bg-primary/5 px-2 py-0.5 text-[11px] text-primary">{{ t.list.connector_tag }}</span>
              </div>
            </td>
            <td class="whitespace-nowrap px-4 py-2.5 font-mono text-[12px] text-ink-secondary">{{ t.list.connector_code }}</td>
            <td class="max-w-[220px] truncate px-4 py-2.5 font-mono text-[12px] text-ink-secondary">
              {{ t.list.connector_endpoint }}
            </td>
            <td class="px-4 py-2.5">
              <McpStatusBadge v-if="tencentRow" :status="tencentRow.status" />
              <span v-else class="inline-flex items-center whitespace-nowrap rounded-full bg-sidebar px-2 py-0.5 text-[11px] text-ink-faint">
                {{ t.list.connector_not_connected }}
              </span>
            </td>
            <td class="px-4 py-2.5 text-[12px] text-ink-secondary">
              {{ tencentRow?.last_test_at ? fmtDateTime(tencentRow.last_test_at) : t.common.never }}
            </td>
            <td class="px-4 py-2.5">
              <div class="flex items-center gap-1">
                <button
                  type="button"
                  class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary"
                  @click="connectorSettingsOpen = true"
                >
                  {{ t.list.connector_settings }}
                </button>
                <button
                  type="button"
                  class="rounded-control px-2 py-1 text-[12px] font-medium text-primary hover:bg-primary/5 disabled:opacity-60"
                  :disabled="connecting"
                  @click="onTencentDocsConnect"
                >
                  {{ connecting ? t.list.connect_waiting : tencentRow ? t.list.connector_reconnect : t.list.connector_connect }}
                </button>
              </div>
            </td>
          </tr>
          <!-- 空态（连接器行之外无其他服务） -->
          <tr v-if="paged.length === 0" class="border-t border-line">
            <td colspan="6" class="py-10 text-center text-body text-ink-faint">{{ t.list.empty }}</td>
          </tr>
          <template v-for="server in paged" :key="server.id">
            <tr class="border-t border-line">
              <td class="px-4 py-2.5">
                <span class="font-medium text-ink">{{ server.name }}</span>
              </td>
              <td class="px-4 py-2.5 font-mono text-[12px] text-ink-secondary">{{ server.code }}</td>
              <td class="max-w-[220px] truncate px-4 py-2.5 font-mono text-[12px] text-ink-secondary">
                {{ server.endpoint }}
              </td>
              <td class="px-4 py-2.5">
                <McpStatusBadge :status="server.status" />
                <div v-if="server.status === 'error' && server.last_error" class="mt-1 max-w-[140px] text-[11px] text-[#c0342b]">
                  {{ server.last_error }}
                </div>
              </td>
              <td class="px-4 py-2.5 text-[12px] text-ink-secondary">
                {{ server.last_test_at ? fmtDateTime(server.last_test_at) : t.common.never }}
              </td>
              <td class="px-4 py-2.5">
                <div class="flex items-center gap-1">
                  <button
                    type="button"
                    class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary"
                    @click="openDetail(server)"
                  >
                    {{ catalogTexts.detail }}
                  </button>
                  <button
                    type="button"
                    class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary"
                    @click="openEdit(server)"
                  >
                    {{ t.list.op_edit }}
                  </button>
                  <button
                    type="button"
                    class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary disabled:opacity-60"
                    :disabled="testingId !== null"
                    @click="onTest(server)"
                  >
                    {{ testingId === server.id ? t.list.op_testing : t.list.op_test }}
                  </button>
                  <button
                    type="button"
                    class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-[#c0342b]"
                    @click="askDelete(server)"
                  >
                    {{ t.list.op_delete }}
                  </button>
                </div>
              </td>
            </tr>
            <!-- 删除二次确认（内联条 .cat-confirm，替代旧自定义红框；文案语义一字未改） -->
            <tr v-if="confirmingId === server.id" class="border-t border-line">
              <td colspan="6" class="px-4 py-2">
                <div class="cat-confirm">
                  <span class="flex-1">{{ t.list.delete_confirm_text }}</span>
                  <button
                    type="button"
                    class="rounded-control bg-[#c0342b] px-3 py-1 text-[12px] font-medium text-white disabled:opacity-60"
                    :disabled="deleting"
                    @click="confirmDelete(server)"
                  >
                    {{ t.list.delete_confirm_yes }}
                  </button>
                  <button
                    type="button"
                    class="rounded-control border border-line bg-white px-3 py-1 text-[12px] text-ink-secondary hover:bg-sidebar"
                    :disabled="deleting"
                    @click="confirmingId = null"
                  >
                    {{ t.common.cancel }}
                  </button>
                </div>
              </td>
            </tr>
          </template>
        </tbody>
      </table>
    </template>
  </CatalogShell>

  <!-- 新建/编辑抽屉 -->
  <McpFormDrawer v-if="drawerOpen" :server="drawerServer" @close="drawerOpen = false" @saved="onSaved" />

  <!-- 腾讯文档连接器定点设置抽屉 -->
  <McpConnectorSettingsDrawer
    v-if="connectorSettingsOpen"
    @close="connectorSettingsOpen = false"
    @saved="fetchList"
  />
</template>
