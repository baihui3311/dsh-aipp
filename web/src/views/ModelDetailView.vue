<script setup lang="ts">
/**
 * 模型通道整页详情（2026-10-16 能力目录改版，设计稿 §10-2 `/dev/models/:id`）。
 * 3 条也要有详情：本页是「凭据/参数/使用关系」唯一的落点——列表按改版口径已移除 Base URL 列，
 * 内网端点与密钥只在凭据分节出「是否已配置」摘要，明文一律不回显（要核对走编辑抽屉）。
 * 数据源：GET /model-channels 摘要行按 id 命中（服务端无单条端点，列表即全量，3 条量级零成本）。
 * 只读：写操作只有 hero 三件——编辑（唤起现有抽屉）、测试连通、设为默认（改前必出「当前默认是谁」的确认条）。
 * 文案全部来自 components/channel/texts.json。
 */
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ApiError } from '../api/http'
import { listModelChannels, setDefaultModelChannel, testModelChannel, updateModelChannel } from '../api/channel'
import CatalogDetail from '../components/catalog/CatalogDetail.vue'
import type { CatalogTag } from '../components/catalog/CatalogCard.vue'
import { CAT_ICON, CAT_ICON_CLASS } from '../components/catalog/catalogShared'
import ChannelFormDrawer from '../components/channel/ChannelFormDrawer.vue'
import { channelErrorText, channelTexts, channelToastText, providerLabel } from '../components/channel/channelShared'
import { useToast } from '../composables/useToast'
import { fmtDateTime } from '../utils/format'
import type { ModelChannelItem, ModelChannelStatus } from '../types'

/** 同 ModelChannelView：使用关系/延迟/时间戳为可选消费，缺字段即不渲染该行 */
type ModelChannelRow = ModelChannelItem & {
  used_by_agents?: number | null
  last_test_latency_ms?: number | null
  created_at?: string
  updated_at?: string
}

const route = useRoute()
const router = useRouter()
const toast = useToast()
const t = channelTexts
const d = t.detail
const c = t.catalog

const item = ref<ModelChannelRow | null>(null)
/** 全量摘要行（3 条量级）：改默认前要用它取「当前默认通道」的真实名称 */
const rows = ref<ModelChannelRow[]>([])
const loading = ref(true)
const errorText = ref('')
const tab = ref('overview')
const testing = ref(false)
const settingDefault = ref(false)
/** 改默认的确认条（内联，不走 window.confirm） */
const confirmingDefault = ref(false)
const drawerOpen = ref(false)

const tabs = [
  { key: 'overview', label: d.tab_overview },
  { key: 'params', label: d.tab_params },
  { key: 'credential', label: d.tab_credential },
  { key: 'users', label: d.tab_users },
]

async function fetchOne(): Promise<void> {
  loading.value = true
  errorText.value = ''
  try {
    const id = Number(route.params.id)
    const list = (await listModelChannels()) as ModelChannelRow[]
    rows.value = list
    item.value = list.find((r) => r.id === id) ?? null
    if (item.value === null) errorText.value = d.not_found
  } catch (e) {
    item.value = null
    errorText.value = e instanceof ApiError ? channelErrorText(e.code) : d.not_found
  } finally {
    loading.value = false
  }
}

function statusText(status: ModelChannelStatus): string {
  if (status === 'active') return t.list.status_active
  if (status === 'error') return t.list.status_error
  return t.list.status_disabled
}

const statusTags = computed<CatalogTag[]>(() => {
  const m = item.value
  if (!m) return []
  const out: CatalogTag[] = [
    { text: statusText(m.status), tone: m.status === 'active' ? 'ok' : m.status === 'error' ? 'err' : 'muted' },
  ]
  if (m.is_default) out.push({ text: d.is_default, tone: 'ink' })
  return out
})

/** hero 一行元信息：编码 · Provider · 模型名 · 最近测试 · 使用关系 */
const subtitle = computed(() => {
  const m = item.value
  if (!m) return ''
  const parts = [m.code, providerLabel(m.provider), m.model_name]
  parts.push(
    m.last_test_at
      ? d.hero_test.replace('{time}', fmtDateTime(m.last_test_at))
      : d.hero_never,
  )
  if (typeof m.used_by_agents === 'number') parts.push(d.hero_used.replace('{n}', String(m.used_by_agents)))
  return parts.join(' · ')
})

/** 概览摘要：与卡面同一合成口径（本模块无 description 字段） */
const summary = computed(() => {
  const m = item.value
  if (!m) return ''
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
})

