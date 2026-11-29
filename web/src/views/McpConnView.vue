<script setup lang="ts">
/**
 * MCP 连接管理页（043，挂 mcpconn:manage）。
 * 2026-10-16 流水页目录改版批二·模块2（设计稿 _cat5_b2.html CG05）：表格页升级为目录外壳标准页——
 * 卡片墙（默认）+ 表格可切 + 搜索 / 状态页签（全局计数）/ 归属人下拉 / 排序 + 客户端分页，
 * 整页详情见 McpConnDetailView（/dev/mcp-connections/:id）。
 *
 * 数据口径：GET /mcp-connections 返回全量 list（实测 38 条，不分页）→ 直接套现成 useCatalog，
 * 客户端派生过滤与分页，零后端改动、零逐行补请求（禁 N+1）。
 *
 * 卡片六槽（照 CG05）：名称=name / 副标=code / 描述=note / 标签=生效视图·来源·密钥已配置 /
 * 尾行=归属·调用次数·最后使用（未使用则显到期）/ 右上徽=status 三态 + 启停开关（即时动作不弹确认）。
 * 实测 38 条里 22 条同名「X 的数据连接」，所以副标 code 与搜索域必须含 code、归属人，否则卡片墙看着一堆重复卡。
 *
 * 现网能力一项不减：轮换密钥 / 配置片段 / 启停 / 删除（内联确认条 .cat-confirm，全站无 window.confirm）；
 * 两个一次性面板（明文密钥、配置片段）仍在列表页，入口收进卡 ··· 菜单、表格行操作与详情页。
 *
 * 凭据红线：明文 Key 只在「轮换」响应面板出现一次，关掉即不可再取，不进 localStorage、不进 URL、
 * 不进日志、不作为 prop 下传；配置片段零 Key；列表凭据字段只给布尔 has_key。
 * 页面文案全部来自 components/mcpconn/texts.json（JSON 豁免硬编码扫描，同 mcp 口径）。
 */
import { computed, nextTick, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ApiError } from '../api/http'
import {
  deleteMcpConn, getMcpConnConfig, listMcpConns, rotateMcpConnKey, setMcpConnEnabled, type McpConnItem,
} from '../api/mcpConn'
import CatalogCard, { type CatalogTag } from '../components/catalog/CatalogCard.vue'
import CatalogShell from '../components/catalog/CatalogShell.vue'
import { CAT_ICON, CAT_ICON_CLASS, catalogTexts } from '../components/catalog/catalogShared'
import {
  connDateTime, connDate, connErrorText, connFill, connSourceText, connStatusTone, connStatusText, connTexts, connToastText,
} from '../components/mcpconn/mcpConnShared'
import type { RowMenuItem } from '../components/common/RowMenu.vue'
import { useCatalog, byDateDesc, byNameAsc } from '../composables/useCatalog'
import { useToast } from '../composables/useToast'

const toast = useToast()
const router = useRouter()
const t = connTexts
const c = t.catalog
const l = t.list

const items = ref<McpConnItem[]>([])
const loaded = ref(false)
const loading = ref(false)
const loadErrorCode = ref<number | null>(null)

/** 一次性面板态：明文密钥只活在本组件 ref 里，关闭/离开即丢（不持久化、不进 URL、不打日志） */
const rotatedKey = ref('')
const configOpenId = ref<number | null>(null)
const configText = ref('')
const configLoading = ref(false)
/** 删除二次确认改内联条，同一刻只开一行 */
const confirmDelId = ref<number | null>(null)
const rotatingId = ref<number | null>(null)
const togglingId = ref<number | null>(null)
const deleting = ref(false)

/** 面板滚动定位（卡片墙下面板在视口外，点击后自动滚到面板） */
const keyPanelRef = ref<HTMLElement | null>(null)
const configPanelRef = ref<HTMLElement | null>(null)

function scrollToPanel(which: 'key' | 'config'): void {
  void nextTick(() => {
    const el = which === 'key' ? keyPanelRef.value : configPanelRef.value
    el?.scrollIntoView({ behavior: 'smooth', block: 'center' })
  })
}

async function fetchList(): Promise<void> {
  loading.value = true
  try {
    items.value = (await listMcpConns()).items
    loaded.value = true
    loadErrorCode.value = null
  } catch (e) {
    loadErrorCode.value = e instanceof ApiError ? e.code : -1
  } finally {
    loading.value = false
  }
}

