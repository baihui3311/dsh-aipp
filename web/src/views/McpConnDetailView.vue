<script setup lang="ts">
/**
 * MCP 连接整页详情（2026-10-16 流水页目录改版批二·模块2，设计稿 _cat5_b2.html CG06 `/dev/mcp-connections/:id`）。
 * 页签＝概览（客户端配置片段）/ 作用域 / 调用；右信息栏 .cat-kv 一份，hero 带轮换密钥·复制片段·启停·删除。
 *
 * 数据源：GET /mcp-connections 摘要行按 id 命中（服务端无单条端点，列表即客户端全量，一次请求，零 N+1）；
 * 片段走 GET /mcp-connections/{id}/config?client=qoder（概览页签懒加载一次，零密钥）。
 *
 * 作用域页签走「退路口径」：复核 web/src/api/mcpConn.ts 与后端 app/api/v1/mcp_connections.py 后确认
 * 没有逐视图明细（展示名/列/RLS 映射）的读端点，本批不新增端点、不改 api 层，
 * 故只渲染生效计数 + 列表元素自带的 scope.view_ids / template_codes / datasource_ids，并在页面上把这条例由说清楚。
 *
 * 调用页签照实：只有累计 call_count 与 last_used_at（实测 38 条里 36 条为 0），不画时间轴、不伪造明细，
 * 逐条留痕指路审计日志。
 *
 * 凭据红线：明文密钥只在「轮换」响应面板出现一次（本组件局部 ref，关掉/离开即丢），
 * 不进 localStorage、不进 URL、不进日志、不作为 prop 下传；配置片段零密钥；
 * 侧栏凭据只写「已配置」布尔，绝不回显任何密钥。文案全部来自 components/mcpconn/texts.json。
 */
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  deleteMcpConn, getMcpConnConfig, listMcpConns, rotateMcpConnKey, setMcpConnEnabled, type McpConnItem,
} from '../api/mcpConn'
import CatalogDetail from '../components/catalog/CatalogDetail.vue'
import type { CatalogTag } from '../components/catalog/CatalogCard.vue'
import { CAT_ICON, CAT_ICON_CLASS } from '../components/catalog/catalogShared'
import {
  connDateTime, connFill, connSourceText, connStatusTone, connStatusText, connTexts, connToastText,
} from '../components/mcpconn/mcpConnShared'
import { useToast } from '../composables/useToast'

const route = useRoute()
const router = useRouter()
const toast = useToast()
const t = connTexts
const d = t.detail

const item = ref<McpConnItem | null>(null)
const loading = ref(true)
const errorText = ref('')
const tab = ref('overview')

const tabs = computed(() => [
  { key: 'overview', label: d.tab_overview },
  { key: 'scope', label: connFill(d.tab_scope, { n: String(item.value?.effective_view_count ?? 0) }) },
  { key: 'call', label: d.tab_call },
])

/** 配置片段（零密钥）：概览页签懒加载一次，同 id 不重复请求 */
const snippet = ref('')
const snippetLoading = ref(false)
const snippetError = ref('')
const snippetLoadedFor = ref<number | null>(null)

async function fetchOne(): Promise<void> {
  loading.value = true
  errorText.value = ''
  try {
    const id = Number(route.params.id)
    const rows = (await listMcpConns()).items
    item.value = rows.find((r) => r.id === id) ?? null
    if (!item.value) errorText.value = d.not_found
    else void ensureSnippet()
  } catch (e) {
    errorText.value = connToastText(e)
  } finally {
    loading.value = false
  }
}

async function ensureSnippet(force = false): Promise<void> {
  const cur = item.value
  if (!cur || snippetLoading.value) return
  if (!force && snippetLoadedFor.value === cur.id && snippet.value) return
  snippetLoading.value = true
  snippetError.value = ''
  try {
    const out = await getMcpConnConfig(cur.id, 'qoder')
    snippet.value = JSON.stringify(out.config, null, 2)
    snippetLoadedFor.value = cur.id
  } catch (e) {
    snippetError.value = `${d.snippet_fail_prefix}${connToastText(e)}`
  } finally {
    snippetLoading.value = false
  }
}

/** 一次性明文密钥：只活在局部 ref，面板关掉即清空（不写存储、不进地址栏、不打日志） */
const rotatedKey = ref('')
const rotating = ref(false)
const toggling = ref(false)
const deleting = ref(false)
const confirmDel = ref(false)

