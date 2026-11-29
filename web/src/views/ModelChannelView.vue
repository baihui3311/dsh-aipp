<script setup lang="ts">
/**
 * 模型通道管理页（迭代 10，R10-23 P1；PRD §7.5b，契约 §7.11，挂 model:manage）。
 * 2026-10-16 能力目录改版（设计稿 §10-1）：目录外壳标准页——卡片墙（默认）+ 表格（可切）
 * + 搜索/状态页签/Provider 下拉/排序/分页；3 条也要有整页详情（ModelDetailView，/dev/models/:id）。
 * 原能力一项不减：新建/编辑抽屉（密钥零回显与校验不动）、测试连通双态、设为默认、启停、删除二次确认、40301 错误面板。
 * 两处口径变化（设计稿拍板）：
 * ① 「设为默认」从行内直点改为只进 ··· 与详情 hero——误点会改变全平台，且改前必出「当前默认是谁」的确认条；
 * ② Base URL 从列表列移除（内网端点不该在目录里常驻），凭据只在详情出摘要，密钥/端点明文一律不回显。
 * 页面文案全部来自 components/channel/texts.json（JSON 豁免硬编码扫描同 mcp 口径）。
 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ApiError } from '../api/http'
import {
  deleteModelChannel,
  listModelChannels,
  setDefaultModelChannel,
  testModelChannel,
  updateModelChannel,
} from '../api/channel'
import CatalogCard, {
  type CatalogAction,
  type CatalogTag,
  type CatalogTone,
} from '../components/catalog/CatalogCard.vue'
import CatalogShell from '../components/catalog/CatalogShell.vue'
import { CAT_ICON, CAT_ICON_CLASS, catalogTexts } from '../components/catalog/catalogShared'
import ChannelFormDrawer from '../components/channel/ChannelFormDrawer.vue'
import ChannelStatusBadge from '../components/channel/ChannelStatusBadge.vue'
import {
  channelErrorText,
  channelTexts,
  channelToastText,
  providerLabel,
} from '../components/channel/channelShared'
import RowMenu, { type RowMenuItem } from '../components/common/RowMenu.vue'
import { byDateDesc, byNameAsc, useCatalog, type CatalogOptionDef } from '../composables/useCatalog'
import { useToast } from '../composables/useToast'
import { fmtDateTime } from '../utils/format'
import type { ModelChannelItem, ModelChannelStatus } from '../types'

/**
 * 列表行的本地视图模型：设计稿 §2-1 要求卡面 meta 出「被 N 个智能体使用 / 最近测试耗时」，
 * 两者都要服务端聚合与落列（现接口未透出），types/index.ts 本任务禁改，故页面侧交集可选消费：
 * 缺字段即不渲染该标签/该段，绝不画 0 冒充事实。created_at/updated_at 后端 channel_out 已回传，
 * 类型尚未同步，同样按可选处理。
 */
type ModelChannelRow = ModelChannelItem & {
  used_by_agents?: number | null
  last_test_latency_ms?: number | null
  created_at?: string
  updated_at?: string
}

const toast = useToast()
const router = useRouter()
const t = channelTexts
const c = t.catalog

const items = ref<ModelChannelRow[]>([])
const loading = ref(false)
const loadErrorCode = ref<number | null>(null)

/** 测试连通进行中的通道 id */
const testingId = ref<number | null>(null)
/**
 * 本次会话内测出的延迟：服务端只落 last_test_at/last_error，没有延迟列（要加 DDL），
 * 故点过「测试连通」后先把结果挂在内存里让卡面 meta 立刻可见，刷新即回落到接口值。
 */
const testedLatency = ref<Record<number, number>>({})

/** 删除 / 改默认二次确认进行中的通道 id（内联确认条，不走 window.confirm） */
const confirming = ref<{ id: number; action: 'delete' | 'default' } | null>(null)
const deleting = ref(false)
const settingDefault = ref(false)

/** 新建/编辑抽屉态（null + open=新建；channel + open=编辑） */
const drawerChannel = ref<ModelChannelItem | null>(null)
const drawerOpen = ref(false)

async function fetchList(): Promise<void> {
  loading.value = true
  try {
    items.value = (await listModelChannels()) as ModelChannelRow[]
    loadErrorCode.value = null
  } catch (e) {
    loadErrorCode.value = e instanceof ApiError ? e.code : -1
  } finally {
    loading.value = false
  }
}