async function rotate(item: McpConnItem): Promise<void> {
  if (rotatingId.value !== null) return
  rotatingId.value = item.id
  try {
    const out = await rotateMcpConnKey(item.id)
    rotatedKey.value = out.api_key_once
    configOpenId.value = null
    configText.value = ''
    toast.show(l.rotate_success, 'success')
    await fetchList()
    scrollToPanel('key')
  } catch (e) {
    toast.show(connToastText(e), 'error')
  } finally {
    rotatingId.value = null
  }
}

/** 右上开关＝现网「停用/启用」按钮：即时生效，不弹确认 */
async function toggle(item: McpConnItem): Promise<void> {
  if (togglingId.value !== null) return
  togglingId.value = item.id
  const turnOn = item.status !== 'active'
  try {
    await setMcpConnEnabled(item.id, turnOn)
    toast.show(turnOn ? l.enable_success : l.disable_success, 'success')
    await fetchList()
  } catch (e) {
    toast.show(connToastText(e), 'error')
  } finally {
    togglingId.value = null
  }
}

async function confirmDelete(item: McpConnItem): Promise<void> {
  if (deleting.value) return
  deleting.value = true
  try {
    await deleteMcpConn(item.id)
    confirmDelId.value = null
    if (configOpenId.value === item.id) closeConfigPanel()
    toast.show(l.delete_success, 'success')
    await fetchList()
  } catch (e) {
    toast.show(connToastText(e), 'error')
  } finally {
    deleting.value = false
  }
}

function closeConfigPanel(): void {
  configOpenId.value = null
  configText.value = ''
}

/** 配置片段面板：同一行再点即收起（片段零密钥） */
async function showConfig(item: McpConnItem): Promise<void> {
  if (configOpenId.value === item.id) {
    closeConfigPanel()
    return
  }
  configOpenId.value = item.id
  configText.value = ''
  rotatedKey.value = ''
  configLoading.value = true
  scrollToPanel('config')
  try {
    const out = await getMcpConnConfig(item.id, 'qoder')
    configText.value = JSON.stringify(out.config, null, 2)
  } catch (e) {
    configText.value = `${c.config_panel_fail_prefix}${connToastText(e)}`
  } finally {
    configLoading.value = false
  }
}

async function copyText(text: string): Promise<void> {
  try {
    await navigator.clipboard.writeText(text)
    toast.show(t.common.copied, 'success')
  } catch {
    toast.show(t.common.copy_fail, 'error')
  }
}

onMounted(() => {
  // 加载失败由 loadErrorCode 驱动外壳错误面板（含 40301 越权直达），无需 toast
  void fetchList()
})

// ---------- 目录外壳状态（CG05） ----------

const { keyword, tab, filter, sort, view, page, size, paged, total, tabCounts, sortDefs, tabs } =
  useCatalog<McpConnItem>(items, {
    // 搜索域含 code 与归属人：同名连接只有编码能分辨
    text: (i) => `${i.name} ${i.code} ${i.owner_name ?? ''} ${i.note ?? ''} ${i.endpoint}`,
    tabs: [
      { key: '', label: c.tab_all },
      { key: 'active', label: c.tab_active },
      { key: 'disabled', label: c.tab_disabled },
      { key: 'expired', label: c.tab_expired },
    ],
    tabOf: (i) => i.status,
    filterOf: (i) => i.owner_name ?? '',
    sorts: [
      { key: 'last_used', label: c.sort_last_used, cmp: byDateDesc((i) => i.last_used_at) },
      { key: 'updated', label: c.sort_updated, cmp: byDateDesc((i) => i.updated_at) },
      { key: 'name', label: c.sort_name, cmp: byNameAsc((i) => i.name) },
    ],
    defaultSort: 'last_used',
    defaultView: 'card',
    storageKey: 'mcpconn',
  })

/** 归属人下拉：从已取回的全量里 distinct（不再发请求）；归属人为空的行只归「全部」，
 *  避免与 value='' 的「全部归属人」撞出重复 option key */