async function rotate(): Promise<void> {
  const cur = item.value
  if (!cur || rotating.value) return
  rotating.value = true
  try {
    const out = await rotateMcpConnKey(cur.id)
    rotatedKey.value = out.api_key_once
    snippetLoadedFor.value = null
    await fetchOne()
  } catch (e) {
    toast.show(connToastText(e), 'error')
  } finally {
    rotating.value = false
  }
}

async function copySnippet(): Promise<void> {
  if (!item.value) return
  if (!snippet.value) await ensureSnippet()
  if (!snippet.value) {
    toast.show(snippetError.value || d.snippet_empty, 'error')
    return
  }
  await copyText(snippet.value)
}

async function copyText(text: string): Promise<void> {
  try {
    await navigator.clipboard.writeText(text)
    toast.show(t.common.copied, 'success')
  } catch {
    toast.show(t.common.copy_fail, 'error')
  }
}

async function toggle(): Promise<void> {
  const cur = item.value
  if (!cur || toggling.value) return
  toggling.value = true
  const turnOn = cur.status !== 'active'
  try {
    await setMcpConnEnabled(cur.id, turnOn)
    toast.show(turnOn ? t.list.enable_success : t.list.disable_success, 'success')
    await fetchOne()
  } catch (e) {
    toast.show(connToastText(e), 'error')
  } finally {
    toggling.value = false
  }
}

async function confirmDelete(): Promise<void> {
  const cur = item.value
  if (!cur || deleting.value) return
  deleting.value = true
  try {
    await deleteMcpConn(cur.id)
    toast.show(t.list.delete_success, 'success')
    void router.push('/dev/mcp-connections')
  } catch (e) {
    toast.show(connToastText(e), 'error')
    deleting.value = false
    confirmDel.value = false
  }
}

const statusTags = computed<CatalogTag[]>(() => {
  const cur = item.value
  if (!cur) return []
  return [
    { text: connStatusText(cur.status), tone: connStatusTone(cur.status) },
    { text: connFill(t.catalog.tag_view_n, { n: String(cur.effective_view_count) }), tone: 'info' },
  ]
})

const subtitle = computed(() => {
  const cur = item.value
  if (!cur) return ''
  return connFill(d.hero_sub, {
    code: cur.code,
    owner: cur.owner_name ?? t.catalog.owner_unknown,
    source: connSourceText(cur.created_source),
    time: cur.updated_at ? connDateTime(cur.updated_at) : t.common.none,
  })
})

/** 作用域声明项：scope 是列表元素自带字段（后端 _parse_scope 可能给空对象），不再发请求
 *  fail-closed 口径：某维度未圈定即该维度一律不授予 */
const declaredViewIds = computed<string[]>(() => (item.value?.scope?.view_ids ?? []).map(String))
const declaredTplCodes = computed<string[]>(() => (item.value?.scope?.template_codes ?? []).map(String))
const declaredDsIds = computed<string[]>(() => (item.value?.scope?.datasource_ids ?? []).map(String))

function back(): void {
  void router.push('/dev/mcp-connections')
}

onMounted(fetchOne)
</script>

