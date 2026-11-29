<script setup lang="ts">
/**
 * 用量统计页（迭代 5，/dev/logs 点亮；PRD 5.1 + 契约 7.2/D5-5）：
 * - 汇总 4 卡（总调用/总 Tokens 真实+估算/估算占比/失败率 ≥10% 红字）+ dim 切换（日/用户/模型/智能体）
 * - 近 7/30 天快捷 + 自定义起止（跨度 ≤90 天）+ 明细表（tokens 千分位、估算列浅色「估算」徽标、行内 CssBar）
 * - 分列铁律：真实与估算永不合并；按日维度附 tool_calls 列（P1）；说明行注明「按 UTC 日期聚合」
 * - 越权直达：首接口 40301 统一错误面板（与 DS 页同口径）；demo 菜单由服务端 catalog 过滤零特判
 * 全部文案来自 components/admin/texts.json（A2 铁律，JSON 白名单豁免）。
 */
import { computed, onMounted, ref } from 'vue'
import { getUsage } from '../api/admin'
import { ApiError } from '../api/http'
import { adminErrorText, adminTexts } from '../components/admin/adminShared'
import CssBar from '../components/admin/CssBar.vue'
import { fmtInt, fmtPercent } from '../utils/format'
import type { UsageDim, UsageOut } from '../types'
import PageHead from '../components/page/PageHead.vue'

const t = adminTexts

const dim = ref<UsageDim>('day')
const dateFrom = ref('')
const dateTo = ref('')
const data = ref<UsageOut | null>(null)
const loading = ref(false)
const loaded = ref(false)
const errorCode = ref<number | null>(null)

const DIMS: Array<{ key: UsageDim; label: string }> = [
  { key: 'day', label: t.usage.dim_day },
  { key: 'user', label: t.usage.dim_user },
  { key: 'model', label: t.usage.dim_model },
  { key: 'agent', label: t.usage.dim_agent },
  { key: 'channel', label: t.usage.dim_channel }, // 迭代 10 T23：通道维度（PRD §7.5b）
]

function isoDate(d: Date): string {
  return d.toISOString().slice(0, 10)
}

/** 快捷范围（闭区间，UTC 日界同口径） */
function setRange(days: number): void {
  const now = new Date()
  dateTo.value = isoDate(now)
  dateFrom.value = isoDate(new Date(now.getTime() - (days - 1) * 86400 * 1000))
}

async function fetchData(): Promise<void> {
  loading.value = true
  errorCode.value = null
  try {
    data.value = await getUsage({ dim: dim.value, from: dateFrom.value, to: dateTo.value })
    loaded.value = true
  } catch (e) {
    errorCode.value = e instanceof ApiError ? e.code : -1
  } finally {
    loading.value = false
  }
}

function onDimChange(next: UsageDim): void {
  if (dim.value === next) return
  dim.value = next
  void fetchData()
}

function onQuickRange(days: number): void {
  setRange(days)
  void fetchData()
}

const summary = computed(() => data.value?.summary ?? null)
const rows = computed(() => data.value?.rows ?? [])
const maxCalls = computed(() => rows.value.reduce((m, r) => Math.max(m, r.calls), 0))

/**
 * 按天柱状图数据（P24）：接口按 updated 倒序回，图要左→右走时间，故本地升序重排；
 * 超 60 根柱只画最近 60 天（更长的范围看下方明细表）。失败段叠在蓝色柱底部——
 * 失败是调用的子集，画成独立柱会虚增总量。
 */
const dayBars = computed(() => {
  if (maxCalls.value <= 0) return []
  const asc = [...rows.value].sort((a, b) => String(a.key).localeCompare(String(b.key)))
  return asc.slice(-60).map((row) => ({
    row,
    pct: Math.max(row.calls > 0 ? 2 : 0, Math.round((row.calls / maxCalls.value) * 100)),
    errPct: row.error_count > 0 ? Math.max(2, Math.round((row.error_count / maxCalls.value) * 100)) : 0,
  }))
})

