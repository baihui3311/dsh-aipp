<script setup lang="ts">
/**
 * API 管理页（迭代 13，路由 /dev/apis 静态路由仅登录校验）。
 * 2026-10-16 能力目录改版（设计稿 §7-1）：三个页级页签重排进 CatalogShell 的 #head-tabs
 * （PageHead tabs 行），每页签一套自己的外壳状态：
 *   ① 接入程序 = 卡片墙（默认）+ 表格可切，卡上留「启用开关 + 测试连接」，编辑/删除进 ···；
 *   ② 接口调用 = 表格（接口要横向比路径与方法），测试调用结果就地展开，
 *      「最近调用」取服务端调用日志（GET /apis/data-records，028 起每次执行落库），
 *      参数模板不再挤在列表里，进详情（/dev/apis/:id?type=endpoint）；
 *   ③ 使用授权 = 关系表不套卡片：左选接口（下拉），右两态页签「已授权 / 未授权」，
 *      替换现网「选择用户 / 名称 /（空列）」的原始表格。
 * 原能力一项不减：新建/编辑（表单卡搬进 #under-bar）· 删除二次确认 · 测试连接 ·
 * 测试调用 · 授权增删 · 40301 越权直达错误面板。
 * 凭据只进不出：密码/token 一律只显示「已录入 / 未录入」，服务地址剥掉可能内嵌的账号口令段。
 * 文案来自 components/apis/texts.json（JSON 豁免硬编码扫描）。
 */
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ApiError } from '../api/http'
import {
  bindGrant,
  createConnector,
  createEndpoint,
  deleteConnector,
  deleteEndpoint,
  executeEndpoint,
  listConnectors,
  listDataRecords,
  listEndpoints,
  listGrantUsers,
  listGrants,
  testConnector,
  unbindGrant,
  updateConnector,
  updateEndpoint,
} from '../api/apis'
import CatalogCard, { type CatalogTag } from '../components/catalog/CatalogCard.vue'
import CatalogShell from '../components/catalog/CatalogShell.vue'
import { CAT_ICON, CAT_ICON_CLASS, catalogTexts } from '../components/catalog/catalogShared'
import { useCatalog, byNameAsc } from '../composables/useCatalog'
import { useToast } from '../composables/useToast'
import { fmtDateTime } from '../utils/format'
import texts from '../components/apis/texts.json'
import type { ApiConnectorItem, ApiEndpointItem, ApiGrantItem, ApiGrantUser } from '../types'

const route = useRoute()
const router = useRouter()
const toast = useToast()
const t = texts
const c = t.catalog
const pg = t.page
const fm = t.form

type HeadTabKey = 'connectors' | 'endpoints' | 'grants'
const headTab = ref<HeadTabKey>('connectors')

const loading = ref(false)
const loadErrorCode = ref<number | null>(null)
const actingId = ref<number | null>(null)

const connectors = ref<ApiConnectorItem[]>([])
const endpoints = ref<ApiEndpointItem[]>([])
const grantUsers = ref<ApiGrantUser[]>([])

const ERROR_TEXTS = t.errors as Record<string, string>
function errorText(code: number): string {
  return ERROR_TEXTS[String(code)] ?? ERROR_TEXTS.fallback
}
function failToast(e: unknown): void {
  toast.show(errorText(e instanceof ApiError ? e.code : -1), 'error')
}
function fill(tpl: string, kv: Record<string, string>): string {
  return Object.entries(kv).reduce((acc, [k, v]) => acc.replace(`{${k}}`, v), tpl)
}
function protocolOf(item: ApiConnectorItem): string {
  return item.auth_mode === 'm10cloud' ? pg.mode_m10cloud : pg.mode_k3cloud
}
/** 服务地址脱敏：连接串里若内嵌 user:pass@ 一律剥掉（凭据只进不出） */
function safeUrl(url: string): string {
  return url.replace(/\/\/[^/@]*@/, '//')
}

// ---------- 最近调用（落库口径，不再只在内存里） ----------
interface LastCall {
  at: string
  ok: boolean
}
const lastCall = ref<Record<number, LastCall>>({})

async function loadLastCalls(): Promise<void> {
  try {
    const data = await listDataRecords(1, 100)
    const map: Record<number, LastCall> = {}
    // 端点返回 id 倒序（最新在前），首次命中即该接口的最近一次
    for (const r of data.items) {
      if (r.endpoint_id === null || map[r.endpoint_id]) continue
      map[r.endpoint_id] = { at: r.created_at, ok: r.status === 'ok' }
    }
    lastCall.value = map
  } catch {
    /* 调用日志取不到只丢「最近调用」列，不影响主列表 */
  }
}

// ---------- 数据加载 ----------
async function fetchAll(): Promise<void> {
  loading.value = true
  loadErrorCode.value = null
  try {
    const [cn, ep] = await Promise.all([listConnectors(), listEndpoints()])
    connectors.value = cn.items
    endpoints.value = ep.items
    if (gEndpointId.value === '' && ep.items.length > 0) gEndpointId.value = String(ep.items[0].id)
    void loadLastCalls()
    if (headTab.value === 'grants') await loadGrants()
  } catch (err) {
    loadErrorCode.value = err instanceof ApiError ? err.code : -1
  } finally {
    loading.value = false
  }
}

function switchHead(key: HeadTabKey): void {
  headTab.value = key
  if (key === 'grants' && gEndpointId.value !== '' && grantsLoadedFor.value !== gEndpointId.value) void loadGrants()
}

// ================= 页签 1：接入程序 =================
const {
  keyword: connKeyword,
  tab: connTab,
  filter: connFilter,
  sort: connSort,
  view: connView,
  page: connPage,
  size: connSize,
  paged: connPaged,
  total: connTotal,
  tabCounts: connCounts,
  sortDefs: connSorts,
  tabs: connTabs,
} = useCatalog<ApiConnectorItem>(connectors, {
  text: (i) => `${i.name} ${i.code} ${i.base_url} ${i.description ?? ''}`,
  tabs: [
    { key: '', label: c.tab_all },
    { key: 'enabled', label: c.tab_enabled },
    { key: 'no_password', label: c.tab_no_password },
    { key: 'disabled', label: c.tab_disabled },
  ],
  // 页签互斥：停用优先于凭据缺失（同时命中只归「停用」，计数不重复）
  tabOf: (i) => (!i.enabled ? 'disabled' : !i.has_password ? 'no_password' : 'enabled'),
  filterOf: (i) => i.auth_mode ?? '',
  sorts: [
    { key: 'updated', label: c.sort_updated, cmp: (a, b) => (b.updated_at ?? '').localeCompare(a.updated_at ?? '') },
    { key: 'name', label: c.sort_name, cmp: byNameAsc((i) => i.name) },
  ],
  defaultSort: 'updated',
  defaultView: 'card',
  storageKey: 'apis-connectors',
})

