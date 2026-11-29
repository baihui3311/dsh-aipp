<script setup lang="ts">
/**
 * API 整页详情（2026-10-16 能力目录改版，设计稿 §7-2 `/dev/apis/:id`）。
 * 一条路由承载两类对象（两张表 id 各自成序会重号，用 query 分流，不新增路由）：
 *   默认 = 接入程序详情：概览 / 接口 N / 凭据与账套 / 使用授权 / 调用记录
 *   ?type=endpoint = 接口详情：概览 / 参数模板 / 授权用户 / 调用记录
 * 只读：本页不写任何字段，「编辑」「新建接口」跳回列表页签并带 query 唤起现网表单卡。
 * 凭据只进不出：集成密码永不在详情出现（只有「已录入/未录入」），服务地址剥掉内嵌账号口令段。
 * 数据源全为现有接口：/apis/connectors、/apis/endpoints、/apis/endpoints/{id}/grants、
 * /apis/grant-users、/apis/data-records（028 起每次执行落库 → 「最近调用」「调用记录」）、
 * /apis/connectors/{id}/test（只读探针，与列表同一颗按钮）。
 * 文案来自 components/apis/texts.json。
 */
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ApiError } from '../api/http'
import { listConnectors, listDataRecords, listEndpoints, listGrantUsers, listGrants, testConnector } from '../api/apis'
import CatalogDetail from '../components/catalog/CatalogDetail.vue'
import type { CatalogTag } from '../components/catalog/CatalogCard.vue'
import { CAT_ICON, CAT_ICON_CLASS } from '../components/catalog/catalogShared'
import { useToast } from '../composables/useToast'
import { fmtDateTime } from '../utils/format'
import texts from '../components/apis/texts.json'
import type { ApiConnectorItem, ApiDataRecordItem, ApiEndpointItem, ApiGrantItem, ApiGrantUser } from '../types'

const route = useRoute()
const router = useRouter()
const toast = useToast()
const t = texts
const d = t.detail
const c = t.catalog
const pg = t.page
const fm = t.form

const isEndpoint = computed(() => route.query.type === 'endpoint')
const targetId = computed(() => Number(route.params.id))

const connectors = ref<ApiConnectorItem[]>([])
const endpoints = ref<ApiEndpointItem[]>([])
const grants = ref<ApiGrantItem[]>([])
const grantUsers = ref<ApiGrantUser[]>([])
const records = ref<ApiDataRecordItem[]>([])
const loading = ref(true)
const errorText = ref('')
const tab = ref('overview')
const testing = ref(false)

const connector = computed(() => (isEndpoint.value ? null : connectors.value.find((x) => x.id === targetId.value) ?? null))
const endpoint = computed(() => (isEndpoint.value ? endpoints.value.find((x) => x.id === targetId.value) ?? null : null))
/** 接入程序下的接口（接口清单 / 授权聚合都靠它） */
const childEndpoints = computed(() =>
  connector.value ? endpoints.value.filter((e) => e.connector_id === connector.value?.id) : [],
)
const protocolLabel = computed(() => {
  const cn = connector.value
  if (cn) return cn.auth_mode === 'm10cloud' ? pg.mode_m10cloud : pg.mode_k3cloud
  const owner = endpoint.value ? connectors.value.find((x) => x.id === endpoint.value?.connector_id) : null
  return owner ? (owner.auth_mode === 'm10cloud' ? pg.mode_m10cloud : pg.mode_k3cloud) : ''
})

function fill(tpl: string, kv: Record<string, string>): string {
  return Object.entries(kv).reduce((acc, [k, v]) => acc.replace(`{${k}}`, v), tpl)
}
/** 服务地址脱敏：剥掉可能内嵌的 user:pass@ */
function safeUrl(url: string): string {
  return url.replace(/\/\/[^/@]*@/, '//')
}

