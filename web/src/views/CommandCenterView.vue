<script setup lang="ts">
/**
 * 命令中心页（迭代 10，R10-07；PRD §7.3；契约 §7.5 全挂 command:confirm，T20 实装）。
 * 2026-10-16 能力目录改版（设计稿 §11-1）：CatalogShell 标准目录页——
 * 页级两页签（命令流水 / 确认策略）走 #head-tabs；流水默认卡片墙 + 表格可切；
 * 新增搜索 / 状态页签 / 场景筛选 / 排序 / TablePager（现网只有状态下拉+场景输入+20/页翻页）；
 * 整页只读详情见 CommandDetailView。
 * 只读口径不变（D10-17）：confirm_token 一次性票据仅在对话确认卡片内下发，本页不提供确认/取消。
 * 原能力一项不减：状态/场景过滤、分页、详情（改为整页路由，参数+影响预览+执行结果+审计链全量搬入）、
 * 策略只读列表 + 删除（window.confirm → 统一内联确认条，§1 定稿）、首接口 40301 错误面板、限流重试。
 * 取数口径：GET /commands 一次拉满服务端上限 size=100 后由 useCatalog 客户端过滤分页
 * （外壳统一状态机要求全量在前端；开发态命令量级远小于 100，超出时以最新 100 条为准）。
 * 文案全部来自 components/command/texts.json（JSON 豁免硬编码扫描同 skill 先例）。
 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ApiError } from '../api/http'
import { deletePolicyRule, listCommands, listPolicyRules } from '../api/command'
import CatalogCard, { type CatalogTag } from '../components/catalog/CatalogCard.vue'
import CatalogShell from '../components/catalog/CatalogShell.vue'
import { CAT_ICON, CAT_ICON_CLASS, catalogTexts } from '../components/catalog/catalogShared'
import { useCatalog, byDateDesc, byNameAsc, type CatalogOptionDef } from '../composables/useCatalog'
import { useToast } from '../composables/useToast'
import { fmtDateTime } from '../utils/format'
import { commandErrorText, commandTexts } from '../components/command/commandShared'
import type { CommandItem, CommandPolicyRule, CommandStatus } from '../types'

const t = commandTexts
const c = t.catalog
const toast = useToast()
const router = useRouter()

/** 页级页签：命令流水 / 确认策略（§11-1 把策略从「叠在列表下方」提为独立页签） */
const headTab = ref<'flow' | 'policy'>('flow')

/** 服务端 size 上限 100（app/api/v1/commands.py），一次拉满后全部客户端派生 */
const FETCH_SIZE = 100

const items = ref<CommandItem[]>([])
/** 服务端总行数（用于识别 size=100 截断，前端过滤分页不能假装被截掉的部分不存在） */
const serverTotal = ref(0)
const loaded = ref(false)
const loading = ref(false)
const loadErrorCode = ref<number | null>(null)

// ---------- 确认策略：随首屏一并拉取；拉取失败静默隐藏页签（列表为准） ----------
const policyItems = ref<CommandPolicyRule[]>([])
const policyLoaded = ref(false)
/** 删除策略的内联确认条目标 id（替代 window.confirm） */
const confirmingRuleId = ref<number | null>(null)
const deletingRuleId = ref<number | null>(null)

async function fetchPolicy(): Promise<void> {
  try {
    const res = await listPolicyRules({ page: 1, size: 50 })
    policyItems.value = res.items
    policyLoaded.value = true
  } catch {
    policyLoaded.value = false
  }
}

async function onDeleteRule(rule: CommandPolicyRule): Promise<void> {
  if (deletingRuleId.value !== null) return
  deletingRuleId.value = rule.id
  try {
    await deletePolicyRule(rule.id)
    confirmingRuleId.value = null
    await fetchPolicy()
  } catch {
    toast.show(t.policy.delete_failed, 'error')
  } finally {
    deletingRuleId.value = null
  }
}

function scopeText(rule: CommandPolicyRule): string {
  return rule.scope === 'global'
    ? t.policy.scope_global
    : `${t.policy.scope_session} #${rule.session_id ?? '—'}`
}

function matchText(rule: CommandPolicyRule): string {
  const wildcard = t.policy.match_wildcard
  return `${rule.action === '*' ? wildcard : rule.action} · ${rule.table_name === '*' ? wildcard : rule.table_name}`
}

function decisionText(rule: CommandPolicyRule): string {
  return t.policy[`decision_${rule.decision}` as keyof typeof t.policy] as string
}