const ownerOptions = computed(() => {
  const set = new Set<string>()
  for (const i of items.value) if (i.owner_name) set.add(i.owner_name)
  const names = [...set].sort((a, b) => a.localeCompare(b, 'zh-Hans-CN'))
  return [
    { value: '', label: c.filter_owner_all },
    ...names.map((n) => ({ value: n, label: n })),
  ]
})

const meta = computed(() =>
  connFill(c.meta_count, {
    total: String(items.value.length),
    active: String(items.value.filter((i) => i.status === 'active').length),
    disabled: String(items.value.filter((i) => i.status === 'disabled').length),
    expired: String(items.value.filter((i) => i.status === 'expired').length),
    perm: l.perm,
  }),
)

const errorText = computed(() => (loadErrorCode.value !== null ? connErrorText(loadErrorCode.value) : ''))

const emptyText = computed(() => (items.value.length === 0 ? l.empty : l.empty_filtered))

function cardTags(i: McpConnItem): CatalogTag[] {
  const out: CatalogTag[] = [
    { text: connFill(c.tag_view_n, { n: String(i.effective_view_count) }), tone: 'info' },
    { text: connSourceText(i.created_source) },
  ]
  // 凭据只给布尔：has_key 真→「密钥已配置」，假→「未配置密钥」，永不出明文
  out.push(i.has_key
    ? { text: c.tag_key_configured, tone: 'ok' }
    : { text: c.tag_key_none, tone: 'err' })
  return out
}

/** 尾行：归属 · 调用次数 · 最后使用（从未使用则改显到期，都没有才写「未使用」） */
function cardMeta(i: McpConnItem): string[] {
  const tail = i.last_used_at
    ? connDateTime(i.last_used_at)
    : i.expire_at
      ? connFill(c.meta_expire, { date: connDate(i.expire_at) })
      : c.meta_never_used
  return [
    connFill(c.meta_owner, { name: i.owner_name ?? c.owner_unknown }),
    connFill(c.meta_calls, { n: String(i.call_count) }),
    tail,
  ]
}

function scopeCell(i: McpConnItem): string {
  return i.effective_template_count
    ? connFill(l.cell_scope_with_tpl, {
        views: String(i.effective_view_count),
        tpl: String(i.effective_template_count),
      })
    : connFill(l.cell_scope, { views: String(i.effective_view_count) })
}

const cardMenu = computed<RowMenuItem[]>(() => [
  { key: 'rotate', label: c.menu_rotate },
  { key: 'config', label: c.menu_config },
  { key: 'delete', label: c.menu_delete, danger: true },
])

/** CG05：停用/过期卡的图标压暗（照设计帧的 opacity 处理，只用既有 Tailwind 工具类） */
function cardIconClass(i: McpConnItem): string {
  return i.status === 'active' ? CAT_ICON_CLASS.mcp : `${CAT_ICON_CLASS.mcp} opacity-60`
}

function onCardMenu(key: string, i: McpConnItem): void {
  if (key === 'rotate') void rotate(i)
  else if (key === 'config') void showConfig(i)
  else if (key === 'delete') confirmDelId.value = i.id
}

function openDetail(i: McpConnItem): void {
  void router.push(`/dev/mcp-connections/${i.id}`)
}
</script>