const tabs = computed(() =>
  isEndpoint.value
    ? [
        { key: 'overview', label: d.tab_overview },
        { key: 'params', label: d.tab_params },
        { key: 'grants', label: fill(d.tab_grant_users, { n: String(endpoint.value?.grant_count ?? grants.value.length) }) },
        { key: 'records', label: d.tab_records },
      ]
    : [
        { key: 'overview', label: d.tab_overview },
        { key: 'endpoints', label: fill(d.tab_endpoints, { n: String(childEndpoints.value.length) }) },
        { key: 'credential', label: d.tab_credential },
        { key: 'grants', label: fill(d.tab_grants, { n: String(grantTotal.value) }) },
        { key: 'records', label: d.tab_records },
      ],
)

const grantTotal = computed(() => childEndpoints.value.reduce((n, e) => n + e.grant_count, 0))

const statusTags = computed<CatalogTag[]>(() => {
  const out: CatalogTag[] = []
  const enabled = connector.value ? connector.value.enabled : endpoint.value?.enabled
  if (enabled !== undefined) out.push({ text: enabled ? d.status_enabled : d.status_disabled, tone: enabled ? 'ok' : 'muted' })
  if (isEndpoint.value) out.push({ text: 'POST', tone: 'muted', mono: true })
  else out.push({ text: protocolLabel.value, tone: 'info' })
  return out
})

const heroSub = computed(() => {
  const cn = connector.value
  if (cn) {
    return fill(d.hero_sub_conn, {
      code: cn.code,
      n: String(cn.endpoint_count),
      m: String(grantTotal.value),
      pwd: cn.has_password ? pg.has_password : pg.no_password,
      time: fmtDateTime(cn.updated_at),
    })
  }
  const ep = endpoint.value
  if (ep) {
    return fill(d.hero_sub_endpoint, {
      connector: ep.connector_name ?? c.cell_none,
      path: ep.path,
      m: String(ep.grant_count),
      time: fmtDateTime(ep.updated_at),
    })
  }
  return ''
})

const title = computed(() => connector.value?.name ?? endpoint.value?.name ?? '—')

/** 最近调用（同列表口径：调用日志 id 倒序，首命中即最近一次） */
const lastCallByEndpoint = computed<Record<number, ApiDataRecordItem>>(() => {
  const map: Record<number, ApiDataRecordItem> = {}
  for (const r of records.value) {
    if (r.endpoint_id === null || map[r.endpoint_id]) continue
    map[r.endpoint_id] = r
  }
  return map
})

const scopeRecords = computed(() => {
  if (endpoint.value) return records.value.filter((r) => r.endpoint_id === endpoint.value?.id).slice(0, 20)
  const ids = new Set(childEndpoints.value.map((e) => e.id))
  return records.value.filter((r) => (r.endpoint_id !== null && ids.has(r.endpoint_id) ? true : false)).slice(0, 20)
})

/** 授权用户表（接口详情用）：grants 行 + 候选用户姓名补齐 */
interface GrantView {
  id: number
  username: string
  displayName: string
  grantedAt: string | null
}
const grantViews = computed<GrantView[]>(() => {
  const byId = new Map(grantUsers.value.map((u) => [u.id, u]))
  return grants.value.map((g) => ({
    id: g.id,
    username: g.username ?? String(g.user_id),
    displayName: byId.get(g.user_id)?.display_name ?? '',
    grantedAt: g.created_at,
  }))
})

async function fetchAll(): Promise<void> {
  loading.value = true
  errorText.value = ''
  const id = targetId.value
  const epMode = isEndpoint.value
  try {
    const [cn, ep, log] = await Promise.all([listConnectors(), listEndpoints(), listDataRecords(1, 100)])
    connectors.value = cn.items
    endpoints.value = ep.items
    records.value = log.items
    const hit = epMode ? ep.items.find((x) => x.id === id) : cn.items.find((x) => x.id === id)
    if (!hit) {
      errorText.value = d.not_found
      return
    }
    if (epMode) {
      const [g, u] = await Promise.all([listGrants(id), listGrantUsers()])
      grants.value = g
      grantUsers.value = u
    } else {
      grants.value = []
    }
  } catch (e) {
    errorText.value = e instanceof ApiError ? errorTextOf(e.code) : d.not_found
  } finally {
    loading.value = false
  }
}

