<script setup lang="ts">
/**
 * 数据源整页详情（流水页目录改版批次 2 模块 1，设计稿 §2 CG03，路由 /dev/datasources/:id）。
 *
 * 本页的唯一新增职责＝把现网「卡片行内展开」的四个面板搬进整页页签：
 * 视图 · 数据表 · SQL 模板 · 使用授权（面板组件一行未改——它们内部一律按
 * store.viewsForId 取当前数据源 id，故 onMounted 设上 id、离开时交回 closeViews() 清空即可）。
 * 前面多一个「概览」页签：最近一次测试 + 备注 + 右侧连接信息栏。
 *
 * 取数：一次 GET /datasources 全量后按 :id 命中行（只发这一条列表请求，不再打第二条详情请求；
 * 且必须与列表页共用同一份 store.items——ViewManagerPanel 要在这里查行的 type 才能选对
 * 视图名校验正则，编辑抽屉与授权面板同样按 store.items 原位回写）。视图/SQL 模板两笔随页签
 * 首次打开才发（概览才是默认页签，进页就打满三笔会破设计稿「详情页 ≤2 请求」硬指标）。
 * 进页不自动打测试接口（设计稿注 ①，事故 #47 那类打桶）：耗时/失败原因只在点「测试连接」后回显。
 *
 * 凭据零回显：后端出参本就无密码字段，右侧信息栏只给「密文已配置 · 界面不可读」这类状态描述，
 * 不提供也不新增任何「查看密码」入口。
 * 文案全部来自 components/datasource/texts.json（JSON 豁免硬编码扫描，同 mcp 口径）。
 */
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { storeToRefs } from 'pinia'
import { ApiError } from '../api/http'
import { dsErrorText, dsReasonText, useDatasourceStore } from '../stores/datasource'
import { useToast } from '../composables/useToast'
import CatalogDetail from '../components/catalog/CatalogDetail.vue'
import type { CatalogTag } from '../components/catalog/CatalogCard.vue'
import DatasourceFormDrawer from '../components/datasource/DatasourceFormDrawer.vue'
import GrantManagerPanel from '../components/datasource/GrantManagerPanel.vue'
import TableBrowserPanel from '../components/datasource/TableBrowserPanel.vue'
import TemplateFormDrawer from '../components/datasource/TemplateFormDrawer.vue'
import TemplateManagerPanel from '../components/datasource/TemplateManagerPanel.vue'
import ViewManagerPanel from '../components/datasource/ViewManagerPanel.vue'
import ViewPreviewDialog from '../components/datasource/ViewPreviewDialog.vue'
import texts from '../components/datasource/texts.json'
import { fmtDateTime } from '../utils/format'

const store = useDatasourceStore()
const { items } = storeToRefs(store)
const toast = useToast()
const route = useRoute()
const router = useRouter()
const t = texts
const c = texts.catalog
const d = texts.detail

/** 数据库图标（与列表页同一路径常量；catalogShared 未内置 datasource 图标，外壳件禁改故本地登记） */
const DS_ICON_PATH =
  'M12 3c4.4 0 8 1.2 8 2.7S16.4 8.5 12 8.5 4 7.2 4 5.7 7.6 3 12 3zM4 5.7v12.6c0 1.5 3.6 2.7 8 2.7s8-1.2 8-2.7V5.7M4 12c0 1.5 3.6 2.7 8 2.7s8-1.2 8-2.7'

const id = computed(() => Number(route.params.id))
const row = computed(() => items.value.find((i) => i.id === id.value) ?? null)

const loading = ref(false)
const errorText = ref('')
const tab = ref('overview')
const deleting = ref(false)
const confirmDeleteBar = ref(false)
/** 视图/模板取数各只发一次：概览是默认页签，进页不打这两笔（设计稿硬指标「详情页 ≤2 请求」） */
const viewsLoaded = ref(false)
/** SQL 模板计数只在取回后置位，避免页签先显 0 再跳数 */
const tplLoaded = ref(false)

function statusLabel(status: string): string {
  const map: Record<string, string> = {
    untested: t.card.status_untested,
    connected: t.card.status_connected,
    error: t.card.status_error,
    disabled: t.card.status_disabled,
  }
  return map[status] ?? status
}