<template>
  <CatalogDetail
    :title="item?.name ?? t.common.none"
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
    @retry="fetchOne"
  >
    <template #actions>
      <template v-if="item">
        <button
          type="button"
          class="cat-btn cat-btn--dark"
          :disabled="rotating"
          @click="rotate"
        >
          {{ rotating ? d.busy : d.op_rotate }}
        </button>
        <button type="button" class="cat-btn" @click="copySnippet">
          {{ d.op_copy_snippet }}
        </button>
        <button
          type="button"
          class="cat-btn"
          :disabled="toggling"
          @click="toggle"
        >
          {{ toggling ? d.busy : item.status === 'active' ? d.op_disable : d.op_enable }}
        </button>
        <button
          type="button"
          class="cat-btn cat-btn--danger"
          :disabled="confirmDel"
          @click="confirmDel = true"
        >
          {{ d.op_delete }}
        </button>
      </template>
    </template>

    <template #content>
      <!-- 危险动作内联确认条（禁 window.confirm） -->
      <div v-if="confirmDel && item" class="cat-confirm mb-3">
        <span class="flex-1">{{ connFill(d.delete_confirm_text, { name: item.name }) }}</span>
        <button
          type="button"
          class="rounded-control bg-[#c0342b] px-3 py-1 text-[12px] font-medium text-white disabled:opacity-60"
          :disabled="deleting"
          @click="confirmDelete"
        >
          {{ deleting ? d.busy : d.delete_confirm_yes }}
        </button>
        <button
          type="button"
          class="rounded-control border border-line bg-white px-3 py-1 text-[12px] text-ink-secondary hover:bg-sidebar"
          :disabled="deleting"
          @click="confirmDel = false"
        >
          {{ t.common.cancel }}
        </button>
      </div>

      <!-- 一次性明文密钥面板（仅轮换响应存活，关闭即不可再取；与确认条互不影响，避免点删除把刚签发的密钥顶掉） -->
      <div v-if="rotatedKey" class="mb-3 rounded-control border border-[#f0c000] bg-[#fff8e6] p-4">
        <div class="mb-1 text-[13px] font-semibold text-[#b25e09]">{{ t.catalog.key_panel_title }}</div>
        <div class="break-all font-mono text-[12px] text-[#b25e09]">{{ rotatedKey }}</div>
        <div class="mt-1 text-[11.5px] leading-relaxed text-[#b25e09]">{{ t.catalog.key_panel_hint }}</div>
        <div class="mt-2 flex gap-2">
          <button
            type="button"
            class="rounded-control border border-[#f0c000] px-2 py-1 text-[11.5px] text-[#b25e09]"
            @click="copyText(rotatedKey)"
          >
            {{ t.catalog.key_panel_copy }}
          </button>
          <button
            type="button"
            class="rounded-control border border-[#f0c000] px-2 py-1 text-[11.5px] text-[#b25e09]"
            @click="rotatedKey = ''"
          >
            {{ t.catalog.key_panel_close }}
          </button>
        </div>
      </div>

      <template v-if="item">
        <!-- 概览：客户端配置片段（零密钥）+ 三步说明 -->
        <div v-if="tab === 'overview'" class="cat-sec">
          <div class="cat-sec__h">
            {{ d.sec_snippet }}<span>{{ d.sec_snippet_hint }}</span>
          </div>
          <div class="cat-sec__b">
            <div v-if="snippetLoading" class="text-ink-faint">{{ t.catalog.config_panel_loading }}</div>
            <div v-else-if="snippetError" class="text-[#c0342b]">{{ snippetError }}</div>
            <pre v-else-if="snippet" class="overflow-auto rounded-control bg-[#0f1420] p-3 font-mono text-[11.5px] leading-relaxed text-[#dbe4f5]">{{ snippet }}</pre>
            <div v-else class="text-ink-faint">{{ d.snippet_empty }}</div>
            <div class="mt-3">
              <div class="cat-kv__k">{{ t.catalog.step_title }}</div>
              <ol class="mt-1 list-decimal pl-5 text-[12.5px] leading-relaxed">
                <li>{{ t.catalog.step_1 }}</li>
                <li>{{ t.catalog.step_2 }}</li>
                <li>{{ t.catalog.step_3 }}</li>
              </ol>
              <p class="mt-2 text-[12px] text-ink-faint">{{ t.catalog.step_note }}</p>
            </div>
          </div>
        </div>

        <!-- 作用域：生效计数 + 声明 id/code（无逐视图明细读端点，零新增端点） -->
        <div v-if="tab === 'scope'" class="cat-sec">
          <div class="cat-sec__h">
            {{ d.sec_scope }}<span>{{ d.sec_scope_hint }}</span>
          </div>
          <div class="cat-sec__b">
            <div class="grid grid-cols-2 gap-3 sm:grid-cols-3">
              <div>
                <div class="cat-kv__k">{{ d.scope_eff_views }}</div>
                <div class="cat-kv__v">{{ connFill(d.scope_eff_views_n, { n: String(item.effective_view_count) }) }}</div>
              </div>
              <div>
                <div class="cat-kv__k">{{ d.scope_eff_templates }}</div>
                <div class="cat-kv__v">{{ connFill(d.scope_eff_templates_n, { n: String(item.effective_template_count ?? 0) }) }}</div>
              </div>
              <div>
                <div class="cat-kv__k">{{ d.scope_direct }}</div>
                <div class="cat-kv__v">{{ item.allow_table_direct ? t.common.allow : t.common.deny }}</div>
              </div>
            </div>

            <div class="mt-4 flex flex-col gap-3">
              <div>
                <div class="cat-kv__k">{{ d.scope_declared_views }}</div>
                <div v-if="declaredViewIds.length" class="mt-1 flex flex-wrap gap-1">
                  <span v-for="v in declaredViewIds" :key="v" class="cat-tag font-mono">{{ v }}</span>
                </div>
                <div v-else class="mt-1 text-[12px] text-ink-faint">{{ d.scope_empty_dim }}</div>
              </div>
              <div>
                <div class="cat-kv__k">{{ d.scope_declared_templates }}</div>
                <div v-if="declaredTplCodes.length" class="mt-1 flex flex-wrap gap-1">
                  <span v-for="code in declaredTplCodes" :key="code" class="cat-tag font-mono">{{ code }}</span>
                </div>
                <div v-else class="mt-1 text-[12px] text-ink-faint">{{ d.scope_empty_dim }}</div>
              </div>
              <div>
                <div class="cat-kv__k">{{ d.scope_datasources }}</div>
                <div v-if="declaredDsIds.length" class="mt-1 flex flex-wrap gap-1">
                  <span v-for="ds in declaredDsIds" :key="ds" class="cat-tag font-mono">{{ ds }}</span>
                </div>
                <div v-else class="mt-1 text-[12px] text-ink-faint">{{ d.scope_empty_dim }}</div>
              </div>
            </div>

            <p class="mt-3 rounded-control bg-sidebar px-3 py-2 text-[12px] leading-relaxed text-ink-faint">
              {{ d.scope_no_rows }}
            </p>
          </div>
        </div>

        <!-- 调用：只有累计数与最后使用时间（不留痕明细端点，不画时间轴） -->
        <div v-if="tab === 'call'" class="cat-sec">
          <div class="cat-sec__h">
            {{ d.sec_call_summary }}<span>{{ connStatusText(item.status) }}</span>
          </div>
          <div class="cat-sec__b">
            <div class="grid grid-cols-2 gap-3">
              <div>
                <div class="cat-kv__k">{{ d.call_total }}</div>
                <div class="cat-kv__v">{{ connFill(d.call_total_n, { n: String(item.call_count) }) }}</div>
              </div>
              <div>
                <div class="cat-kv__k">{{ d.call_last_used }}</div>
                <div class="cat-kv__v" :class="{ 'text-ink-faint': !item.last_used_at }">
                  {{ item.last_used_at ? connDateTime(item.last_used_at) : d.call_never }}
                </div>
              </div>
            </div>
            <p class="mt-3 rounded-control bg-sidebar px-3 py-2 text-[12px] leading-relaxed text-ink-faint">
              {{ d.call_note }}
            </p>
          </div>
        </div>
      </template>
    </template>

    <template #aside>
      <div v-if="item" class="cat-kv">
        <div>
          <div class="cat-kv__k">{{ d.kv_endpoint }}</div>
          <div class="cat-kv__v font-mono text-[11.5px] font-normal">{{ item.endpoint }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_key }}</div>
          <!-- 只给布尔：has_key → 已配置；任何密钥明文都不在此出现 -->
          <div class="cat-kv__v">
            <span class="cat-tag" :class="item.has_key ? 'bg-[#ecfdf3] text-[#12805c]' : 'bg-[#fef2f2] text-[#c0342b]'">
              {{ item.has_key ? d.kv_key_configured : d.kv_key_none }}
            </span>
          </div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_max_rows }}</div>
          <div class="cat-kv__v">{{ connFill(d.kv_max_rows_n, { n: String(item.max_rows) }) }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_direct }}</div>
          <div class="cat-kv__v">{{ item.allow_table_direct ? t.common.allow : t.common.deny }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_expire }}</div>
          <div class="cat-kv__v" :class="{ 'text-ink-faint': !item.expire_at }">
            {{ item.expire_at ? connDateTime(item.expire_at) : t.common.long_term }}
          </div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_note }}</div>
          <div class="cat-kv__v" :class="{ 'text-ink-faint': !item.note }">{{ item.note || d.note_none }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_source }}</div>
          <div class="cat-kv__v">{{ connSourceText(item.created_source) }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_owner }}</div>
          <div class="cat-kv__v">{{ item.owner_name ?? t.catalog.owner_unknown }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_updated }}</div>
          <div class="cat-kv__v" :class="{ 'text-ink-faint': !item.updated_at }">
            {{ item.updated_at ? connDateTime(item.updated_at) : t.common.none }}
          </div>
        </div>
      </div>
    </template>
  </CatalogDetail>
</template>