function openCreate(): void {
  drawerChannel.value = null
  drawerOpen.value = true
}

function openEdit(channel: ModelChannelItem): void {
  drawerChannel.value = channel
  drawerOpen.value = true
}

function onSaved(): void {
  void fetchList()
}

/** 测试连通：成功绿 toast（含延迟）/ 失败红 toast + 服务端 reason；结果回写后整表再拉取 */
async function onTest(channel: ModelChannelRow): Promise<void> {
  if (testingId.value !== null) return
  testingId.value = channel.id
  try {
    const res = await testModelChannel(channel.id)
    if (res.ok) {
      toast.show(`${t.list.test_success_prefix}${res.latency_ms ?? 0}${t.list.test_success_suffix}`, 'success')
    } else {
      toast.show(`${t.list.test_fail_prefix}${res.reason ?? ''}`, 'error')
    }
    if (typeof res.latency_ms === 'number') testedLatency.value = { ...testedLatency.value, [channel.id]: res.latency_ms }
    void fetchList()
  } catch (e) {
    toast.show(channelToastText(e), 'error')
  } finally {
    testingId.value = null
  }
}

/** 设为默认（事务内清旧置新；成功后整表再拉取） */
async function onSetDefault(channel: ModelChannelRow): Promise<void> {
  if (settingDefault.value) return
  settingDefault.value = true
  try {
    await setDefaultModelChannel(channel.id)
    confirming.value = null
    toast.show(t.list.set_default_success, 'success')
    void fetchList()
  } catch (e) {
    toast.show(channelToastText(e), 'error')
  } finally {
    settingDefault.value = false
  }
}

/** 停用/启用（status 仅 active/disabled 管理面直设，error 为系统回写态） */
async function onToggleStatus(channel: ModelChannelRow): Promise<void> {
  const next = channel.status === 'disabled' ? 'active' : 'disabled'
  try {
    await updateModelChannel(channel.id, { status: next })
    toast.show(next === 'disabled' ? t.list.disable_success : t.list.enable_success, 'success')
    void fetchList()
  } catch (e) {
    toast.show(channelToastText(e), 'error')
  }
}

function askDelete(channel: ModelChannelRow): void {
  confirming.value = { id: channel.id, action: 'delete' }
}

async function confirmDelete(channel: ModelChannelRow): Promise<void> {
  if (deleting.value) return
  deleting.value = true
  try {
    await deleteModelChannel(channel.id)
    confirming.value = null
    toast.show(t.list.delete_success, 'success')
    void fetchList()
  } catch (e) {
    // 默认通道禁删 40001 / 被引用 40902：直显服务端 message
    toast.show(channelToastText(e), 'error')
  } finally {
    deleting.value = false
  }
}

function askSetDefault(channel: ModelChannelRow): void {
  confirming.value = { id: channel.id, action: 'default' }
}

function onCardAction(key: string, channel: ModelChannelRow): void {
  if (key === 'test') void onTest(channel)
}

function onCardMenu(key: string, channel: ModelChannelRow): void {
  if (key === 'edit') openEdit(channel)
  else if (key === 'delete') askDelete(channel)
  else if (key === 'set_default') askSetDefault(channel)
}

function openDetail(channel: ModelChannelItem): void {
  void router.push(`/dev/models/${channel.id}`)
}

// ---------- 目录外壳状态 ----------
const { keyword, tab, filter, sort, view, page, size, sizes, paged, total, tabCounts, sortDefs, tabs } =
  useCatalog<ModelChannelRow>(items, {
    text: (m) => `${m.name} ${m.code} ${m.model_name} ${m.provider}`,
    tabs: [
      { key: '', label: c.tab_all },
      { key: 'active', label: c.tab_active },
      { key: 'error', label: c.tab_error },
      { key: 'disabled', label: c.tab_disabled },
    ],
    tabOf: (m) => m.status,
    filterOf: (m) => m.provider,
    sorts: [
      { key: 'last_test', label: c.sort_last_test, cmp: byDateDesc((m) => m.last_test_at) },
      { key: 'name', label: c.sort_name, cmp: byNameAsc((m) => m.name) },
    ],
    defaultSort: 'last_test',
    defaultSize: 12,
    storageKey: 'models',
  })