function decisionClass(rule: CommandPolicyRule): string {
  switch (rule.decision) {
    case 'allow':
      return 'bg-[#ecfdf3] text-[#12805c]'
    case 'forbidden':
      return 'bg-[#fff1f0] text-[#c0342b]'
    default:
      return 'bg-[#eff4ff] text-[#175cd3]'
  }
}

function sourceText(rule: CommandPolicyRule): string {
  return t.policy[`source_${rule.source}` as keyof typeof t.policy] as string
}

async function fetchList(): Promise<void> {
  loading.value = true
  try {
    const res = await listCommands({ page: 1, size: FETCH_SIZE })
    items.value = res.items
    serverTotal.value = res.total
    loaded.value = true
    loadErrorCode.value = null
  } catch (e) {
    loadErrorCode.value = e instanceof ApiError ? e.code : -1
  } finally {
    loading.value = false
  }
}

function statusText(status: CommandStatus): string {
  return t.status[status]
}

function statusTone(status: CommandStatus): CatalogTag['tone'] {
  switch (status) {
    case 'executed':
      return 'ok'
    case 'draft':
      return 'warn'
    case 'failed':
      return 'err'
    case 'confirmed':
      return 'info'
    default:
      return 'muted'
  }
}

function statusBadgeClass(status: CommandStatus): string {
  switch (status) {
    case 'draft':
      return 'bg-[#fffaeb] text-[#b25e09]'
    case 'confirmed':
      return 'bg-[#eff4ff] text-[#175cd3]'
    case 'executed':
      return 'bg-[#ecfdf3] text-[#12805c]'
    case 'failed':
      return 'bg-[#fff1f0] text-[#c0342b]'
    default:
      return 'bg-muted text-ink-faint'
  }
}

/** 发起人/确认人：接口只回 user_id，列表按设计稿仍显 ID（详情同口径，见 CommandDetailView 注释） */
function userLabel(id: number | null): string {
  return id === null ? t.common.none : `#${id}`
}

// ---------- 目录外壳状态 ----------
const { keyword, tab, filter, sort, view, page, size, paged, total, tabCounts, sortDefs, tabs } = useCatalog<CommandItem>(
  items,
  {
    text: (row) => `${row.command_id} ${row.scene_code} ${userLabel(row.created_by)} ${userLabel(row.confirm_by)} ${statusText(row.status)}`,
    tabs: [
      { key: '', label: c.tab_all },
      { key: 'draft', label: t.status.draft },
      { key: 'confirmed', label: t.status.confirmed },
      { key: 'executed', label: t.status.executed },
      { key: 'failed', label: t.status.failed },
      { key: 'cancelled', label: t.status.cancelled },
    ],
    tabOf: (row) => row.status,
    filterOf: (row) => row.scene_code,
    sorts: [
      { key: 'created', label: c.sort_created, cmp: byDateDesc((row) => row.created_at) },
      { key: 'scene', label: c.sort_scene, cmp: byNameAsc((row) => row.scene_code) },
    ],
    defaultSort: 'created',
    defaultView: 'card',
    storageKey: 'commands',
  },
)

const filterOptions = computed<CatalogOptionDef[]>(() => {
  const scenes = [...new Set(items.value.map((row) => row.scene_code))].sort((a, b) => a.localeCompare(b, 'zh-Hans-CN'))
  return [{ value: '', label: c.filter_scene_all }, ...scenes.map((s) => ({ value: s, label: `${s}` }))]
})

const meta = computed(() => {
  if (!loaded.value) return ''
  const draft = items.value.filter((row) => row.status === 'draft').length
  return c.meta_count.replace('{draft}', String(draft)).replace('{total}', String(items.value.length))
})

/** 策略页签没有卡片渲染器：借用外壳列表区但强制表格，并收起流水工具条与分页 */
const shellView = computed({
  get: () => (headTab.value === 'policy' ? 'table' : view.value),
  set: (v: 'card' | 'table') => {
    view.value = v
  },
})
const shellTotal = computed(() => (headTab.value === 'policy' ? 0 : total.value))
/** 服务端单页 100 上限截断时明说，别让前端的过滤分页把缺口藏起来 */
const cappedText = computed(() =>
  serverTotal.value > items.value.length
    ? c.capped.replace('{loaded}', String(items.value.length)).replace('{total}', String(serverTotal.value))
    : '',
)
const shellEmpty = computed(() => headTab.value === 'flow' && paged.value.length === 0)
const emptyText = computed(() => (items.value.length === 0 ? t.list.empty : c.empty_filtered))

function cardTags(row: CommandItem): CatalogTag[] {
  return [{ text: statusText(row.status), tone: statusTone(row.status) }]
}