function statusTone(status: string): CatalogTag['tone'] {
  if (status === 'connected') return 'ok'
  if (status === 'error') return 'err'
  return 'muted'
}

function typeLabel(type: string): string {
  const map: Record<string, string> = {
    mssql: t.card.type_mssql,
    mysql: t.card.type_mysql,
    postgresql: t.card.type_postgresql,
    api: t.card.type_api,
  }
  return map[type] ?? type
}

/** 认证方式中文（复用抽屉既有 auth_* 文案，不再登记第二份） */
function authLabel(authType: string): string {
  const map: Record<string, string> = {
    sql: t.drawer.auth_sql,
    windows: t.drawer.auth_windows,
    none: t.drawer.auth_none,
    bearer: t.drawer.auth_bearer,
    basic: t.drawer.auth_basic,
  }
  return map[authType] ?? authType
}

/** 凭据状态描述（零回显：只说密文保管，绝不给「查看密码」入口） */
function credentialText(authType: string): string {
  if (authType === 'none') return d.credential_none
  if (authType === 'windows') return d.credential_windows
  return d.credential_state
}

function connText(r = row.value): string {
  if (!r) return ''
  if (r.type === 'api') return r.host
  return r.database ? `${r.host}:${r.port} · ${r.database}` : `${r.host}:${r.port}`
}

const subtitle = computed(() => {
  const r = row.value
  if (!r) return ''
  return d.hero_sub
    .replace('{code}', r.code)
    .replace('{conn}', connText(r))
    .replace('{created}', fmtDateTime(r.created_at).slice(0, 10))
    .replace('{updated}', fmtDateTime(r.updated_at))
})

/** 测试连接进行中（store.testingIds 即时态；点了才发，进页不发） */
const testing = computed(() => store.testingIds.includes(id.value))

const statusTags = computed<CatalogTag[]>(() => {
  const r = row.value
  if (!r) return []
  const out: CatalogTag[] = [{ text: typeLabel(r.type), tone: 'info' }]
  if (r.readonly) out.push({ text: t.card.readonly_badge })
  out.push(
    testing.value
      ? { text: t.card.testing, tone: 'muted' }
      : { text: statusLabel(r.status), tone: statusTone(r.status) },
  )
  return out
})

function tabLabel(label: string, n: number | null): string {
  return n === null ? label : d.tab_count.replace('{label}', label).replace('{n}', String(n))
}

const tabs = computed(() => [
  { key: 'overview', label: d.tab_overview },
  { key: 'views', label: tabLabel(t.tabs.views, row.value ? row.value.view_count : null) },
  { key: 'tables', label: t.tabs.tables },
  { key: 'templates', label: tabLabel(t.tabs.templates, tplLoaded.value ? store.templates.length : null) },
  { key: 'grants', label: tabLabel(t.tabs.grants, row.value ? row.value.grant_count : null) },
])

/** 本次会话内即时测试结果（点了「测试连接」才有；进页不自动打接口） */
const liveResult = computed(() => (row.value ? store.lastResults[row.value.id] ?? null : null))

/** 即时测试的补注：成功给耗时，失败给脱敏三分类原因 */
const liveText = computed(() => {
  const r = liveResult.value
  if (!r) return ''
  return r.success ? d.test_latency.replace('{n}', String(r.latency_ms)) : dsReasonText(r.reason_code)
})

/** 最近一次测试成功/失败（优先当场结果，其次服务端缓存列 status / last_test_reason） */
const lastTestOk = computed(() => {
  const r = row.value
  if (!r) return false
  if (liveResult.value) return liveResult.value.success
  return r.status === 'connected' || r.last_test_reason === 'ok'
})

/** 服务端缓存列的失败原因（未当场测试时按 last_test_reason 回落，脱敏三分类同卡片口径） */
const cachedReason = computed(() => {
  const r = row.value
  if (!r || lastTestOk.value || !r.last_test_reason) return ''
  return dsReasonText(r.last_test_reason)
})

async function load(): Promise<void> {
  loading.value = true
  errorText.value = ''
  // store.fetchList 已是纯读（2026-10-16 取消逐行懒心跳），错误码由 store 统一持有
  await store.fetchList()
  if (store.loadErrorCode !== null) errorText.value = dsErrorText(store.loadErrorCode)
  loading.value = false
}