const timeoutText = computed(() => {
  const v = item.value?.stream_idle_timeout_ms
  return typeof v === 'number' ? c.timeout_ms.replace('{n}', String(v)) : d.param_timeout_value_platform
})

const retriesText = computed(() => {
  const v = item.value?.request_max_retries
  return typeof v === 'number' ? d.param_n.replace('{n}', String(v)) : d.param_retries_value_default
})

const lastTestText = computed(() => {
  const m = item.value
  if (!m || !m.last_test_at) return d.hero_never
  const ms = typeof m.last_test_latency_ms === 'number' ? ` · ${c.meta_test_latency.replace('{n}', String(m.last_test_latency_ms))}` : ''
  return `${fmtDateTime(m.last_test_at)}${ms}`
})

const createdUpdated = computed(() => {
  const m = item.value
  if (!m) return ''
  const a = m.created_at ? fmtDateTime(m.created_at) : '—'
  const b = m.updated_at ? fmtDateTime(m.updated_at) : '—'
  return `${a} / ${b}`
})

/**
 * 改默认前的确认文案：必须回显「当前默认通道是谁」的真实行数据
 * （仓库红线：不拿占位串糊确认条）；库里确实没有默认行时改出无原值口径。
 */
const defaultConfirmText = computed(() => {
  const m = item.value
  if (!m) return ''
  const current = rows.value.find((x) => x.is_default && x.id !== m.id)
  if (current === undefined) return c.set_default_confirm_none.replace('{new}', m.name)
  return c.set_default_confirm.replace('{old}', current.name).replace('{new}', m.name)
})

async function onTest(): Promise<void> {
  const m = item.value
  if (!m || testing.value) return
  testing.value = true
  try {
    const res = await testModelChannel(m.id)
    if (res.ok) {
      toast.show(`${t.list.test_success_prefix}${res.latency_ms ?? 0}${t.list.test_success_suffix}`, 'success')
    } else {
      toast.show(`${t.list.test_fail_prefix}${res.reason ?? ''}`, 'error')
    }
    void fetchOne()
  } catch (e) {
    toast.show(channelToastText(e), 'error')
  } finally {
    testing.value = false
  }
}

async function confirmSetDefault(): Promise<void> {
  const m = item.value
  if (!m || settingDefault.value) return
  settingDefault.value = true
  try {
    await setDefaultModelChannel(m.id)
    confirmingDefault.value = false
    toast.show(t.list.set_default_success, 'success')
    void fetchOne()
  } catch (e) {
    toast.show(channelToastText(e), 'error')
  } finally {
    settingDefault.value = false
  }
}

/** 启停（与卡面开关同一动作、同一即时语义：停用即不再被选中，不需要二次确认） */
async function onToggleStatus(): Promise<void> {
  const m = item.value
  if (!m) return
  const next = m.status === 'disabled' ? 'active' : 'disabled'
  try {
    await updateModelChannel(m.id, { status: next })
    toast.show(next === 'disabled' ? t.list.disable_success : t.list.enable_success, 'success')
    void fetchOne()
  } catch (e) {
    toast.show(channelToastText(e), 'error')
  }
}

function back(): void {
  void router.push('/dev/models')
}

onMounted(fetchOne)
</script>