const connSortOptions = computed(() => connSorts.map((s) => ({ value: s.key, label: s.label })))
const protocolOptions = computed(() => [
  { value: '', label: c.filter_protocol_all },
  { value: 'k3cloud', label: pg.mode_k3cloud },
  { value: 'm10cloud', label: pg.mode_m10cloud },
])

/** 授权人数：接口行已带 grant_count，按所属程序聚合（不额外发请求） */
const grantsByConnector = computed<Record<number, number>>(() => {
  const map: Record<number, number> = {}
  for (const e of endpoints.value) map[e.connector_id] = (map[e.connector_id] ?? 0) + e.grant_count
  return map
})

function connTags(i: ApiConnectorItem): CatalogTag[] {
  const out: CatalogTag[] = [{ text: protocolOf(i), tone: 'info' }]
  out.push(i.acct_id ? { text: fill(c.tag_acct_ok, { acct: i.acct_id }) } : { text: pg.no_acct, tone: 'warn' })
  out.push(i.has_password ? { text: pg.has_password, tone: 'ok' } : { text: pg.no_password, tone: 'err' })
  return out
}

function connMeta(i: ApiConnectorItem): string[] {
  return [
    fill(c.meta_conn, {
      n: String(i.endpoint_count),
      m: String(grantsByConnector.value[i.id] ?? 0),
      time: fmtDateTime(i.updated_at),
    }),
  ]
}

function connStatus(i: ApiConnectorItem): { text: string; tone: CatalogTag['tone'] } {
  return i.enabled ? { text: pg.enabled, tone: 'ok' } : { text: pg.disabled, tone: 'muted' }
}

// 编辑卡（现网表单原样搬进 #under-bar，字段与校验不动）
const emptyConnForm = {
  name: '', code: '', base_url: '', auth_mode: 'k3cloud', acct_id: '', username: '', password: '', description: '', enabled: true,
}
const editingConnectorId = ref<number | null>(null)
const cForm = ref({ ...emptyConnForm })
const confirmingDeleteConnectorId = ref<number | null>(null)
const connTestingId = ref<number | null>(null)

function openNewConnector(): void {
  confirmingDeleteConnectorId.value = null
  editingConnectorId.value = 0
  cForm.value = { ...emptyConnForm }
}

function openEditConnector(item: ApiConnectorItem): void {
  confirmingDeleteConnectorId.value = null
  editingConnectorId.value = item.id
  cForm.value = {
    name: item.name,
    code: item.code,
    base_url: item.base_url,
    auth_mode: item.auth_mode ?? 'k3cloud',
    acct_id: item.acct_id ?? '',
    username: item.username ?? '',
    password: '', // 密码只进不出：编辑态恒空=保持原值不变
    description: item.description ?? '',
    enabled: item.enabled,
  }
}

async function saveConnector(): Promise<void> {
  if (actingId.value !== null) return
  const f = cForm.value
  if (f.name.trim() === '' || f.base_url.trim() === '') {
    toast.show(fm.required_conn, 'error')
    return
  }
  const target = editingConnectorId.value
  actingId.value = target === 0 ? 0 : (target ?? 0)
  try {
    if (target === 0) {
      await createConnector({
        ...f,
        name: f.name.trim(),
        code: f.code.trim(),
        base_url: f.base_url.trim(),
        auth_mode: f.auth_mode as 'k3cloud' | 'm10cloud',
      })
    } else if (target !== null) {
      await updateConnector(target, {
        name: f.name.trim(),
        base_url: f.base_url.trim(),
        auth_mode: f.auth_mode as 'k3cloud' | 'm10cloud',
        acct_id: f.acct_id.trim() || null,
        username: f.username.trim() || null,
        password: f.password === '' ? null : f.password,
        description: f.description.trim() || null,
        enabled: f.enabled,
      })
    }
    editingConnectorId.value = null
    toast.show(pg.saved, 'success')
    await fetchAll()
  } catch (e) {
    failToast(e)
  } finally {
    actingId.value = null
  }
}

async function runConnectorTest(item: ApiConnectorItem): Promise<void> {
  if (connTestingId.value !== null) return
  connTestingId.value = item.id
  try {
    const r = await testConnector(item.id)
    toast.show(`${r.ok ? pg.conn_test_ok : pg.conn_test_failed}：${r.message}`, r.ok ? 'success' : 'error')
  } catch (e) {
    failToast(e)
  } finally {
    connTestingId.value = null
  }
}

/** 启用开关（即时动作，不弹确认；password 传 null=保持原密码不变） */
async function toggleConnector(item: ApiConnectorItem): Promise<void> {
  if (actingId.value !== null) return
  actingId.value = item.id
  try {
    await updateConnector(item.id, {
      name: item.name,
      base_url: item.base_url,
      auth_mode: item.auth_mode ?? 'k3cloud',
      acct_id: item.acct_id,
      username: item.username,
      password: null,
      description: item.description,
      enabled: !item.enabled,
    })
    toast.show(item.enabled ? pg.disabled : pg.enabled, 'success')
    await fetchAll()
  } catch (e) {
    failToast(e)
  } finally {
    actingId.value = null
  }
}

async function confirmDeleteConnector(item: ApiConnectorItem): Promise<void> {
  if (actingId.value !== null) return
  actingId.value = item.id
  try {
    await deleteConnector(item.id)
    confirmingDeleteConnectorId.value = null
    toast.show(pg.deleted, 'success')
    await fetchAll()
  } catch (e) {
    failToast(e)
  } finally {
    actingId.value = null
  }
}

function onConnMenu(key: string, item: ApiConnectorItem): void {
  if (key === 'edit') openEditConnector(item)
  else if (key === 'delete') confirmingDeleteConnectorId.value = item.id
}

function openConnectorDetail(item: ApiConnectorItem): void {
  void router.push(`/dev/apis/${item.id}`)
}