async function onTest(): Promise<void> {
  if (testing.value) return
  try {
    await store.testRow(id.value)
  } catch (e) {
    toast.show(dsErrorText(e instanceof ApiError ? e.code : -1), 'error')
  }
}

async function doDelete(): Promise<void> {
  if (deleting.value) return
  deleting.value = true
  try {
    await store.remove(id.value)
    toast.show(t.drawer.delete_success, 'success')
    void router.push('/dev/datasources')
  } catch (e) {
    toast.show(dsErrorText(e instanceof ApiError ? e.code : -1), 'error')
  } finally {
    deleting.value = false
  }
}

function back(): void {
  void router.push('/dev/datasources')
}

/** 编辑＝唤起现有抽屉（详情只读，抽屉自身回写 store.items） */
function onEdit(): void {
  const r = row.value
  if (r) store.openEdit(r)
}

/** 载入整行并接管面板寻址（store.viewsForId＝本行 id） */
async function activate(): Promise<void> {
  // 加载失败由 errorText 驱动统一错误面板（含 40301 越权直达），无需 toast
  await load()
  viewsLoaded.value = false
  tplLoaded.value = false
  if (!row.value) return
  // 关键设计：四个面板零改动——它们内部按 store.viewsForId 取当前数据源 id
  store.viewsForId = id.value
  await ensurePanelData()
}

/** 面板数据按需取：视图/模板各一笔，只在第一次切到对应页签时发（数据表/使用授权面板自取） */
async function ensurePanelData(): Promise<void> {
  if (!row.value) return
  try {
    if (tab.value === 'views' && !viewsLoaded.value) {
      await store.fetchViews()
      viewsLoaded.value = true
    } else if (tab.value === 'templates' && !tplLoaded.value) {
      await store.fetchTemplates()
      tplLoaded.value = true
    }
  } catch (e) {
    toast.show(dsErrorText(e instanceof ApiError ? e.code : -1), 'error')
  }
}

onMounted(() => void activate())

// 视图/模板页签首次打开才取数（watcher 先于渲染执行，面板不会闪空态）
watch(tab, () => void ensurePanelData())

// router-view 未按 fullPath 加 key：:id 变化时本组件实例被复用，须重挂面板态，
// 否则面板会继续读上一条数据源的 viewsForId（串数据）。
watch(id, () => {
  tab.value = 'overview'
  confirmDeleteBar.value = false
  store.closeViews()
  void activate()
})

onUnmounted(() => {
  // 交回面板态：清空 viewsForId 与其缓存的视图/模板/表清单（禁把服务端数据滞留前端）
  store.closeViews()
})
</script>