function cardMeta(row: CommandItem): string[] {
  return [
    c.meta_users.replace('{from}', userLabel(row.created_by)).replace('{to}', userLabel(row.confirm_by)),
    fmtDateTime(row.created_at),
  ]
}

function openDetail(row: CommandItem): void {
  void router.push(`/dev/commands/${row.id}`)
}

onMounted(() => {
  // 加载失败由 loadErrorCode 驱动错误面板（含 40301 越权直达），无需 toast
  void fetchList()
  void fetchPolicy()
})
</script>

<template>
  <CatalogShell
    :title="t.list.title"
    :desc="t.list.subtitle"
    :meta="meta"
    :search-placeholder="headTab === 'flow' ? c.search_placeholder : ''"
    :tabs="headTab === 'flow' ? tabs : []"
    :tab-counts="headTab === 'flow' ? tabCounts : undefined"
    :filter-options="headTab === 'flow' ? filterOptions : undefined"
    :filter-label="c.filter_scene_all"
    :sort-options="headTab === 'flow' ? sortDefs.map((s) => ({ value: s.key, label: s.label })) : undefined"
    :view-switch="headTab === 'flow'"
    :loading="loading"
    :loading-text="t.common.loading"
    :error-text="loadErrorCode !== null ? commandErrorText(loadErrorCode) : ''"
    :retry-text="t.common.retry"
    :empty="shellEmpty"
    :empty-text="emptyText"
    :total="shellTotal"
    :capped-text="cappedText"
    v-model:keyword="keyword"
    v-model:tab="tab"
    v-model:filter="filter"
    v-model:sort="sort"
    v-model:view="shellView"
    v-model:page="page"
    v-model:size="size"
    @retry="fetchList"
  >
    <!-- 页级页签（§11-1：策略从「叠在列表下方」改为独立页签，走 PageHead tabs 行） -->
    <template #head-tabs>
      <button
        type="button"
        class="rounded-control px-3 py-1.5 text-[13px] transition-colors"
        :class="headTab === 'flow' ? 'bg-sidebar font-medium text-primary' : 'text-ink-secondary hover:bg-sidebar'"
        @click="headTab = 'flow'"
      >
        {{ c.head_tab_flow }} {{ items.length }}
      </button>
      <button
        v-if="policyLoaded"
        type="button"
        class="rounded-control px-3 py-1.5 text-[13px] transition-colors"
        :class="headTab === 'policy' ? 'bg-sidebar font-medium text-primary' : 'text-ink-secondary hover:bg-sidebar'"
        @click="headTab = 'policy'"
      >
        {{ c.head_tab_policy }} {{ policyItems.length }}
      </button>
    </template>

    <!-- 命令流水卡片：名称=场景 / 副行=命令ID / 描述=载荷不外露说明 / 标签=状态 / meta=发起人→确认人 · 创建时间 -->
    <template #cards>
      <CatalogCard
        v-for="row in paged"
        :key="row.id"
        :name="row.scene_code"
        :sub="row.command_id"
        :desc="c.desc_payload"
        :icon-path="CAT_ICON.command"
        :icon-class="CAT_ICON_CLASS.command"
        :tags="cardTags(row)"
        :meta="cardMeta(row)"
        :status="statusText(row.status)"
        :status-tone="statusTone(row.status)"
        :actions="[{ key: 'detail', label: t.list.op_detail }]"
        :detail-label="catalogTexts.detail"
        @open="openDetail(row)"
        @action="openDetail(row)"
      />
    </template>

    <template #table>
      <!-- 流水表格：改版前七列一列不减（详情改整页路由） -->
      <table v-if="headTab === 'flow'" class="tbl w-full border-collapse text-[13px]">
        <thead>
          <tr class="bg-sidebar text-left text-[12px] text-ink-secondary">
            <th class="px-4 py-2.5 font-medium">{{ t.list.col_command_id }}</th>
            <th class="px-4 py-2.5 font-medium">{{ t.list.col_scene }}</th>
            <th class="w-24 px-4 py-2.5 font-medium">{{ t.list.col_status }}</th>
            <th class="w-20 px-4 py-2.5 font-medium">{{ t.list.col_creator }}</th>
            <th class="w-20 px-4 py-2.5 font-medium">{{ t.list.col_confirmer }}</th>
            <th class="w-44 px-4 py-2.5 font-medium">{{ t.list.col_created }}</th>
            <th class="w-20 px-4 py-2.5 font-medium">{{ t.list.col_actions }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in paged" :key="row.id" class="border-t border-line">
            <td class="px-4 py-2.5">
              <button type="button" class="font-mono text-[12px] text-ink hover:text-primary" @click="openDetail(row)">
                {{ row.command_id }}
              </button>
            </td>
            <td class="px-4 py-2.5 font-mono text-[12px] text-ink-secondary">{{ row.scene_code }}</td>
            <td class="px-4 py-2.5">
              <span class="rounded-full px-2 py-0.5 text-[11px] font-medium" :class="statusBadgeClass(row.status)">
                {{ statusText(row.status) }}
              </span>
            </td>
            <td class="px-4 py-2.5 text-ink-secondary">{{ userLabel(row.created_by) }}</td>
            <td class="px-4 py-2.5 text-ink-secondary">{{ userLabel(row.confirm_by) }}</td>
            <td class="px-4 py-2.5 text-ink-secondary">{{ fmtDateTime(row.created_at) }}</td>
            <td class="px-4 py-2.5">
              <button
                type="button"
                class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary"
                @click="openDetail(row)"
              >
                {{ t.list.op_detail }}
              </button>
            </td>
          </tr>
        </tbody>
      </table>

      <!-- 确认策略页签：独立表格 + 删除内联确认条（原 window.confirm，§1 定稿要求消灭） -->
      <div v-else class="flex flex-col gap-3 p-4">
        <div>
          <div class="text-[13px] font-medium text-ink">{{ t.policy.section_title }}</div>
          <div class="mt-0.5 text-[11.5px] text-ink-faint">{{ t.policy.subtitle }}</div>
        </div>
        <div v-if="policyItems.length === 0" class="py-10 text-center text-[13px] text-ink-faint">
          {{ t.policy.empty }}
        </div>
        <table v-else class="tbl w-full border-collapse text-[12px]">
          <thead>
            <tr class="text-left text-[11px] text-ink-secondary">
              <th class="px-3 py-2 font-medium">{{ t.policy.col_scene }}</th>
              <th class="px-3 py-2 font-medium">{{ t.policy.col_scope }}</th>
              <th class="px-3 py-2 font-medium">{{ t.policy.col_match }}</th>
              <th class="w-24 px-3 py-2 font-medium">{{ t.policy.col_decision }}</th>
              <th class="w-20 px-3 py-2 font-medium">{{ t.policy.col_source }}</th>
              <th class="w-40 px-3 py-2 font-medium">{{ c.policy_col_created }}</th>
              <th class="w-20 px-3 py-2 font-medium">{{ t.policy.col_actions }}</th>
            </tr>
          </thead>
          <tbody>
            <template v-for="rule in policyItems" :key="rule.id">
              <tr class="border-t border-line">
                <td class="px-3 py-2 font-mono text-ink-secondary">{{ rule.scene_code }}</td>
                <td class="px-3 py-2 text-ink-secondary">{{ scopeText(rule) }}</td>
                <td class="px-3 py-2 font-mono text-ink-secondary">{{ matchText(rule) }}</td>
                <td class="px-3 py-2">
                  <span class="rounded-full px-2 py-0.5 text-[11px] font-medium" :class="decisionClass(rule)">
                    {{ decisionText(rule) }}
                  </span>
                </td>
                <td class="px-3 py-2 text-ink-secondary">{{ sourceText(rule) }}</td>
                <td class="px-3 py-2 text-ink-faint">{{ fmtDateTime(rule.created_at) }}</td>
                <td class="px-3 py-2">
                  <button
                    type="button"
                    class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-[#c0342b]"
                    @click="confirmingRuleId = rule.id"
                  >
                    {{ t.policy.op_delete }}
                  </button>
                </td>
              </tr>
              <tr v-if="confirmingRuleId === rule.id" class="border-t border-line">
                <td colspan="7" class="px-3 py-2">
                  <div class="cat-confirm">
                    <span class="flex-1">{{ t.policy.delete_confirm }}</span>
                    <button
                      type="button"
                      class="rounded-control bg-[#c0342b] px-3 py-1 text-[12px] font-medium text-white disabled:opacity-60"
                      :disabled="deletingRuleId === rule.id"
                      @click="onDeleteRule(rule)"
                    >
                      {{ t.policy.op_delete }}
                    </button>
                    <button
                      type="button"
                      class="rounded-control border border-line bg-white px-3 py-1 text-[12px] text-ink-secondary hover:bg-sidebar"
                      @click="confirmingRuleId = null"
                    >
                      {{ t.common.cancel }}
                    </button>
                  </div>
                </td>
              </tr>
            </template>
          </tbody>
        </table>
      </div>
    </template>
  </CatalogShell>
</template>