// ================= 页签 2：接口调用 =================
const {
  keyword: epKeyword,
  tab: epTab,
  filter: epFilter,
  sort: epSort,
  page: epPage,
  size: epSize,
  paged: epPaged,
  total: epTotal,
  tabCounts: epCounts,
  sortDefs: epSorts,
  tabs: epTabs,
} = useCatalog<ApiEndpointItem>(endpoints, {
  text: (i) => `${i.name} ${i.path} ${i.connector_name ?? ''} ${i.description ?? ''}`,
  tabs: [
    { key: '', label: c.tab_all },
    { key: 'enabled', label: c.tab_enabled },
    { key: 'disabled', label: c.tab_disabled },
  ],
  tabOf: (i) => (i.enabled ? 'enabled' : 'disabled'),
  filterOf: (i) => String(i.connector_id),
  sorts: [
    { key: 'updated', label: c.sort_updated, cmp: (a, b) => (b.updated_at ?? '').localeCompare(a.updated_at ?? '') },
    { key: 'name', label: c.sort_name, cmp: byNameAsc((i) => i.name) },
  ],
  defaultSort: 'updated',
  storageKey: 'apis-endpoints',
})

const epSortOptions = computed(() => epSorts.map((s) => ({ value: s.key, label: s.label })))
const connectorFilterOptions = computed(() => [
  { value: '', label: `${fm.field_connector}：${catalogTexts.all}` },
  ...connectors.value.map((x) => ({ value: String(x.id), label: x.name })),
])

const emptyEpForm = { connector_id: 0, name: '', path: '', params_json: '', description: '', enabled: true }
const editingEndpointId = ref<number | null>(null)
const eForm = ref({ ...emptyEpForm })
const confirmingDeleteEndpointId = ref<number | null>(null)
const testingId = ref<number | null>(null)
const testResult = ref<{ id: number; success: boolean; latency_ms: number; message: string | null; preview: string } | null>(null)

function openNewEndpoint(): void {
  confirmingDeleteEndpointId.value = null
  editingEndpointId.value = 0
  eForm.value = { ...emptyEpForm, connector_id: connectors.value[0]?.id ?? 0 }
}

function openEditEndpoint(item: ApiEndpointItem): void {
  confirmingDeleteEndpointId.value = null
  editingEndpointId.value = item.id
  eForm.value = {
    connector_id: item.connector_id,
    name: item.name,
    path: item.path,
    params_json: item.params_json ?? '',
    description: item.description ?? '',
    enabled: item.enabled,
  }
}

async function saveEndpoint(): Promise<void> {
  if (actingId.value !== null) return
  const f = eForm.value
  if (f.connector_id <= 0 || f.name.trim() === '' || f.path.trim() === '') {
    toast.show(fm.required_ep, 'error')
    return
  }
  const target = editingEndpointId.value
  actingId.value = target === 0 ? 0 : (target ?? 0)
  try {
    if (target === 0) {
      await createEndpoint({
        connector_id: f.connector_id,
        name: f.name.trim(),
        path: f.path.trim(),
        params_json: f.params_json.trim() || null,
        description: f.description.trim() || null,
        enabled: f.enabled,
      })
    } else if (target !== null) {
      await updateEndpoint(target, {
        name: f.name.trim(),
        path: f.path.trim(),
        params_json: f.params_json.trim() || null,
        description: f.description.trim() || null,
        enabled: f.enabled,
      })
    }
    editingEndpointId.value = null
    toast.show(pg.saved, 'success')
    await fetchAll()
  } catch (e) {
    failToast(e)
  } finally {
    actingId.value = null
  }
}

async function confirmDeleteEndpoint(item: ApiEndpointItem): Promise<void> {
  if (actingId.value !== null) return
  actingId.value = item.id
  try {
    await deleteEndpoint(item.id)
    confirmingDeleteEndpointId.value = null
    toast.show(pg.deleted, 'success')
    await fetchAll()
  } catch (e) {
    failToast(e)
  } finally {
    actingId.value = null
  }
}

/** 测试调用：结果就地展开，同时把这次调用写进「最近调用」列（服务端也已落一行调用日志） */
async function runTest(item: ApiEndpointItem): Promise<void> {
  if (testingId.value !== null) return
  testingId.value = item.id
  try {
    const out = await executeEndpoint(item.id)
    const dataText = out.data === null || out.data === undefined ? pg.test_no_data : JSON.stringify(out.data, null, 2)
    testResult.value = {
      id: item.id,
      success: out.success,
      latency_ms: out.latency_ms,
      message: out.message,
      preview: dataText.length > 4000 ? `${dataText.slice(0, 4000)}…` : dataText,
    }
    lastCall.value = { ...lastCall.value, [item.id]: { at: new Date().toISOString(), ok: out.success } }
  } catch (e) {
    const code = e instanceof ApiError ? e.code : -1
    const detail = e instanceof ApiError && e.message ? e.message : errorText(code)
    testResult.value = { id: item.id, success: false, latency_ms: 0, message: null, preview: detail }
    lastCall.value = { ...lastCall.value, [item.id]: { at: new Date().toISOString(), ok: false } }
  } finally {
    testingId.value = null
  }
}

function openEndpointDetail(item: ApiEndpointItem): void {
  void router.push(`/dev/apis/${item.id}?type=endpoint`)
}

function lastCallOf(id: number): LastCall | null {
  return lastCall.value[id] ?? null
}

// ================= 页签 3：使用授权 =================
interface GrantRow {
  key: string
  userId: number
  username: string
  displayName: string
  kind: 'granted' | 'ungranted'
  grantId: number | null
  grantedAt: string | null
}
const grantRows = ref<GrantRow[]>([])
const gEndpointId = ref('')
const gKeyword = ref('')
const gTab = ref('')
const gPage = ref(1)
const gSize = ref(12)
const grantsLoadedFor = ref('')

const grantTabs = [
  { key: '', label: c.tab_all },
  { key: 'granted', label: c.tab_granted },
  { key: 'ungranted', label: c.tab_ungranted },
]
const grantEndpointOptions = computed(() =>
  endpoints.value.map((e) => ({ value: String(e.id), label: `${e.name}（${e.connector_name ?? c.cell_none}）` })),
)

/** 页签计数：与外壳同口径（关键词过滤后、页签过滤前），保证「点了页签数字不消失」 */
const grantCounts = computed<Record<string, number>>(() => {
  const kw = gKeyword.value.trim().toLowerCase()
  const pool = kw
    ? grantRows.value.filter((r) => `${r.username} ${r.displayName}`.toLowerCase().includes(kw))
    : grantRows.value
  return { '': pool.length, granted: pool.filter((r) => r.kind === 'granted').length, ungranted: pool.filter((r) => r.kind === 'ungranted').length }
})