const totalTokensReal = computed(() =>
  summary.value ? summary.value.tokens_in_real + summary.value.tokens_out_real : 0,
)
const totalTokensEst = computed(() =>
  summary.value ? summary.value.tokens_in_est + summary.value.tokens_out_est : 0,
)

const firstColLabel = computed(() => {
  switch (dim.value) {
    case 'user':
      return t.usage.col_user
    case 'model':
      return t.usage.col_model
    case 'agent':
      return t.usage.col_agent
    case 'channel':
      return t.usage.col_channel
    default:
      return t.usage.col_day
  }
})

/** 行首列展示文本：label 优先（用户=姓名（用户名）/智能体名），否则 key 原样 */
function rowLabel(key: string | number, label: string | null): string {
  return label ?? String(key)
}

onMounted(() => {
  setRange(7)
  void fetchData()
})
</script>

<template>
  <div class="flex flex-1 flex-col overflow-hidden bg-white">
    <!-- 顶栏：标题 + 说明行（PRD 5.1） -->
    <PageHead :title="t.usage.title" :desc="t.usage.subtitle" />

    <div class="min-h-0 flex-1 overflow-y-auto px-6 py-4">
      <div class="flex w-full flex-col gap-4">
        <!-- 首接口失败统一错误面板（40301 越权直达） -->
        <div
          v-if="errorCode !== null"
          class="flex flex-col items-center rounded-card border border-line bg-sidebar py-16"
        >
          <div class="text-body text-ink-secondary">{{ adminErrorText(errorCode) }}</div>
          <button
            type="button"
            class="mt-4 rounded-control border border-line bg-white px-5 py-2 text-[13px] text-ink-secondary transition-colors hover:border-primary hover:text-primary"
            @click="fetchData"
          >
            {{ t.common.retry }}
          </button>
        </div>

        <template v-else>
          <!-- 工具栏：dim 切换 + 时间范围 + 刷新 -->
          <div class="flex flex-wrap items-center gap-2">
            <div class="flex overflow-hidden rounded-control border border-line">
              <button
                v-for="d in DIMS"
                :key="d.key"
                type="button"
                class="px-3 py-1.5 text-[13px] transition-colors"
                :class="dim === d.key ? 'bg-primary text-white' : 'bg-white text-ink-secondary hover:bg-sidebar'"
                @click="onDimChange(d.key)"
              >
                {{ d.label }}
              </button>
            </div>
            <button
              type="button"
              class="rounded-control border border-line bg-white px-3 py-1.5 text-[13px] text-ink-secondary transition-colors hover:border-primary hover:text-primary"
              @click="onQuickRange(7)"
            >
              {{ t.usage.range_7d }}
            </button>
            <button
              type="button"
              class="rounded-control border border-line bg-white px-3 py-1.5 text-[13px] text-ink-secondary transition-colors hover:border-primary hover:text-primary"
              @click="onQuickRange(30)"
            >
              {{ t.usage.range_30d }}
            </button>
            <input
              v-model="dateFrom"
              type="date"
              class="rounded-control border border-line px-2 py-1.5 text-[13px] text-ink outline-none focus:border-primary"
              @change="fetchData"
            />
            <span class="text-[12px] text-ink-faint">{{ t.usage.range_to }}</span>
            <input
              v-model="dateTo"
              type="date"
              class="rounded-control border border-line px-2 py-1.5 text-[13px] text-ink outline-none focus:border-primary"
              @change="fetchData"
            />
            <button
              type="button"
              class="rounded-control border border-line bg-white px-3 py-1.5 text-[13px] text-ink-secondary transition-colors hover:border-primary hover:text-primary disabled:opacity-50"
              :disabled="loading"
              @click="fetchData"
            >
              {{ t.common.refresh }}
            </button>
            <span class="text-[11px] text-ink-faint">{{ t.usage.utc_note }}</span>
          </div>

          <!-- 首次加载 -->
          <div v-if="loading && !loaded" class="py-16 text-center text-body text-ink-faint">
            {{ t.common.loading }}
          </div>

          <template v-else-if="summary">
            <!-- 汇总 4 卡（分列铁律：真实/估算永不合并） -->
            <div class="grid grid-cols-2 gap-3 lg:grid-cols-4">
              <div class="rounded-card border border-line bg-white p-4">
                <div class="text-[12px] text-ink-faint">{{ t.usage.card_calls }}</div>
                <div class="mt-1 text-[22px] font-semibold text-ink">{{ fmtInt(summary.calls) }}</div>
              </div>
              <div class="rounded-card border border-line bg-white p-4">
                <div class="text-[12px] text-ink-faint">{{ t.usage.card_tokens }}</div>
                <div class="mt-1 text-[15px] font-semibold text-ink">
                  {{ t.usage.card_tokens_real }} {{ fmtInt(totalTokensReal) }}
                </div>
                <div class="mt-0.5 text-[13px] text-ink-secondary">
                  {{ t.usage.card_tokens_est }} {{ fmtInt(totalTokensEst) }}
                  <span class="ml-1 rounded-full bg-muted px-1.5 py-0.5 text-[10px] text-ink-faint">
                    {{ t.usage.est_badge }}
                  </span>
                </div>
              </div>
              <div class="rounded-card border border-line bg-white p-4">
                <div class="text-[12px] text-ink-faint">{{ t.usage.card_est_ratio }}</div>
                <div class="mt-1 text-[22px] font-semibold text-ink">{{ fmtPercent(summary.est_ratio) }}</div>
              </div>
              <div class="rounded-card border border-line bg-white p-4">
                <div class="text-[12px] text-ink-faint">{{ t.usage.card_fail_rate }}</div>
                <div
                  class="mt-1 text-[22px] font-semibold"
                  :class="summary.fail_rate >= 0.1 ? 'text-[#c0342b]' : 'text-ink'"
                >
                  {{ fmtPercent(summary.fail_rate) }}
                </div>
                <div class="mt-0.5 text-[12px] text-ink-faint">
                  {{ fmtInt(summary.error_count) }}{{ t.usage.card_error_unit }}
                </div>
              </div>
            </div>

            <!-- 按天柱状图（第 13 期，设计稿 P24）：色板收敛为品牌蓝单色系，只有失败用
                 危险红；圆角 3px、柱间距 5px、无网格线。零图表库——高度按 max 折算的 div。 -->
            <div
              v-if="dim === 'day' && dayBars.length > 0"
              class="mb-4 rounded-card border border-line bg-white px-5 py-4"
            >
              <div class="mb-3 text-[13px] font-semibold text-ink">{{ t.usage.chart_title }}</div>
              <div class="flex h-[150px] items-end gap-[5px]">
                <div
                  v-for="b in dayBars"
                  :key="String(b.row.key)"
                  class="relative h-full min-w-0 flex-1"
                  :title="`${b.row.key} · ${fmtInt(b.row.calls)} 次 · 失败 ${fmtInt(b.row.error_count)}`"
                >
                  <div
                    class="absolute bottom-0 left-1/2 w-[70%] max-w-[46px] -translate-x-1/2 rounded-[3px] bg-[#157eec]"
                    :style="{ height: `${b.pct}%` }"
                  />
                  <div
                    v-if="b.errPct > 0"
                    class="absolute bottom-0 left-1/2 w-[70%] max-w-[46px] -translate-x-1/2 rounded-[3px] bg-[#c0342b]"
                    :style="{ height: `${b.errPct}%` }"
                  />
                </div>
              </div>
              <!-- 稀疏数据（≤14 天）补日期刻度，否则等分列宽会被读成「右侧空白」 -->
              <div v-if="dayBars.length <= 14" class="mt-1.5 flex gap-[5px]">
                <div
                  v-for="b in dayBars"
                  :key="`t-${String(b.row.key)}`"
                  class="min-w-0 flex-1 truncate text-center text-[10px] tabular-nums text-ink-faint"
                >
                  {{ String(b.row.key).slice(5) }}
                </div>
              </div>
              <div class="mt-3 flex items-center gap-4 text-[11.5px] text-ink-faint">
                <span class="flex items-center gap-1.5">
                  <span class="h-3 w-5 rounded-full bg-[#157eec]" />{{ t.usage.chart_ok }}
                </span>
                <span class="flex items-center gap-1.5">
                  <span class="h-3 w-5 rounded-full bg-[#c0342b]" />{{ t.usage.chart_fail }}
                </span>
                <span class="ml-auto">{{ dateFrom }} → {{ dateTo }}</span>
              </div>
            </div>

            <!-- 空态 -->
            <div v-if="rows.length === 0" class="py-16 text-center text-body text-ink-faint">
              {{ t.usage.empty }}
            </div>

            <!-- 明细表（行内 CSS 条形图：max 行=100%） -->
            <div v-else class="overflow-x-auto rounded-card border border-line">
              <table class="tbl w-full border-collapse text-[13px]">
                <thead>
                  <tr class="bg-sidebar text-left text-[12px] text-ink-secondary">
                    <th class="px-3 py-2 font-medium">{{ firstColLabel }}</th>
                    <th class="px-3 py-2 font-medium">{{ t.usage.col_calls }}</th>
                    <th v-if="dim === 'day'" class="px-3 py-2 font-medium">{{ t.usage.col_tool_calls }}</th>
                    <th class="px-3 py-2 font-medium">{{ t.usage.col_in_real }}</th>
                    <th class="px-3 py-2 font-medium">{{ t.usage.col_in_est }}</th>
                    <th class="px-3 py-2 font-medium">{{ t.usage.col_out_real }}</th>
                    <th class="px-3 py-2 font-medium">{{ t.usage.col_out_est }}</th>
                    <th class="px-3 py-2 font-medium">{{ t.usage.col_errors }}</th>
                    <th class="px-3 py-2 font-medium">{{ t.usage.col_fail_rate }}</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="row in rows" :key="String(row.key)" class="border-t border-line">
                    <td class="px-3 py-2 text-ink">{{ rowLabel(row.key, row.label) }}</td>
                    <td class="px-3 py-2">
                      <div class="flex items-center gap-2">
                        <span class="text-ink">{{ fmtInt(row.calls) }}</span>
                        <CssBar :value="row.calls" :max="maxCalls" />
                      </div>
                    </td>
                    <td v-if="dim === 'day'" class="px-3 py-2 text-ink-secondary">
                      {{ fmtInt(row.tool_calls ?? 0) }}
                    </td>
                    <td class="px-3 py-2 text-ink">{{ fmtInt(row.tokens_in_real) }}</td>
                    <td class="px-3 py-2 text-ink-secondary">
                      {{ fmtInt(row.tokens_in_est) }}
                      <span class="ml-1 rounded-full bg-muted px-1.5 py-0.5 text-[10px] text-ink-faint">
                        {{ t.usage.est_badge }}
                      </span>
                    </td>
                    <td class="px-3 py-2 text-ink">{{ fmtInt(row.tokens_out_real) }}</td>
                    <td class="px-3 py-2 text-ink-secondary">
                      {{ fmtInt(row.tokens_out_est) }}
                      <span class="ml-1 rounded-full bg-muted px-1.5 py-0.5 text-[10px] text-ink-faint">
                        {{ t.usage.est_badge }}
                      </span>
                    </td>
                    <td class="px-3 py-2 text-ink">{{ fmtInt(row.error_count) }}</td>
                    <td class="px-3 py-2" :class="row.fail_rate >= 0.1 ? 'font-medium text-[#c0342b]' : 'text-ink'">
                      {{ fmtPercent(row.fail_rate) }}
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </template>
        </template>
      </div>
    </div>
  </div>
</template>