/** Provider 下拉只出数据里真实存在的值（不新增语义、不硬编码枚举顺序） */
const filterOptions = computed<CatalogOptionDef[]>(() => {
  const seen: string[] = []
  for (const m of items.value) if (!seen.includes(m.provider)) seen.push(m.provider)
  return [
    { value: '', label: c.filter_option_all },
    ...seen.map((p) => ({ value: p, label: c.filter_option.replace('{label}', providerLabel(p)) })),
  ]
})

const meta = computed(() => {
  let active = 0
  let defaults = 0
  for (const m of items.value) {
    if (m.status === 'active') active += 1
    if (m.is_default) defaults += 1
  }
  return c.meta_count
    .replace('{active}', String(active))
    .replace('{defaults}', String(defaults))
    .replace('{total}', String(items.value.length))
})

const emptyText = computed(() => (items.value.length === 0 ? t.list.empty : c.empty_filtered))

function statusText(status: ModelChannelStatus): string {
  if (status === 'active') return t.list.status_active
  if (status === 'error') return t.list.status_error
  return t.list.status_disabled
}

function statusTone(status: ModelChannelStatus): CatalogTone {
  if (status === 'active') return 'ok'
  if (status === 'error') return 'err'
  return 'muted'
}

/** 描述槽：本模块没有 description 字段，按 §10-1 出合成句；异常行改出异常事实（不猜回落语义） */
function cardDesc(m: ModelChannelRow): string {
  if (m.status === 'error') {
    const reason = (m.last_error ?? '').trim()
    return reason === '' ? c.desc_error_unknown : c.desc_error.replace('{reason}', reason)
  }
  const timeout =
    typeof m.stream_idle_timeout_ms === 'number'
      ? c.timeout_ms.replace('{n}', String(m.stream_idle_timeout_ms))
      : c.timeout_platform
  const retries =
    typeof m.request_max_retries === 'number'
      ? c.retries_n.replace('{n}', String(m.request_max_retries))
      : c.retries_default
  return c.desc_synthesis
    .replace('{provider}', providerLabel(m.provider))
    .replace('{model}', m.model_name)
    .replace('{timeout}', timeout)
    .replace('{retries}', retries)
}

function cardTags(m: ModelChannelRow): CatalogTag[] {
  const out: CatalogTag[] = []
  if (m.is_default) out.push({ text: c.tag_default, tone: 'ink' })
  if (typeof m.used_by_agents === 'number') out.push({ text: c.tag_used.replace('{n}', String(m.used_by_agents)), tone: 'info' })
  if (m.status === 'error') out.push({ text: c.tag_test_failed, tone: 'err' })
  out.push({ text: m.has_key ? c.tag_key_on : c.tag_key_off, tone: m.has_key ? 'ok' : 'err' })
  return out
}

function latencyOf(m: ModelChannelRow): number | null {
  const v = m.last_test_latency_ms ?? testedLatency.value[m.id]
  return typeof v === 'number' ? v : null
}

function cardMeta(m: ModelChannelRow): string[] {
  if (!m.last_test_at) return [c.meta_never_tested]
  const out = [c.meta_test.replace('{time}', fmtDateTime(m.last_test_at))]
  const ms = latencyOf(m)
  if (ms !== null) out.push(c.meta_test_latency.replace('{n}', String(ms)))
  return out
}

/** 开关=启停（即时动作）；error 行仍显示为开（系统回写态，不是管理员停用） */
function cardSwitchOn(m: ModelChannelRow): boolean {
  return m.status !== 'disabled'
}

function cardActions(m: ModelChannelRow): CatalogAction[] {
  return [{ key: 'test', label: testingId.value === m.id ? t.list.op_testing : t.list.op_test, disabled: testingId.value !== null }]
}

function cardMenu(m: ModelChannelRow): RowMenuItem[] {
  return [
    { key: 'edit', label: t.list.op_edit },
    { key: 'set_default', label: t.list.op_set_default, disabled: m.is_default },
    { key: 'delete', label: t.list.op_delete, danger: true },
  ]
}

/**
 * 改默认前的确认文案：必须把「当前默认通道是谁」按真实行数据回显出来
 * （仓库红线：不拿占位串糊确认条）；库里确实没有默认行时改出无原值口径。
 */