const grantFiltered = computed(() => {
  const kw = gKeyword.value.trim().toLowerCase()
  return grantRows.value.filter((r) => {
    if (gTab.value && r.kind !== gTab.value) return false
    if (kw && !`${r.username} ${r.displayName}`.toLowerCase().includes(kw)) return false
    return true
  })
})
const grantTotal = computed(() => grantFiltered.value.length)
const grantPaged = computed(() => grantFiltered.value.slice((gPage.value - 1) * gSize.value, gPage.value * gSize.value))

watch([gKeyword, gTab, gEndpointId], () => {
  gPage.value = 1
})
watch(gEndpointId, () => {
  void loadGrants()
})

async function loadGrants(): Promise<void> {
  const id = Number(gEndpointId.value)
  if (!Number.isFinite(id) || id <= 0) {
    grantRows.value = []
    grantsLoadedFor.value = ''
    return
  }
  try {
    const rows: ApiGrantItem[] = await listGrants(id)
    grantsLoadedFor.value = gEndpointId.value
    const granted = new Set(rows.map((r) => r.user_id))
    const byId = new Map(grantUsers.value.map((u) => [u.id, u]))
    const out: GrantRow[] = rows.map((r) => ({
      key: `g-${r.id}`,
      userId: r.user_id,
      username: r.username ?? String(r.user_id),
      displayName: byId.get(r.user_id)?.display_name ?? '',
      kind: 'granted',
      grantId: r.id,
      grantedAt: r.created_at,
    }))
    for (const u of grantUsers.value) {
      if (granted.has(u.id)) continue
      out.push({ key: `u-${u.id}`, userId: u.id, username: u.username, displayName: u.display_name ?? '', kind: 'ungranted', grantId: null, grantedAt: null })
    }
    grantRows.value = out
  } catch (e) {
    failToast(e)
  }
}

async function addGrant(row: GrantRow): Promise<void> {
  const endpointId = Number(gEndpointId.value)
  if (actingId.value !== null || endpointId <= 0) return
  actingId.value = row.userId
  try {
    await bindGrant(row.userId, endpointId)
    toast.show(pg.grant_ok, 'success')
    await Promise.all([loadGrants(), fetchAll()])
  } catch (e) {
    failToast(e)
  } finally {
    actingId.value = null
  }
}

async function removeGrant(row: GrantRow): Promise<void> {
  if (actingId.value !== null || row.grantId === null) return
  actingId.value = row.userId
  try {
    await unbindGrant(row.grantId)
    toast.show(pg.ungrant_ok, 'success')
    await Promise.all([loadGrants(), fetchAll()])
  } catch (e) {
    failToast(e)
  } finally {
    actingId.value = null
  }
}

// ================= 页头 =================
const headTabs = computed(() => [
  { key: 'connectors' as const, label: t.tabs.connectors, n: connectors.value.length },
  { key: 'endpoints' as const, label: t.tabs.endpoints, n: endpoints.value.length },
  { key: 'grants' as const, label: t.tabs.grants, n: 0 },
])

const meta = computed(() =>
  fill(c.meta_count, {
    connectors: String(connectors.value.length),
    endpoints: String(endpoints.value.length),
    grants: String(endpoints.value.reduce((n, e) => n + e.grant_count, 0)),
  }),
)

const loadError = computed(() => (loadErrorCode.value !== null ? errorText(loadErrorCode.value) : ''))

/** 详情页第 10 期只读口径：编辑一律跳回本页并用 query 唤起现网表单卡（?tab=&edit=&new=） */
function applyQuery(): void {
  const q = route.query
  const want = String(q.tab ?? '')
  if (want === 'connectors' || want === 'endpoints' || want === 'grants') headTab.value = want
  const editId = Number(q.edit ?? 0)
  if (Number.isFinite(editId) && editId > 0) {
    if (headTab.value === 'endpoints') {
      const hit = endpoints.value.find((x) => x.id === editId)
      if (hit) openEditEndpoint(hit)
    } else if (headTab.value === 'connectors') {
      const hit = connectors.value.find((x) => x.id === editId)
      if (hit) openEditConnector(hit)
    }
    return
  }
  if (String(q.new ?? '') === '1') {
    if (headTab.value === 'endpoints') openNewEndpoint()
    else if (headTab.value === 'connectors') openNewConnector()
  }
}

onMounted(() => {
  // 加载失败由 loadErrorCode 驱动错误面板（含 40301 越权直达），无需 toast
  void (async () => {
    // 候选用户先落袋：授权表首轮就要用它补姓名与「未授权」差集
    try {
      grantUsers.value = await listGrantUsers()
    } catch {
      grantUsers.value = []
    }
    await fetchAll()
    applyQuery()
  })()
})
</script>