function errorTextOf(code: number): string {
  const map = t.errors as Record<string, string>
  return map[String(code)] ?? map.fallback
}

async function runTest(): Promise<void> {
  const cn = connector.value
  if (cn === null || testing.value) return
  testing.value = true
  try {
    const r = await testConnector(cn.id)
    toast.show(`${r.ok ? pg.conn_test_ok : pg.conn_test_failed}：${r.message}`, r.ok ? 'success' : 'error')
  } catch (e) {
    toast.show(errorTextOf(e instanceof ApiError ? e.code : -1), 'error')
  } finally {
    testing.value = false
  }
}

/** 编辑走现网表单卡：跳回列表并用 query 唤起（详情不提供任何写控件） */
function back(): void {
  void router.push('/dev/apis')
}
function goEdit(): void {
  const kind = isEndpoint.value ? 'endpoints' : 'connectors'
  const id = targetId.value
  void router.push(`/dev/apis?tab=${kind}&edit=${id}`)
}
function goNewEndpoint(): void {
  void router.push('/dev/apis?tab=endpoints&new=1')
}

onMounted(() => {
  void fetchAll()
})
</script>

<template>
  <CatalogDetail
    :title="title"
    :subtitle="heroSub"
    :status-tags="statusTags"
    :icon-path="CAT_ICON.api"
    :icon-class="CAT_ICON_CLASS.api"
    :tabs="tabs"
    :back-label="isEndpoint ? d.back_endpoint : d.back_conn"
    :loading="loading"
    :loading-text="pg.loading"
    :error-text="errorText"
    v-model:tab="tab"
    @back="back"
    @retry="fetchAll"
  >
    <template #actions>
      <button
        v-if="!isEndpoint"
        type="button"
        class="rounded-control border border-line bg-white px-3 py-1.5 text-[12.5px] text-ink-secondary transition-colors hover:border-primary hover:text-primary disabled:opacity-50"
        :disabled="testing || connector === null"
        @click="runTest"
      >
        {{ testing ? d.op_testing : d.op_test_conn }}
      </button>
      <button
        type="button"
        class="rounded-control border border-line bg-white px-3 py-1.5 text-[12.5px] text-ink-secondary transition-colors hover:border-primary hover:text-primary disabled:opacity-50"
        :disabled="connector === null && endpoint === null"
        @click="goEdit"
      >
        {{ d.op_edit }}
      </button>
      <button
        v-if="!isEndpoint"
        type="button"
        class="rounded-control bg-ink px-3 py-1.5 text-[12.5px] font-medium text-white transition-opacity hover:opacity-90 disabled:opacity-50"
        :disabled="connector === null"
        @click="goNewEndpoint"
      >
        {{ d.op_new_endpoint }}
      </button>
    </template>

    <template #content>
      <!-- ===== 概览 ===== -->
      <template v-if="tab === 'overview'">
        <div v-if="connector" class="cat-sec">
          <div class="cat-sec__h">
            {{ d.sec_conn_state }}<span>{{ d.sec_conn_state_hint }}</span>
          </div>
          <div class="cat-sec__b">
            <p>
              {{ fm.field_base_url }}
              <span class="font-mono text-ink">{{ safeUrl(connector.base_url) }}</span>
              · {{ d.kv_protocol }} {{ protocolLabel }}
              · {{ fm.field_username }}
              <span class="font-mono text-ink">{{ connector.username ?? d.kv_username_none }}</span>
            </p>
            <p v-if="connector.description" class="mt-1 text-ink-secondary">{{ connector.description }}</p>
          </div>
        </div>

        <div v-if="endpoint" class="cat-sec">
          <div class="cat-sec__h">{{ d.sec_desc }}</div>
          <div class="cat-sec__b" :class="{ 'text-ink-faint': !endpoint.description }">
            {{ endpoint.description || fill(c.desc_endpoint_fallback, { path: endpoint.path }) }}
          </div>
        </div>

        <!-- 接入程序：接口清单（含方法/路径/授权数/最近调用） -->
        <div v-if="connector" class="cat-sec">
          <div class="cat-sec__h">
            {{ d.sec_endpoint_list }}<span>{{ childEndpoints.length }}</span>
          </div>
          <div class="cat-sec__b">
            <p v-if="childEndpoints.length === 0" class="text-ink-faint">{{ d.sec_endpoint_list_empty }}</p>
            <table v-else class="w-full border-collapse text-[12.5px]">
              <thead>
                <tr class="bg-sidebar text-left text-[11.5px] text-ink-secondary">
                  <th class="px-3 py-2 font-medium">{{ c.col_name }}</th>
                  <th class="w-20 px-3 py-2 font-medium">{{ c.col_method }}</th>
                  <th class="px-3 py-2 font-medium">{{ c.col_path }}</th>
                  <th class="w-16 px-3 py-2 text-right font-medium">{{ c.col_grants }}</th>
                  <th class="w-44 px-3 py-2 font-medium">{{ c.col_last_call }}</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="e in childEndpoints" :key="e.id" class="border-t border-line">
                  <td class="px-3 py-2">
                    <button type="button" class="text-left font-medium text-ink hover:text-primary" @click="router.push(`/dev/apis/${e.id}?type=endpoint`)">
                      {{ e.name }}
                    </button>
                  </td>
                  <td class="px-3 py-2"><span class="cat-tag font-mono" :title="c.method_note">POST</span></td>
                  <td class="max-w-[240px] truncate px-3 py-2 font-mono text-[11px] text-ink-secondary" :title="e.path">{{ e.path }}</td>
                  <td class="px-3 py-2 text-right text-ink-secondary">{{ e.grant_count }}</td>
                  <td class="px-3 py-2 text-[12px] text-ink-secondary">
                    <template v-if="lastCallByEndpoint[e.id]">
                      {{ fmtDateTime(lastCallByEndpoint[e.id]?.created_at ?? '') }}
                      <span class="cat-tag ml-1" :class="lastCallByEndpoint[e.id]?.status === 'ok' ? 'bg-[#ecfdf3] text-[#12805c]' : 'bg-[#fef2f2] text-[#c0342b]'">
                        {{ lastCallByEndpoint[e.id]?.status === 'ok' ? pg.test_success : pg.test_failed }}
                      </span>
                    </template>
                    <span v-else class="text-ink-faint">{{ c.last_call_never }}</span>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </template>

      <!-- ===== 接口（接入程序页签 2）===== -->
      <div v-if="tab === 'endpoints' && connector" class="cat-sec">
        <div class="cat-sec__h">
          {{ d.sec_endpoint_list }}<span>{{ childEndpoints.length }}</span>
        </div>
        <div class="cat-sec__b">
          <p v-if="childEndpoints.length === 0" class="text-ink-faint">{{ d.sec_endpoint_list_empty }}</p>
          <ul v-else class="flex flex-col gap-2">
            <li v-for="e in childEndpoints" :key="e.id" class="flex items-center gap-2">
              <button type="button" class="min-w-0 flex-1 truncate text-left text-[13px] font-medium text-ink hover:text-primary" @click="router.push(`/dev/apis/${e.id}?type=endpoint`)">
                {{ e.name }}
              </button>
              <span class="shrink-0 font-mono text-[11px] text-ink-faint">{{ e.path }}</span>
              <span class="cat-tag shrink-0" :class="e.enabled ? 'bg-[#ecfdf3] text-[#12805c]' : 'bg-sidebar text-ink-faint'">
                {{ e.enabled ? pg.enabled : pg.disabled }}
              </span>
            </li>
          </ul>
        </div>
      </div>

      <!-- ===== 参数模板（接口详情）===== -->
      <div v-if="tab === 'params' && endpoint" class="cat-sec">
        <div class="cat-sec__h">
          {{ d.sec_params }}<span>{{ d.sec_params_hint }}</span>
        </div>
        <div class="cat-sec__b">
          <p v-if="!endpoint.params_json" class="text-ink-faint">{{ d.sec_params_empty }}</p>
          <pre
            v-else
            class="m-0 max-h-[460px] overflow-auto whitespace-pre-wrap break-all rounded-control bg-sidebar px-3 py-2.5 font-mono text-[12px] leading-[1.6] text-ink-secondary"
          >{{ endpoint.params_json }}</pre>
        </div>
      </div>

      <!-- ===== 凭据与账套（接入程序）===== -->
      <div v-if="tab === 'credential' && connector" class="cat-sec">
        <div class="cat-sec__h">
          {{ d.tab_credential }}<span>{{ d.sec_conn_state_hint }}</span>
        </div>
        <div class="cat-sec__b">
          <div class="cat-kv">
            <div>
              <div class="cat-kv__k">{{ d.kv_url }}</div>
              <div class="cat-kv__v font-mono">{{ safeUrl(connector.base_url) }}</div>
            </div>
            <div>
              <div class="cat-kv__k">{{ d.kv_acct }}</div>
              <div class="cat-kv__v font-mono">{{ connector.acct_id ?? d.kv_acct_none }}</div>
            </div>
            <div>
              <div class="cat-kv__k">{{ d.kv_username }}</div>
              <div class="cat-kv__v font-mono">{{ connector.username ?? d.kv_username_none }}</div>
            </div>
            <div>
              <div class="cat-kv__k">{{ d.kv_password }}</div>
              <div class="cat-kv__v">{{ connector.has_password ? d.kv_password_set : d.kv_password_unset }}</div>
            </div>
          </div>
        </div>
      </div>

      <!-- ===== 使用授权 / 授权用户 ===== -->
      <div v-if="tab === 'grants'" class="cat-sec">
        <div class="cat-sec__h">
          {{ isEndpoint ? d.sec_grants : d.sec_grants_by_endpoint }}
          <span>{{ isEndpoint ? grants.length : grantTotal }}</span>
        </div>
        <div class="cat-sec__b">
          <template v-if="isEndpoint">
            <p v-if="grantViews.length === 0" class="text-ink-faint">{{ d.sec_grants_empty }}</p>
            <table v-else class="w-full border-collapse text-[12.5px]">
              <thead>
                <tr class="bg-sidebar text-left text-[11.5px] text-ink-secondary">
                  <th class="px-3 py-2 font-medium">{{ c.col_user }}</th>
                  <th class="px-3 py-2 font-medium">{{ c.col_display_name }}</th>
                  <th class="px-3 py-2 font-medium">{{ c.col_grantor }}</th>
                  <th class="w-44 px-3 py-2 font-medium">{{ c.col_granted_at }}</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="g in grantViews" :key="g.id" class="border-t border-line">
                  <td class="px-3 py-2 font-mono text-ink">{{ g.username }}</td>
                  <td class="px-3 py-2 text-ink-secondary">{{ g.displayName || c.cell_none }}</td>
                  <!-- 授权人：现网 grants 载荷未透出 granted_by，先占位（见改版报告） -->
                  <td class="px-3 py-2 text-ink-faint">{{ c.cell_none }}</td>
                  <td class="px-3 py-2 text-ink-secondary">{{ g.grantedAt ? fmtDateTime(g.grantedAt) : c.cell_none }}</td>
                </tr>
              </tbody>
            </table>
          </template>
          <table v-else class="w-full border-collapse text-[12.5px]">
            <thead>
              <tr class="bg-sidebar text-left text-[11.5px] text-ink-secondary">
                <th class="px-3 py-2 font-medium">{{ c.col_name }}</th>
                <th class="w-28 px-3 py-2 font-medium">{{ c.col_grants }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="e in childEndpoints" :key="e.id" class="border-t border-line">
                <td class="px-3 py-2">
                  <button type="button" class="text-left text-ink hover:text-primary" @click="router.push(`/dev/apis/${e.id}?type=endpoint`)">
                    {{ e.name }}
                  </button>
                </td>
                <td class="px-3 py-2 text-ink-secondary">{{ e.grant_count }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>

      <!-- ===== 调用记录 ===== -->
      <div v-if="tab === 'records'" class="cat-sec">
        <div class="cat-sec__h">
          {{ d.sec_records }}<span>{{ fill(d.sec_records_hint, { n: String(scopeRecords.length) }) }} · {{ d.records_note }}</span>
        </div>
        <div class="cat-sec__b">
          <p v-if="scopeRecords.length === 0" class="text-ink-faint">{{ d.sec_records_empty }}</p>
          <table v-else class="w-full border-collapse text-[12.5px]">
            <thead>
              <tr class="bg-sidebar text-left text-[11.5px] text-ink-secondary">
                <th class="w-44 px-3 py-2 font-medium">{{ d.col_time }}</th>
                <th class="px-3 py-2 font-medium">{{ d.col_endpoint }}</th>
                <th class="w-32 px-3 py-2 font-medium">{{ d.col_operator }}</th>
                <th class="w-20 px-3 py-2 text-right font-medium">{{ d.col_latency }}</th>
                <th class="w-40 px-3 py-2 font-medium">{{ d.col_result }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="r in scopeRecords" :key="r.id" class="border-t border-line">
                <td class="px-3 py-2 font-mono text-[11.5px] text-ink-secondary">{{ fmtDateTime(r.created_at) }}</td>
                <td class="px-3 py-2 text-ink">{{ r.endpoint_name }}</td>
                <td class="px-3 py-2 font-mono text-[11.5px] text-ink-secondary">{{ r.username }}</td>
                <td class="px-3 py-2 text-right text-ink-secondary">{{ r.latency_ms ?? 0 }}{{ pg.test_latency_suffix }}</td>
                <td class="px-3 py-2">
                  <span class="cat-tag" :class="r.status === 'ok' ? 'bg-[#ecfdf3] text-[#12805c]' : 'bg-[#fef2f2] text-[#c0342b]'">
                    {{ r.status === 'ok' ? pg.test_success : pg.test_failed }}
                  </span>
                  <span v-if="r.error_message" class="ml-1 text-[11px] text-ink-faint" :title="r.error_message">{{ r.error_message }}</span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </template>

    <template #aside>
      <div v-if="connector" class="cat-kv">
        <div>
          <div class="cat-kv__k">{{ d.kv_code }}</div>
          <div class="cat-kv__v font-mono">{{ connector.code }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_protocol }}</div>
          <div class="cat-kv__v">{{ protocolLabel }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_acct }}</div>
          <div class="cat-kv__v font-mono">{{ connector.acct_id ?? d.kv_acct_none }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_password }}</div>
          <div class="cat-kv__v">{{ connector.has_password ? d.kv_password_set : d.kv_password_unset }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_status }}</div>
          <div class="cat-kv__v">{{ connector.enabled ? d.status_enabled : d.status_disabled }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_grant_count }}</div>
          <div class="cat-kv__v">{{ grantTotal }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_created }}</div>
          <div class="cat-kv__v">{{ fmtDateTime(connector.created_at) }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_updated }}</div>
          <div class="cat-kv__v">{{ fmtDateTime(connector.updated_at) }}</div>
        </div>
      </div>

      <div v-else-if="endpoint" class="cat-kv">
        <div>
          <div class="cat-kv__k">{{ d.kv_connector }}</div>
          <div class="cat-kv__v">{{ endpoint.connector_name ?? c.cell_none }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_path }}</div>
          <div class="cat-kv__v font-mono text-[12px]">{{ endpoint.path }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_method }}</div>
          <div class="cat-kv__v">{{ d.kv_method_value }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_status }}</div>
          <div class="cat-kv__v">{{ endpoint.enabled ? d.status_enabled : d.status_disabled }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_grant_count }}</div>
          <div class="cat-kv__v">{{ endpoint.grant_count }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_last_call }}</div>
          <div class="cat-kv__v">
            {{ lastCallByEndpoint[endpoint.id] ? fmtDateTime(lastCallByEndpoint[endpoint.id]?.created_at ?? '') : c.last_call_never }}
          </div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_created }}</div>
          <div class="cat-kv__v">{{ fmtDateTime(endpoint.created_at) }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_updated }}</div>
          <div class="cat-kv__v">{{ fmtDateTime(endpoint.updated_at) }}</div>
        </div>
      </div>
    </template>
  </CatalogDetail>
</template>