function setDefaultConfirmText(m: ModelChannelRow): string {
  const current = items.value.find((x) => x.is_default && x.id !== m.id)
  if (current === undefined) return c.set_default_confirm_none.replace('{new}', m.name)
  return c.set_default_confirm.replace('{old}', current.name).replace('{new}', m.name)
}

onMounted(() => {
  // 加载失败由 loadErrorCode 驱动错误面板（含 40301 越权直达），无需 toast
  void fetchList()
})
</script>

<template>
  <CatalogShell
    :title="t.list.title"
    :desc="t.list.subtitle"
    :meta="meta"
    :search-placeholder="c.search_placeholder"
    :tabs="tabs"
    :tab-counts="tabCounts"
    :filter-label="c.filter_label"
    :filter-options="filterOptions"
    :sort-options="sortDefs.map((s) => ({ value: s.key, label: s.label }))"
    :loading="loading"
    :loading-text="t.common.loading"
    :error-text="loadErrorCode !== null ? channelErrorText(loadErrorCode) : ''"
    :retry-text="t.common.retry"
    :empty="paged.length === 0"
    :empty-text="emptyText"
    :total="total"
    :sizes="sizes"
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

    <template #cards>
      <CatalogCard
        v-for="m in paged"
        :key="m.id"
        :name="m.name"
        :sub="c.sub_code_model.replace('{code}', m.code).replace('{model}', m.model_name)"
        :desc="cardDesc(m)"
        :icon-path="CAT_ICON.model"
        :icon-class="CAT_ICON_CLASS.model"
        :tags="cardTags(m)"
        :meta="cardMeta(m)"
        :status="statusText(m.status)"
        :status-tone="statusTone(m.status)"
        :switch-on="cardSwitchOn(m)"
        :switch-title="m.status === 'disabled' ? t.list.op_enable : t.list.op_disable"
        :actions="cardActions(m)"
        :menu="cardMenu(m)"
        :detail-label="catalogTexts.detail"
        @open="openDetail(m)"
        @toggle="onToggleStatus(m)"
        @action="(k: string) => onCardAction(k, m)"
        @menu="(k: string) => onCardMenu(k, m)"
      >
        <template v-if="confirming?.id === m.id" #foot>
          <div class="cat-confirm mt-1" @click.stop>
            <span class="flex-1">
              {{ confirming.action === 'delete' ? t.list.delete_confirm_text : setDefaultConfirmText(m) }}
            </span>
            <button
              v-if="confirming.action === 'delete'"
              type="button"
              class="rounded-control bg-[#c0342b] px-3 py-1 text-[12px] font-medium text-white disabled:opacity-60"
              :disabled="deleting"
              @click="confirmDelete(m)"
            >
              {{ t.list.delete_confirm_yes }}
            </button>
            <button
              v-else
              type="button"
              class="rounded-control bg-[#12805c] px-3 py-1 text-[12px] font-medium text-white disabled:opacity-60"
              :disabled="settingDefault"
              @click="onSetDefault(m)"
            >
              {{ c.set_default_confirm_yes }}
            </button>
            <button
              type="button"
              class="rounded-control border border-line bg-white px-3 py-1 text-[12px] text-ink-secondary hover:bg-sidebar"
              @click="confirming = null"
            >
              {{ t.common.cancel }}
            </button>
          </div>
        </template>
      </CatalogCard>
    </template>

    <!-- 表格视图：Base URL 列按设计稿 §10-1 移除（凭据只在详情出摘要），其余列一列不减 -->
    <template #table>
      <table class="tbl w-full border-collapse text-[13px]">
        <thead>
          <tr class="bg-sidebar text-left text-[12px] text-ink-secondary">
            <th class="px-4 py-2.5 font-medium">{{ t.list.col_name }}</th>
            <th class="w-32 px-4 py-2.5 font-medium">{{ t.list.col_code }}</th>
            <th class="w-28 px-4 py-2.5 font-medium">{{ t.list.col_provider }}</th>
            <th class="w-32 px-4 py-2.5 font-medium">{{ t.list.col_model }}</th>
            <th class="w-16 px-4 py-2.5 font-medium">{{ t.list.col_default }}</th>
            <th class="w-24 px-4 py-2.5 font-medium">{{ t.list.col_status }}</th>
            <th class="w-40 px-4 py-2.5 font-medium">{{ t.list.col_last_test }}</th>
            <th class="w-64 px-4 py-2.5 font-medium">{{ t.list.col_actions }}</th>
          </tr>
        </thead>
        <tbody>
          <template v-for="m in paged" :key="m.id">
            <tr class="border-t border-line">
              <td class="px-4 py-2.5">
                <button type="button" class="font-medium text-ink hover:text-primary" @click="openDetail(m)">
                  {{ m.name }}
                </button>
              </td>
              <td class="px-4 py-2.5 font-mono text-[12px] text-ink-secondary">{{ m.code }}</td>
              <td class="px-4 py-2.5 text-[12px] text-ink-secondary">{{ providerLabel(m.provider) }}</td>
              <td class="px-4 py-2.5 font-mono text-[12px] text-ink-secondary">{{ m.model_name }}</td>
              <td class="px-4 py-2.5">
                <span
                  v-if="m.is_default"
                  class="rounded-full bg-[#eff4ff] px-2 py-0.5 text-[11px] font-medium text-primary"
                >
                  {{ t.list.default_badge }}
                </span>
              </td>
              <td class="px-4 py-2.5">
                <ChannelStatusBadge :status="m.status" />
                <div v-if="m.status === 'error' && m.last_error" class="mt-1 max-w-[140px] text-[11px] text-[#c0342b]">
                  {{ m.last_error }}
                </div>
              </td>
              <td class="px-4 py-2.5 text-[12px] text-ink-secondary">
                {{ m.last_test_at ? fmtDateTime(m.last_test_at) : t.common.never }}
              </td>
              <td class="px-4 py-2.5">
                <div class="flex flex-wrap items-center gap-1">
                  <button
                    type="button"
                    class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary"
                    @click="openDetail(m)"
                  >
                    {{ catalogTexts.detail }}
                  </button>
                  <button
                    type="button"
                    class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary"
                    @click="openEdit(m)"
                  >
                    {{ t.list.op_edit }}
                  </button>
                  <button
                    type="button"
                    class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary disabled:opacity-60"
                    :disabled="testingId !== null"
                    @click="onTest(m)"
                  >
                    {{ testingId === m.id ? t.list.op_testing : t.list.op_test }}
                  </button>
                  <span class="inline-flex" @click.stop>
                    <RowMenu :items="cardMenu(m)" @select="(k: string) => onCardMenu(k, m)" />
                  </span>
                  <button
                    type="button"
                    class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary"
                    @click="onToggleStatus(m)"
                  >
                    {{ m.status === 'disabled' ? t.list.op_enable : t.list.op_disable }}
                  </button>
                </div>
              </td>
            </tr>
            <!-- 改默认 / 删除二次确认（原值真实回显，不走 window.confirm） -->
            <tr v-if="confirming?.id === m.id" class="border-t border-line">
              <td colspan="8" class="px-4 py-2">
                <div class="cat-confirm">
                  <span class="flex-1">
                    {{ confirming.action === 'delete' ? t.list.delete_confirm_text : setDefaultConfirmText(m) }}
                  </span>
                  <button
                    v-if="confirming.action === 'delete'"
                    type="button"
                    class="rounded-control bg-[#c0342b] px-3 py-1 text-[12px] font-medium text-white disabled:opacity-60"
                    :disabled="deleting"
                    @click="confirmDelete(m)"
                  >
                    {{ t.list.delete_confirm_yes }}
                  </button>
                  <button
                    v-else
                    type="button"
                    class="rounded-control bg-[#12805c] px-3 py-1 text-[12px] font-medium text-white disabled:opacity-60"
                    :disabled="settingDefault"
                    @click="onSetDefault(m)"
                  >
                    {{ c.set_default_confirm_yes }}
                  </button>
                  <button
                    type="button"
                    class="rounded-control border border-line bg-white px-3 py-1 text-[12px] text-ink-secondary hover:bg-sidebar"
                    @click="confirming = null"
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

  <!-- 新建/编辑抽屉（字段与校验一字未改） -->
  <ChannelFormDrawer v-if="drawerOpen" :channel="drawerChannel" @close="drawerOpen = false" @saved="onSaved" />
</template>