<template>
  <CatalogDetail
    :title="row?.name ?? t.page.title"
    :subtitle="subtitle"
    :status-tags="statusTags"
    :icon-path="DS_ICON_PATH"
    :tabs="tabs"
    :back-label="d.back"
    :loading="loading && !row"
    :loading-text="t.page.loading"
    :error-text="errorText"
    v-model:tab="tab"
    @back="back"
    @retry="load"
  >
    <template #actions>
      <template v-if="row">
        <button
          type="button"
          class="cat-btn cat-btn--dark"
          :disabled="testing"
          @click="onTest"
        >
          {{ testing ? d.op_testing : d.op_test }}
        </button>
        <button type="button" class="cat-btn" @click="onEdit">
          {{ t.card.btn_edit }}
        </button>
        <button type="button" class="cat-btn" :title="d.register_view_note" @click="tab = 'views'">
          {{ d.op_register_view }}
        </button>
        <button type="button" class="cat-btn cat-btn--danger" @click="confirmDeleteBar = true">
          {{ t.card.btn_delete }}
        </button>
      </template>
    </template>

    <template #content>
      <!-- 删除二次确认：级联提示文案沿用 texts.json card 段（禁 window.confirm） -->
      <div v-if="confirmDeleteBar && row" class="cat-confirm mb-3">
        <span class="flex-1">{{ t.card.delete_confirm_text }}</span>
        <button
          type="button"
          class="rounded-control bg-[#c0342b] px-3 py-1 text-[12px] font-medium text-white disabled:opacity-60"
          :disabled="deleting"
          @click="doDelete"
        >
          {{ deleting ? t.card.deleting : t.card.delete_confirm_yes }}
        </button>
        <button
          type="button"
          class="rounded-control border border-line bg-white px-3 py-1 text-[12px] text-ink-secondary hover:bg-sidebar"
          :disabled="deleting"
          @click="confirmDeleteBar = false"
        >
          {{ t.card.delete_confirm_no }}
        </button>
      </div>

      <!-- 行已不存在（他人删除 / 越权直达） -->
      <div v-if="!loading && !row && !errorText" class="cat-state">
        <div>{{ d.not_found }}</div>
        <button type="button" class="cat-btn mt-4" @click="back">{{ d.back_list }}</button>
      </div>

      <template v-else-if="row">
        <!-- 概览：最近一次测试 + 备注（耗时只在当场测试后回显） -->
        <template v-if="tab === 'overview'">
          <div class="cat-sec">
            <div class="cat-sec__h">
              {{ d.sec_last_test }}
              <span>{{ statusLabel(row.status) }}</span>
            </div>
            <div class="cat-sec__b">
              <template v-if="row.last_test_at">
                <span :class="lastTestOk ? 'text-[#12805c]' : 'text-[#c0342b]'">
                  {{ (lastTestOk ? d.test_ok : d.test_fail).replace('{time}', fmtDateTime(row.last_test_at)) }}
                </span>
                <span v-if="liveText" class="ml-2">{{ liveText }}</span>
                <span v-else-if="cachedReason" class="ml-2">{{ cachedReason }}</span>
              </template>
              <span v-else class="text-ink-faint">{{ d.test_never }}</span>
              <p class="mt-2 text-[12px] text-ink-faint">{{ d.test_note }}</p>
            </div>
          </div>
          <div class="cat-sec">
            <div class="cat-sec__h">{{ d.sec_remark }}</div>
            <div class="cat-sec__b" :class="{ 'text-ink-faint': !row.remark }">
              {{ row.remark || c.desc_empty }}
            </div>
          </div>
        </template>

        <!-- 其余四页签＝现网四个面板原样搬入（组件零改动，靠 store.viewsForId 寻址） -->
        <ViewManagerPanel v-else-if="tab === 'views'" />
        <TableBrowserPanel v-else-if="tab === 'tables'" />
        <TemplateManagerPanel v-else-if="tab === 'templates'" />
        <GrantManagerPanel v-else-if="tab === 'grants'" />
      </template>
    </template>

    <template #aside>
      <div v-if="row" class="cat-kv">
        <div>
          <div class="cat-kv__k">{{ d.kv_host }}</div>
          <div class="cat-kv__v font-mono text-[12px]">{{ row.host }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_port }}</div>
          <div class="cat-kv__v font-mono text-[12px]">
            {{ row.type === 'api' ? d.value_none : row.port }}
          </div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_database }}</div>
          <div class="cat-kv__v font-mono text-[12px]">{{ row.database || d.value_none }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_username }}</div>
          <div class="cat-kv__v font-mono text-[12px]">{{ row.username || d.value_none }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_auth_type }}</div>
          <div class="cat-kv__v">{{ authLabel(row.auth_type) }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_code }}</div>
          <div class="cat-kv__v font-mono text-[12px]">{{ row.code }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_credential }}</div>
          <div class="cat-kv__v">{{ credentialText(row.auth_type) }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_readonly }}</div>
          <div class="cat-kv__v">{{ row.readonly ? d.readonly_on : d.readonly_off }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_created }}</div>
          <div class="cat-kv__v">{{ fmtDateTime(row.created_at) }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_updated }}</div>
          <div class="cat-kv__v">{{ fmtDateTime(row.updated_at) }}</div>
        </div>
      </div>
      <p v-if="row" class="mt-2 text-[11.5px] leading-[1.6] text-ink-faint">{{ d.credential_note }}</p>
    </template>
  </CatalogDetail>

  <!-- 弹层挂载点（与列表页同一批组件：编辑抽屉 / 预览弹窗 / 模板抽屉，三者零改动） -->
  <DatasourceFormDrawer v-if="store.drawerOpen" />
  <ViewPreviewDialog v-if="store.previewOpen" />
  <TemplateFormDrawer v-if="store.tplDrawerOpen" />
</template>