<template>
  <CatalogShell
    :title="l.title"
    :desc="l.subtitle"
    :meta="meta"
    :search-placeholder="c.search_placeholder"
    :tabs="tabs"
    :tab-counts="tabCounts"
    :filter-options="ownerOptions"
    :filter-label="c.filter_owner_label"
    :sort-options="sortDefs.map((s) => ({ value: s.key, label: s.label }))"
    :loading="loading"
    :loading-text="t.common.loading"
    :error-text="errorText"
    :retry-text="t.common.retry"
    :empty="loaded && total === 0"
    :empty-text="emptyText"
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
        type="button"
        class="cat-btn"
        :disabled="loading"
        @click="fetchList"
      >
        {{ l.refresh }}
      </button>
    </template>

    <!-- 一次性面板：轮换后的明文密钥（关掉即不可再取） + 配置片段（零密钥） -->
    <template #under-bar>
      <div v-if="rotatedKey" ref="keyPanelRef" class="rounded-control border border-[#f0c000] bg-[#fff8e6] p-4">
        <div class="mb-1 text-[13px] font-semibold text-[#b25e09]">
          {{ c.key_panel_title }}
        </div>
        <div class="break-all font-mono text-[12px] text-[#b25e09]">{{ rotatedKey }}</div>
        <div class="mt-1 text-[11.5px] leading-relaxed text-[#b25e09]">{{ c.key_panel_hint }}</div>
        <div class="mt-2 flex gap-2">
          <button
            type="button"
            class="rounded-control border border-[#f0c000] px-2 py-1 text-[11.5px] text-[#b25e09]"
            @click="copyText(rotatedKey)"
          >
            {{ c.key_panel_copy }}
          </button>
          <button
            type="button"
            class="rounded-control border border-[#f0c000] px-2 py-1 text-[11.5px] text-[#b25e09]"
            @click="rotatedKey = ''"
          >
            {{ c.key_panel_close }}
          </button>
        </div>
      </div>

      <div v-if="configOpenId !== null" ref="configPanelRef" class="rounded-control border border-line bg-[#fbfcff] p-4">
        <div class="mb-2 flex items-center gap-2">
          <span class="text-[13px] font-semibold text-ink">{{ c.config_panel_title }}</span>
          <button type="button" class="ml-auto text-[12px] text-ink-secondary underline" @click="closeConfigPanel">
            {{ c.config_panel_close }}
          </button>
        </div>
        <ol class="mb-2 list-decimal rounded-control bg-white px-6 py-2 text-[11.8px] leading-relaxed text-ink-secondary">
          <li>{{ c.step_1 }}</li>
          <li>{{ c.step_2 }}</li>
          <li>{{ c.step_3 }}</li>
        </ol>
        <div v-if="configLoading" class="text-[12px] text-ink-faint">{{ c.config_panel_loading }}</div>
        <pre v-else class="overflow-auto rounded-control bg-[#0f1420] p-3 font-mono text-[11.5px] leading-relaxed text-[#dbe4f5]">{{ configText }}</pre>
      </div>
    </template>

    <!-- 卡片视图（默认）：CG05 六槽 -->
    <template #cards>
      <CatalogCard
        v-for="it in paged"
        :key="it.id"
        :name="it.name"
        :sub="it.code"
        :desc="it.note || c.desc_fallback"
        :icon-path="CAT_ICON.mcp"
        :icon-class="cardIconClass(it)"
        :tags="cardTags(it)"
        :meta="cardMeta(it)"
        :status="connStatusText(it.status)"
        :status-tone="connStatusTone(it.status)"
        :switch-on="it.status === 'active'"
        :switch-disabled="togglingId !== null || rotatingId !== null"
        :switch-title="it.status === 'active' ? c.switch_on_title : c.switch_off_title"
        :menu="cardMenu"
        :detail-label="catalogTexts.detail"
        @open="openDetail(it)"
        @toggle="toggle(it)"
        @menu="(k: string) => onCardMenu(k, it)"
      >
        <!-- 删除二次确认：内联确认条（.cat-confirm，整卡可点，必须 click.stop） -->
        <template #foot>
          <div v-if="confirmDelId === it.id" class="cat-confirm mt-1 w-full" @click.stop>
            <span class="min-w-0 flex-1">{{ connFill(l.delete_confirm_text, { name: it.name }) }}</span>
            <button
              type="button"
              class="rounded-control bg-[#c0342b] px-2.5 py-1 text-[12px] font-medium text-white disabled:opacity-60"
              :disabled="deleting"
              @click="confirmDelete(it)"
            >
              {{ l.delete_confirm_yes }}
            </button>
            <button
              type="button"
              class="rounded-control border border-line bg-white px-2.5 py-1 text-[12px] text-ink-secondary hover:bg-sidebar"
              :disabled="deleting"
              @click="confirmDelId = null"
            >
              {{ l.delete_confirm_no }}
            </button>
          </div>
        </template>
      </CatalogCard>
    </template>

    <!-- 表格视图：现网 8 列一列不减（连接/归属人/作用域生效数/状态/调用/最后使用/到期/操作） -->
    <template #table>
      <table class="tbl w-full border-collapse text-[13px]">
        <thead>
          <tr class="bg-sidebar text-left text-[12px] text-ink-secondary">
            <th class="px-4 py-2.5 font-medium">{{ l.col_name }}</th>
            <th class="w-28 px-4 py-2.5 font-medium">{{ l.col_owner }}</th>
            <th class="w-40 px-4 py-2.5 font-medium">{{ l.col_scope }}</th>
            <th class="w-24 px-4 py-2.5 font-medium">{{ l.col_status }}</th>
            <th class="w-16 px-4 py-2.5 font-medium">{{ l.col_calls }}</th>
            <th class="w-36 px-4 py-2.5 font-medium">{{ l.col_last_used }}</th>
            <th class="w-36 px-4 py-2.5 font-medium">{{ l.col_expire }}</th>
            <th class="w-64 px-4 py-2.5 font-medium">{{ l.col_actions }}</th>
          </tr>
        </thead>
        <tbody>
          <template v-for="it in paged" :key="it.id">
            <tr class="border-t border-line">
              <td class="px-4 py-2.5">
                <button type="button" class="truncate text-left font-medium text-ink hover:text-primary" @click="openDetail(it)">
                  {{ it.name }}
                </button>
                <div class="font-mono text-[11px] text-ink-faint">{{ it.code }}</div>
              </td>
              <td class="px-4 py-2.5 text-[12px] text-ink-secondary">{{ it.owner_name ?? c.owner_unknown }}</td>
              <td class="px-4 py-2.5 text-[12px] text-ink-secondary">{{ scopeCell(it) }}</td>
              <td class="px-4 py-2.5">
                <span class="cat-tag" :class="connStatusTone(it.status) === 'ok' ? 'bg-[#ecfdf3] text-[#12805c]' : connStatusTone(it.status) === 'err' ? 'bg-[#fef2f2] text-[#c0342b]' : 'bg-sidebar text-ink-secondary'">
                  {{ connStatusText(it.status) }}
                </span>
              </td>
              <td class="px-4 py-2.5 text-[12px] text-ink-secondary">{{ it.call_count }}</td>
              <td class="px-4 py-2.5 text-[12px] text-ink-faint">{{ it.last_used_at ? connDateTime(it.last_used_at) : c.meta_never_used }}</td>
              <td class="px-4 py-2.5 text-[12px] text-ink-faint">{{ it.expire_at ? connDateTime(it.expire_at) : t.common.long_term }}</td>
              <td class="px-4 py-2.5">
                <div class="flex items-center gap-1">
                  <button
                    type="button"
                    class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary"
                    @click="openDetail(it)"
                  >
                    {{ l.op_detail }}
                  </button>
                  <button
                    type="button"
                    class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary"
                    @click="showConfig(it)"
                  >
                    {{ configOpenId === it.id ? l.op_config_open : l.op_config }}
                  </button>
                  <button
                    type="button"
                    class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary disabled:opacity-60"
                    :disabled="rotatingId !== null"
                    @click="rotate(it)"
                  >
                    {{ rotatingId === it.id ? l.busy : l.op_rotate }}
                  </button>
                  <button
                    type="button"
                    class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary disabled:opacity-60"
                    :disabled="togglingId !== null"
                    @click="toggle(it)"
                  >
                    {{ togglingId === it.id ? l.busy : it.status === 'active' ? l.op_disable : l.op_enable }}
                  </button>
                  <button
                    type="button"
                    class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-[#c0342b] disabled:opacity-50"
                    :disabled="deleting"
                    @click="confirmDelId = it.id"
                  >
                    {{ l.op_delete }}
                  </button>
                </div>
              </td>
            </tr>
            <tr v-if="confirmDelId === it.id" class="border-t border-line">
              <td colspan="8" class="px-4 py-2">
                <div class="cat-confirm">
                  <span class="flex-1">{{ connFill(l.delete_confirm_text, { name: it.name }) }}</span>
                  <button
                    type="button"
                    class="rounded-control bg-[#c0342b] px-3 py-1 text-[12px] font-medium text-white disabled:opacity-60"
                    :disabled="deleting"
                    @click="confirmDelete(it)"
                  >
                    {{ l.delete_confirm_yes }}
                  </button>
                  <button
                    type="button"
                    class="rounded-control border border-line bg-white px-3 py-1 text-[12px] text-ink-secondary hover:bg-sidebar"
                    :disabled="deleting"
                    @click="confirmDelId = null"
                  >
                    {{ l.delete_confirm_no }}
                  </button>
                </div>
              </td>
            </tr>
          </template>
        </tbody>
      </table>
    </template>
  </CatalogShell>
</template>