<template>
  <CatalogDetail
    :title="item?.name ?? '—'"
    :subtitle="subtitle"
    :status-tags="statusTags"
    :icon-path="CAT_ICON.model"
    :icon-class="CAT_ICON_CLASS.model"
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
        <button type="button" class="cat-btn cat-btn--dark" @click="drawerOpen = true">
          {{ t.list.op_edit }}
        </button>
        <button type="button" class="cat-btn disabled:opacity-60" :disabled="testing" @click="onTest">
          {{ testing ? t.list.op_testing : t.list.op_test }}
        </button>
        <button
          v-if="!item.is_default"
          type="button"
          class="cat-btn disabled:opacity-60"
          :disabled="settingDefault"
          @click="confirmingDefault = true"
        >
          {{ d.op_use_default }}
        </button>
        <button type="button" class="cat-btn" @click="onToggleStatus">
          {{ item.status === 'disabled' ? t.list.op_enable : t.list.op_disable }}
        </button>
      </template>
    </template>

    <template #content>
      <!-- 改默认确认条：置顶，任何页签都能看到 -->
      <div v-if="confirmingDefault && item" class="cat-confirm mb-3">
        <span class="flex-1">{{ defaultConfirmText }}</span>
        <button
          type="button"
          class="rounded-control bg-[#12805c] px-3 py-1 text-[12px] font-medium text-white disabled:opacity-60"
          :disabled="settingDefault"
          @click="confirmSetDefault"
        >
          {{ c.set_default_confirm_yes }}
        </button>
        <button
          type="button"
          class="rounded-control border border-line bg-white px-3 py-1 text-[12px] text-ink-secondary hover:bg-sidebar"
          @click="confirmingDefault = false"
        >
          {{ t.common.cancel }}
        </button>
      </div>

      <template v-if="item">
        <div v-if="tab === 'overview'" class="cat-sec">
          <div class="cat-sec__h">{{ d.sec_desc }}</div>
          <div class="cat-sec__b">{{ summary }}</div>
        </div>

        <div v-if="tab === 'overview' && item.status === 'error'" class="cat-sec">
          <div class="cat-sec__h">{{ d.sec_error }}</div>
          <div class="cat-sec__b text-[#c0342b]">{{ item.last_error || d.error_none }}</div>
        </div>

        <div v-if="tab === 'params'" class="cat-sec">
          <div class="cat-sec__h">
            {{ d.sec_params }}<span>{{ d.sec_params_hint }}</span>
          </div>
          <div class="cat-sec__b">
            <table class="tbl w-full border-collapse text-[13px]">
              <thead>
                <tr class="text-left text-[12px] text-ink-faint">
                  <th class="py-1 font-medium">{{ d.param_col_name }}</th>
                  <th class="py-1 font-medium">{{ d.param_col_value }}</th>
                </tr>
              </thead>
              <tbody>
                <tr class="border-t border-line">
                  <td class="py-1.5 text-ink">{{ d.param_timeout }}</td>
                  <td class="py-1.5 font-mono text-[12px]">{{ timeoutText }}</td>
                </tr>
                <tr class="border-t border-line">
                  <td class="py-1.5 text-ink">{{ d.param_retries }}</td>
                  <td class="py-1.5 font-mono text-[12px]">{{ retriesText }}</td>
                </tr>
                <tr class="border-t border-line">
                  <td class="py-1.5 text-ink">{{ d.param_default }}</td>
                  <td class="py-1.5">{{ item.is_default ? d.yes : d.no }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>

        <div v-if="tab === 'credential'" class="cat-sec">
          <div class="cat-sec__h">
            {{ d.sec_credential }}<span>{{ d.sec_access_hint }}</span>
          </div>
          <div class="cat-sec__b">
            <ul class="flex flex-col gap-1.5 text-[12.5px]">
              <li>
                {{ d.kv_base_url }}：<span class="text-ink-secondary">{{ d.base_configured }}</span>
              </li>
              <li>
                {{ d.kv_key }}：
                <span :class="item.has_key ? 'text-[#12805c]' : 'text-[#c0342b]'">
                  {{ item.has_key ? d.key_on : d.key_off }}
                </span>
              </li>
            </ul>
            <p class="mt-2 text-[12px] leading-relaxed text-ink-faint">{{ d.credential_hint }}</p>
            <p class="mt-1 text-[12px] leading-relaxed text-ink-faint">{{ d.key_edit_note }}</p>
          </div>
        </div>

        <div v-if="tab === 'users'" class="cat-sec">
          <div class="cat-sec__h">
            {{ d.sec_users }}
            <span v-if="typeof item.used_by_agents === 'number'">{{ item.used_by_agents }}</span>
          </div>
          <div class="cat-sec__b">
            <p v-if="typeof item.used_by_agents === 'number' && item.used_by_agents > 0">
              {{ d.hero_used.replace('{n}', String(item.used_by_agents)) }}
            </p>
            <p v-else-if="typeof item.used_by_agents === 'number'" class="text-ink-faint">{{ d.users_none }}</p>
            <p v-else class="text-ink-faint">{{ d.users_unknown }}</p>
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
          <div class="cat-kv__k">{{ d.kv_provider }}</div>
          <div class="cat-kv__v">{{ providerLabel(item.provider) }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_model }}</div>
          <div class="cat-kv__v font-mono text-[12px]">{{ item.model_name }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_status }}</div>
          <div class="cat-kv__v">{{ statusTags.map((x) => x.text).join(' · ') }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_last_test }}</div>
          <div class="cat-kv__v text-[12px]">{{ lastTestText }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_created }}</div>
          <div class="cat-kv__v text-[12px]">{{ createdUpdated }}</div>
        </div>
      </div>
    </template>
  </CatalogDetail>

  <!-- 编辑抽屉：字段与校验一字未改（密钥仍零回显）；item 为空时不渲染，防落成新建态 -->
  <ChannelFormDrawer v-if="drawerOpen && item" :channel="item" @close="drawerOpen = false" @saved="fetchOne" />
</template>