<template>
  <!-- ================= 页签 1：接入程序 ================= -->
  <CatalogShell
    v-if="headTab === 'connectors'"
    :title="pg.title"
    :desc="pg.subtitle"
    :meta="meta"
    :search-placeholder="c.search_conn"
    :tabs="connTabs"
    :tab-counts="connCounts"
    :filter-label="c.filter_protocol_label"
    :filter-options="protocolOptions"
    :sort-options="connSortOptions"
    :loading="loading"
    :loading-text="pg.loading"
    :error-text="loadError"
    :retry-text="pg.retry"
    :empty="connPaged.length === 0"
    :empty-text="pg.empty_connectors"
    :total="connTotal"
    v-model:keyword="connKeyword"
    v-model:tab="connTab"
    v-model:filter="connFilter"
    v-model:sort="connSort"
    v-model:view="connView"
    v-model:page="connPage"
    v-model:size="connSize"
    @retry="fetchAll"
  >
    <template #head-tabs>
      <button
        v-for="tb in headTabs"
        :key="tb.key"
        type="button"
        class="rounded-control px-3 py-1.5 text-[13px] transition-colors"
        :class="headTab === tb.key ? 'bg-sidebar font-medium text-primary' : 'text-ink-secondary hover:bg-sidebar'"
        @click="switchHead(tb.key)"
      >
        {{ tb.label }}<span v-if="tb.n" class="ml-1 text-[11px] text-ink-faint">{{ tb.n }}</span>
      </button>
    </template>

    <template #actions>
      <button
        v-if="loadErrorCode === null"
        type="button"
        class="rounded-control bg-primary px-3.5 py-1.5 text-[13px] font-medium text-white hover:bg-primary-hover"
        @click="openNewConnector"
      >
        {{ pg.btn_new_connector }}
      </button>
    </template>

    <!-- 编辑卡：现网表单原样搬进外壳 under-bar（改版只动摆位，不动字段与校验） -->
    <template #under-bar>
      <div v-if="editingConnectorId !== null" class="rounded-card border border-primary/40 bg-sidebar p-4">
        <div class="mb-3 text-[14px] font-medium text-ink">
          {{ editingConnectorId === 0 ? fm.title_new_connector : fm.title_edit_connector }}
        </div>
        <div class="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
          <label class="flex flex-col gap-1">
            <span class="text-[12px] font-medium text-ink-secondary">{{ fm.field_name }}</span>
            <input v-model="cForm.name" type="text" maxlength="100" :placeholder="fm.field_name_ph"
              class="rounded-control border border-line px-2.5 py-1.5 text-[13px] text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20" />
          </label>
          <label class="flex flex-col gap-1">
            <span class="text-[12px] font-medium text-ink-secondary">{{ fm.field_code }}</span>
            <input v-model="cForm.code" type="text" maxlength="64" :placeholder="fm.field_code_ph" :disabled="editingConnectorId !== 0"
              class="rounded-control border border-line px-2.5 py-1.5 text-[13px] text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20 disabled:bg-sidebar disabled:text-ink-faint" />
          </label>
          <label class="flex flex-col gap-1">
            <span class="text-[12px] font-medium text-ink-secondary">{{ fm.field_base_url }}</span>
            <input v-model="cForm.base_url" type="text" maxlength="500" :placeholder="fm.field_base_url_ph"
              class="rounded-control border border-line px-2.5 py-1.5 text-[13px] text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20" />
          </label>
          <label class="flex flex-col gap-1">
            <span class="text-[12px] font-medium text-ink-secondary">{{ fm.field_auth_mode }}</span>
            <select v-model="cForm.auth_mode"
              class="rounded-control border border-line bg-white px-2.5 py-1.5 text-[13px] text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20">
              <option value="k3cloud">{{ fm.field_auth_mode_k3 }}</option>
              <option value="m10cloud">{{ fm.field_auth_mode_m10 }}</option>
            </select>
          </label>
          <label class="flex flex-col gap-1">
            <span class="text-[12px] font-medium text-ink-secondary">{{ fm.field_acct_id }}</span>
            <input v-model="cForm.acct_id" type="text" maxlength="100" :placeholder="fm.field_acct_id_ph"
              class="rounded-control border border-line px-2.5 py-1.5 text-[13px] text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20" />
          </label>
          <label class="flex flex-col gap-1">
            <span class="text-[12px] font-medium text-ink-secondary">{{ fm.field_username }}</span>
            <input v-model="cForm.username" type="text" maxlength="128" :placeholder="fm.field_username_ph" autocomplete="off"
              class="rounded-control border border-line px-2.5 py-1.5 text-[13px] text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20" />
          </label>
          <label class="flex flex-col gap-1">
            <span class="text-[12px] font-medium text-ink-secondary">{{ fm.field_password }}</span>
            <input v-model="cForm.password" type="password" maxlength="128" :placeholder="fm.field_password_ph" autocomplete="new-password"
              class="rounded-control border border-line px-2.5 py-1.5 text-[13px] text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20" />
          </label>
          <label class="flex flex-col gap-1 sm:col-span-2 lg:col-span-3">
            <span class="text-[12px] font-medium text-ink-secondary">{{ fm.field_description }}</span>
            <input v-model="cForm.description" type="text" maxlength="500" :placeholder="fm.field_description_ph"
              class="rounded-control border border-line px-2.5 py-1.5 text-[13px] text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20" />
          </label>
        </div>
        <div class="mt-3 flex items-center gap-3">
          <label class="flex items-center gap-2">
            <input v-model="cForm.enabled" type="checkbox" class="h-4 w-4 rounded-control border border-line accent-primary" />
            <span class="text-body text-ink">{{ fm.field_enabled }}</span>
          </label>
          <div class="flex-1"></div>
          <button type="button" class="rounded-control border border-line bg-white px-3 py-1.5 text-[13px] text-ink-secondary hover:bg-white"
            @click="editingConnectorId = null">{{ pg.btn_cancel }}</button>
          <button type="button" class="rounded-control bg-primary px-3.5 py-1.5 text-[13px] font-medium text-white hover:bg-primary-hover disabled:opacity-60"
            :disabled="actingId !== null" @click="saveConnector">{{ pg.btn_save }}</button>
        </div>
      </div>
    </template>

    <template #cards>
      <CatalogCard
        v-for="item in connPaged"
        :key="item.id"
        :name="item.name"
        :sub="fill(c.sub_code_protocol, { code: item.code, protocol: item.auth_mode === 'm10cloud' ? 'Open API' : 'kdsvc' })"
        :desc="item.description || fill(c.desc_conn_fallback, { code: item.code, protocol: protocolOf(item) })"
        :icon-path="CAT_ICON.api"
        :icon-class="CAT_ICON_CLASS.api"
        :tags="connTags(item)"
        :meta="connMeta(item)"
        :status="connStatus(item).text"
        :status-tone="connStatus(item).tone"
        :switch-on="item.enabled"
        :switch-disabled="actingId !== null"
        :switch-title="item.enabled ? c.toggle_on_title : c.toggle_off_title"
        :actions="[{ key: 'test', label: connTestingId === item.id ? pg.btn_conn_testing : pg.btn_conn_test }]"
        :menu="[
          { key: 'edit', label: c.menu_edit },
          { key: 'delete', label: c.menu_delete, danger: true },
        ]"
        :detail-label="catalogTexts.detail"
        @open="openConnectorDetail(item)"
        @toggle="toggleConnector(item)"
        @action="runConnectorTest(item)"
        @menu="(k: string) => onConnMenu(k, item)"
      >
        <!-- 整卡可点进详情，确认条必须 click.stop，否则点「确认删除」会先跳走 -->
        <template #foot>
          <div v-if="confirmingDeleteConnectorId === item.id" class="cat-confirm mt-1 w-full" @click.stop>
            <span class="min-w-0 flex-1">{{ pg.delete_confirm_connector }}</span>
            <button type="button" class="rounded-control bg-[#c0342b] px-2.5 py-1 text-[12px] font-medium text-white disabled:opacity-60"
              :disabled="actingId === item.id" @click="confirmDeleteConnector(item)">{{ pg.confirm_yes }}</button>
            <button type="button" class="rounded-control border border-line bg-white px-2.5 py-1 text-[12px] text-ink-secondary hover:bg-sidebar"
              @click="confirmingDeleteConnectorId = null">{{ pg.confirm_no }}</button>
          </div>
        </template>
      </CatalogCard>
    </template>

    <template #table>
      <table class="tbl w-full border-collapse text-[13px]">
        <thead>
          <tr class="bg-sidebar text-left text-[12px] text-ink-secondary">
            <th class="px-4 py-2.5 font-medium">{{ c.col_name }}</th>
            <th class="w-32 px-4 py-2.5 font-medium">{{ c.col_code }}</th>
            <th class="w-24 px-4 py-2.5 font-medium">{{ c.col_protocol }}</th>
            <th class="px-4 py-2.5 font-medium">{{ c.col_url }}</th>
            <th class="w-28 px-4 py-2.5 font-medium">{{ c.col_credential }}</th>
            <th class="w-16 px-4 py-2.5 font-medium">{{ c.col_endpoints }}</th>
            <th class="w-16 px-4 py-2.5 font-medium">{{ c.col_grants }}</th>
            <th class="w-20 px-4 py-2.5 font-medium">{{ c.col_status }}</th>
            <th class="w-48 px-4 py-2.5 font-medium">{{ c.col_actions }}</th>
          </tr>
        </thead>
        <tbody>
          <template v-for="item in connPaged" :key="item.id">
            <tr class="border-t border-line">
              <td class="px-4 py-2.5">
                <button type="button" class="truncate text-left font-medium text-ink hover:text-primary" @click="openConnectorDetail(item)">
                  {{ item.name }}
                </button>
              </td>
              <td class="px-4 py-2.5 font-mono text-[12px] text-ink-secondary">{{ item.code }}</td>
              <td class="px-4 py-2.5 text-[12px] text-ink-secondary">{{ protocolOf(item) }}</td>
              <td class="max-w-[240px] truncate px-4 py-2.5 font-mono text-[11px] text-ink-faint">{{ safeUrl(item.base_url) }}</td>
              <td class="px-4 py-2.5 text-[12px]">
                <span class="cat-tag" :class="item.has_password ? 'bg-[#ecfdf3] text-[#12805c]' : 'bg-[#fef2f2] text-[#c0342b]'">
                  {{ item.has_password ? pg.has_password : pg.no_password }}
                </span>
              </td>
              <td class="px-4 py-2.5 text-[12px] text-ink-secondary">{{ item.endpoint_count }}</td>
              <td class="px-4 py-2.5 text-[12px] text-ink-secondary">{{ grantsByConnector[item.id] ?? 0 }}</td>
              <td class="px-4 py-2.5">
                <span class="cat-tag" :class="item.enabled ? 'bg-[#ecfdf3] text-[#12805c]' : 'bg-sidebar text-ink-faint'">
                  {{ item.enabled ? pg.enabled : pg.disabled }}
                </span>
              </td>
              <td class="px-4 py-2.5">
                <div class="flex items-center gap-1">
                  <button type="button" class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary disabled:opacity-50"
                    :disabled="connTestingId !== null" @click="runConnectorTest(item)">
                    {{ connTestingId === item.id ? pg.btn_conn_testing : pg.btn_conn_test }}
                  </button>
                  <button type="button" class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary"
                    @click="openEditConnector(item)">{{ pg.btn_edit }}</button>
                  <button type="button" class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-[#c0342b] disabled:opacity-50"
                    :disabled="actingId === item.id" @click="confirmingDeleteConnectorId = item.id">{{ pg.btn_delete }}</button>
                </div>
              </td>
            </tr>
            <tr v-if="confirmingDeleteConnectorId === item.id" class="border-t border-line">
              <td colspan="9" class="px-4 py-2">
                <div class="cat-confirm">
                  <span class="flex-1">{{ pg.delete_confirm_connector }}</span>
                  <button type="button" class="rounded-control bg-[#c0342b] px-3 py-1 text-[12px] font-medium text-white disabled:opacity-60"
                    :disabled="actingId === item.id" @click="confirmDeleteConnector(item)">{{ pg.confirm_yes }}</button>
                  <button type="button" class="rounded-control border border-line bg-white px-3 py-1 text-[12px] text-ink-secondary hover:bg-sidebar"
                    @click="confirmingDeleteConnectorId = null">{{ pg.confirm_no }}</button>
                </div>
              </td>
            </tr>
          </template>
        </tbody>
      </table>
    </template>
  </CatalogShell>

  <!-- ================= 页签 2：接口调用（表格：接口要横向比路径与方法） ================= -->
  <CatalogShell
    v-else-if="headTab === 'endpoints'"
    :title="pg.title"
    :desc="pg.subtitle"
    :meta="meta"
    :search-placeholder="c.search_endpoint"
    :tabs="epTabs"
    :tab-counts="epCounts"
    :filter-label="fm.field_connector"
    :filter-options="connectorFilterOptions"
    :sort-options="epSortOptions"
    :view-switch="false"
    view="table"
    :loading="loading"
    :loading-text="pg.loading"
    :error-text="loadError"
    :retry-text="pg.retry"
    :empty="epPaged.length === 0"
    :empty-text="pg.empty_endpoints"
    :total="epTotal"
    v-model:keyword="epKeyword"
    v-model:tab="epTab"
    v-model:filter="epFilter"
    v-model:sort="epSort"
    v-model:page="epPage"
    v-model:size="epSize"
    @retry="fetchAll"
  >
    <template #head-tabs>
      <button
        v-for="tb in headTabs"
        :key="tb.key"
        type="button"
        class="rounded-control px-3 py-1.5 text-[13px] transition-colors"
        :class="headTab === tb.key ? 'bg-sidebar font-medium text-primary' : 'text-ink-secondary hover:bg-sidebar'"
        @click="switchHead(tb.key)"
      >
        {{ tb.label }}<span v-if="tb.n" class="ml-1 text-[11px] text-ink-faint">{{ tb.n }}</span>
      </button>
    </template>

    <template #actions>
      <button
        v-if="loadErrorCode === null"
        type="button"
        class="rounded-control bg-primary px-3.5 py-1.5 text-[13px] font-medium text-white hover:bg-primary-hover"
        @click="openNewEndpoint"
      >
        {{ pg.btn_new_endpoint }}
      </button>
    </template>

    <template #under-bar>
      <div v-if="editingEndpointId !== null" class="rounded-card border border-primary/40 bg-sidebar p-4">
        <div class="mb-3 text-[14px] font-medium text-ink">
          {{ editingEndpointId === 0 ? fm.title_new_endpoint : fm.title_edit_endpoint }}
        </div>
        <div class="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
          <label class="flex flex-col gap-1">
            <span class="text-[12px] font-medium text-ink-secondary">{{ fm.field_connector }}</span>
            <select v-model="eForm.connector_id" :disabled="editingEndpointId !== 0"
              class="rounded-control border border-line bg-white px-2.5 py-1.5 text-[13px] text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20 disabled:bg-sidebar">
              <option v-for="x in connectors" :key="x.id" :value="x.id">{{ x.name }}（{{ x.code }}）</option>
            </select>
          </label>
          <label class="flex flex-col gap-1">
            <span class="text-[12px] font-medium text-ink-secondary">{{ fm.field_name }}</span>
            <input v-model="eForm.name" type="text" maxlength="100" :placeholder="fm.field_name_ph"
              class="rounded-control border border-line px-2.5 py-1.5 text-[13px] text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20" />
          </label>
          <label class="flex flex-col gap-1">
            <span class="text-[12px] font-medium text-ink-secondary">{{ fm.field_enabled }}</span>
            <label class="flex items-center gap-2 py-1">
              <input v-model="eForm.enabled" type="checkbox" class="h-4 w-4 rounded-control border border-line accent-primary" />
              <span class="text-body text-ink">{{ eForm.enabled ? pg.enabled : pg.disabled }}</span>
            </label>
          </label>
          <label class="flex flex-col gap-1 sm:col-span-2 lg:col-span-3">
            <span class="text-[12px] font-medium text-ink-secondary">{{ fm.field_path }}</span>
            <input v-model="eForm.path" type="text" maxlength="500" :placeholder="fm.field_path_ph"
              class="rounded-control border border-line px-2.5 py-1.5 font-mono text-[12px] text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20" />
          </label>
          <label class="flex flex-col gap-1 sm:col-span-2 lg:col-span-3">
            <span class="text-[12px] font-medium text-ink-secondary">{{ fm.field_params_json }}</span>
            <textarea v-model="eForm.params_json" rows="5" :placeholder="fm.field_params_json_ph"
              class="rounded-control border border-line px-2.5 py-1.5 font-mono text-[12px] text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"></textarea>
          </label>
          <label class="flex flex-col gap-1 sm:col-span-2 lg:col-span-3">
            <span class="text-[12px] font-medium text-ink-secondary">{{ fm.field_description }}</span>
            <input v-model="eForm.description" type="text" maxlength="500" :placeholder="fm.field_description_ph"
              class="rounded-control border border-line px-2.5 py-1.5 text-[13px] text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20" />
          </label>
        </div>
        <div class="mt-3 flex items-center gap-3">
          <div class="flex-1"></div>
          <button type="button" class="rounded-control border border-line bg-white px-3 py-1.5 text-[13px] text-ink-secondary hover:bg-white"
            @click="editingEndpointId = null">{{ pg.btn_cancel }}</button>
          <button type="button" class="rounded-control bg-primary px-3.5 py-1.5 text-[13px] font-medium text-white hover:bg-primary-hover disabled:opacity-60"
            :disabled="actingId !== null" @click="saveEndpoint">{{ pg.btn_save }}</button>
        </div>
      </div>
    </template>

    <template #table>
      <table class="tbl w-full border-collapse text-[13px]">
        <thead>
          <tr class="bg-sidebar text-left text-[12px] text-ink-secondary">
            <th class="px-4 py-2.5 font-medium">{{ c.col_name }}</th>
            <th class="w-20 px-4 py-2.5 font-medium" :title="c.method_note">{{ c.col_method }}</th>
            <th class="px-4 py-2.5 font-medium">{{ c.col_path }}</th>
            <th class="w-36 px-4 py-2.5 font-medium">{{ c.col_connector }}</th>
            <th class="w-20 px-4 py-2.5 font-medium">{{ c.col_grants }}</th>
            <th class="w-40 px-4 py-2.5 font-medium" :title="c.last_call_note">{{ c.col_last_call }}</th>
            <th class="w-20 px-4 py-2.5 font-medium">{{ c.col_status }}</th>
            <th class="w-52 px-4 py-2.5 font-medium">{{ c.col_actions }}</th>
          </tr>
        </thead>
        <tbody>
          <template v-for="item in epPaged" :key="item.id">
            <tr class="border-t border-line">
              <td class="px-4 py-2.5">
                <button type="button" class="truncate text-left font-medium text-ink hover:text-primary" @click="openEndpointDetail(item)">
                  {{ item.name }}
                </button>
              </td>
              <td class="px-4 py-2.5">
                <span class="cat-tag font-mono" :title="c.method_note">POST</span>
              </td>
              <td class="max-w-[280px] truncate px-4 py-2.5 font-mono text-[11px] text-ink-secondary" :title="item.path">{{ item.path }}</td>
              <td class="px-4 py-2.5 text-[12px] text-ink-secondary">{{ item.connector_name ?? c.cell_none }}</td>
              <td class="px-4 py-2.5 text-[12px] text-ink-secondary">{{ item.grant_count }}</td>
              <td class="px-4 py-2.5 text-[12px]">
                <span v-if="lastCallOf(item.id) === null" class="text-ink-faint">{{ c.last_call_never }}</span>
                <span v-else class="flex items-center gap-1.5">
                  <span class="text-ink-secondary">{{ fmtDateTime(lastCallOf(item.id)?.at ?? '') }}</span>
                  <span
                    class="cat-tag"
                    :class="lastCallOf(item.id)?.ok ? 'bg-[#ecfdf3] text-[#12805c]' : 'bg-[#fef2f2] text-[#c0342b]'"
                  >{{ lastCallOf(item.id)?.ok ? pg.test_success : pg.test_failed }}</span>
                </span>
              </td>
              <td class="px-4 py-2.5">
                <span class="cat-tag" :class="item.enabled ? 'bg-[#ecfdf3] text-[#12805c]' : 'bg-sidebar text-ink-faint'">
                  {{ item.enabled ? pg.enabled : pg.disabled }}
                </span>
              </td>
              <td class="px-4 py-2.5">
                <div class="flex items-center gap-1">
                  <button type="button" class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary disabled:opacity-50"
                    :disabled="testingId !== null" @click="runTest(item)">
                    {{ testingId === item.id ? pg.btn_testing : pg.btn_test }}
                  </button>
                  <button type="button" class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary"
                    @click="openEndpointDetail(item)">{{ catalogTexts.detail }}</button>
                  <button type="button" class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary"
                    @click="openEditEndpoint(item)">{{ pg.btn_edit }}</button>
                  <button type="button" class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-[#c0342b] disabled:opacity-50"
                    :disabled="actingId === item.id" @click="confirmingDeleteEndpointId = item.id">{{ pg.btn_delete }}</button>
                </div>
              </td>
            </tr>
            <!-- 测试调用结果就地展开（原能力保留） -->
            <tr v-if="testResult && testResult.id === item.id" class="border-t border-line">
              <td colspan="8" class="px-4 py-2">
                <div class="rounded-control border border-line bg-sidebar p-3">
                  <div class="mb-1 flex items-center gap-2 text-[12px]">
                    <span class="font-medium text-ink-secondary">{{ c.test_result_title }}</span>
                    <span class="font-medium" :class="testResult.success ? 'text-[#12805c]' : 'text-[#c0342b]'">
                      {{ testResult.success ? pg.test_success : pg.test_failed }}
                    </span>
                    <span class="text-ink-faint">{{ testResult.latency_ms }}{{ pg.test_latency_suffix }}</span>
                    <span v-if="testResult.message" class="min-w-0 flex-1 truncate text-ink-secondary" :title="testResult.message">{{ testResult.message }}</span>
                  </div>
                  <pre class="max-h-64 overflow-auto whitespace-pre-wrap break-all font-mono text-[11px] leading-[1.6] text-ink-secondary">{{ testResult.preview }}</pre>
                </div>
              </td>
            </tr>
            <tr v-if="confirmingDeleteEndpointId === item.id" class="border-t border-line">
              <td colspan="8" class="px-4 py-2">
                <div class="cat-confirm">
                  <span class="flex-1">{{ pg.delete_confirm_endpoint }}</span>
                  <button type="button" class="rounded-control bg-[#c0342b] px-3 py-1 text-[12px] font-medium text-white disabled:opacity-60"
                    :disabled="actingId === item.id" @click="confirmDeleteEndpoint(item)">{{ pg.confirm_yes }}</button>
                  <button type="button" class="rounded-control border border-line bg-white px-3 py-1 text-[12px] text-ink-secondary hover:bg-sidebar"
                    @click="confirmingDeleteEndpointId = null">{{ pg.confirm_no }}</button>
                </div>
              </td>
            </tr>
          </template>
        </tbody>
      </table>
    </template>
  </CatalogShell>

  <!-- ================= 页签 3：使用授权（关系表不套卡片） ================= -->
  <CatalogShell
    v-else
    :title="pg.title"
    :desc="pg.subtitle"
    :meta="meta"
    :search-placeholder="c.search_grant"
    :tabs="grantTabs"
    :tab-counts="grantCounts"
    :filter-label="c.filter_endpoint_label"
    :filter-options="grantEndpointOptions"
    :sort-options="[]"
    :view-switch="false"
    view="table"
    :loading="loading"
    :loading-text="pg.loading"
    :error-text="loadError"
    :retry-text="pg.retry"
    :empty="grantTotal === 0"
    :empty-text="grantEndpointOptions.length === 0 ? c.grant_empty_endpoint : pg.grant_empty"
    :total="grantTotal"
    v-model:keyword="gKeyword"
    v-model:tab="gTab"
    v-model:filter="gEndpointId"
    v-model:page="gPage"
    v-model:size="gSize"
    @retry="fetchAll"
  >
    <template #head-tabs>
      <button
        v-for="tb in headTabs"
        :key="tb.key"
        type="button"
        class="rounded-control px-3 py-1.5 text-[13px] transition-colors"
        :class="headTab === tb.key ? 'bg-sidebar font-medium text-primary' : 'text-ink-secondary hover:bg-sidebar'"
        @click="switchHead(tb.key)"
      >
        {{ tb.label }}<span v-if="tb.n" class="ml-1 text-[11px] text-ink-faint">{{ tb.n }}</span>
      </button>
    </template>

    <template #under-bar>
      <div class="flex items-center gap-2 text-[12px] text-ink-faint">
        <span>{{ c.grant_hint }}</span>
        <span v-if="gEndpointId !== ''" class="text-ink-faint">· {{ pg.grant_endpoint_label }}</span>
      </div>
    </template>

    <template #table>
      <table class="tbl w-full border-collapse text-[13px]">
        <thead>
          <tr class="bg-sidebar text-left text-[12px] text-ink-secondary">
            <th class="w-64 px-4 py-2.5 font-medium">{{ c.col_user }}</th>
            <th class="w-64 px-4 py-2.5 font-medium">{{ c.col_display_name }}</th>
            <th v-if="gTab !== 'ungranted'" class="w-40 px-4 py-2.5 font-medium">{{ c.col_grantor }}</th>
            <th v-if="gTab !== 'ungranted'" class="w-44 px-4 py-2.5 font-medium">{{ c.col_granted_at }}</th>
            <th class="w-28 px-4 py-2.5 font-medium">{{ c.col_actions }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in grantPaged" :key="row.key" class="border-t border-line">
            <td class="px-4 py-2.5 font-mono text-[12px] text-ink">{{ row.username }}</td>
            <td class="px-4 py-2.5 text-[12px] text-ink-secondary">{{ row.displayName || c.cell_none }}</td>
            <!-- 授权人：现网 GET /apis/endpoints/{id}/grants 未透出 granted_by，先占位（见改版报告） -->
            <td v-if="gTab !== 'ungranted'" class="px-4 py-2.5 text-[12px] text-ink-faint">{{ c.cell_none }}</td>
            <td v-if="gTab !== 'ungranted'" class="px-4 py-2.5 text-[12px] text-ink-secondary">
              {{ row.grantedAt ? fmtDateTime(row.grantedAt) : c.cell_none }}
            </td>
            <td class="px-4 py-2.5">
              <button
                v-if="row.kind === 'granted'"
                type="button"
                class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-[#c0342b] disabled:opacity-50"
                :disabled="actingId === row.userId"
                @click="removeGrant(row)"
              >
                {{ pg.btn_ungrant }}
              </button>
              <button
                v-else
                type="button"
                class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary disabled:opacity-50"
                :disabled="actingId === row.userId"
                @click="addGrant(row)"
              >
                {{ pg.btn_grant }}
              </button>
            </td>
          </tr>
        </tbody>
      </table>
    </template>
  </CatalogShell>
</template>
