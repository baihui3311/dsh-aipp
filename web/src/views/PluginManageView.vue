<script setup lang="ts">
/**
 * 插件管理页（迭代 10，R10-15 P1；契约 §7.9，挂 plugin:manage）。
 * 2026-10-16 能力目录改版：页面从「列表+上传+启停，无详情」升级为目录外壳标准页——
 * 卡片墙（默认）+ 表格（可切）+ 搜索/状态页签/排序/分页，整页详情见 PluginDetailView。
 * 原能力一项不减：上传 multipart、启停幂等、卸载行内二次确认（留痕不删行）、40301 错误面板。
 * 操作分层：卡上只留「启用开关」，卸载进 ··· 菜单；编辑类动作本模块没有（manifest 只读）。
 * 页面文案全部来自 components/plugin/texts.json（JSON 豁免硬编码扫描，同 mcp 口径）。
 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ApiError } from '../api/http'
import { disablePlugin, enablePlugin, listPlugins, uninstallPlugin, uploadPlugin } from '../api/plugin'
import CatalogCard, { type CatalogTag } from '../components/catalog/CatalogCard.vue'
import CatalogShell from '../components/catalog/CatalogShell.vue'
import { CAT_ICON, CAT_ICON_CLASS, catalogTexts } from '../components/catalog/catalogShared'
import { useCatalog, byNameAsc } from '../composables/useCatalog'
import { pluginErrorText, pluginTexts, pluginToastText } from '../components/plugin/pluginShared'
import { useToast } from '../composables/useToast'
import { fmtDateTime } from '../utils/format'
import type { PluginItem, PluginStatus } from '../types'

const toast = useToast()
const router = useRouter()
const t = pluginTexts
const c = t.catalog

const items = ref<PluginItem[]>([])
const loaded = ref(false)
const loading = ref(false)
const loadErrorCode = ref<number | null>(null)

/** 上传进行中（防重入） */
const uploading = ref(false)
const fileInput = ref<HTMLInputElement | null>(null)

/** 启停进行中的插件 id */
const togglingId = ref<number | null>(null)

/** 卸载二次确认进行中的插件 id（内联确认条，不走 window.confirm） */
const confirmingId = ref<number | null>(null)
const uninstalling = ref(false)

async function fetchList(): Promise<void> {
  loading.value = true
  try {
    items.value = await listPlugins()
    loaded.value = true
    loadErrorCode.value = null
  } catch (e) {
    loadErrorCode.value = e instanceof ApiError ? e.code : -1
  } finally {
    loading.value = false
  }
}

function pickFile(): void {
  fileInput.value?.click()
}

async function onFileChange(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = '' // 允许同名文件重选
  if (!file || uploading.value) return
  uploading.value = true
  try {
    const out = await uploadPlugin(file)
    toast.show(`${t.list.upload_success_prefix}${out.skills_registered.join(', ')}`, 'success')
    void fetchList()
  } catch (e) {
    toast.show(pluginToastText(e), 'error')
  } finally {
    uploading.value = false
  }
}

/** 启停（同态幂等由服务端兜底；卸载态行不出现开关） */
async function onToggle(item: PluginItem): Promise<void> {
  if (togglingId.value !== null) return
  togglingId.value = item.id
  try {
    if (item.status === 'enabled') {
      await disablePlugin(item.id)
      toast.show(t.list.disable_success, 'success')
    } else {
      await enablePlugin(item.id)
      toast.show(t.list.enable_success, 'success')
    }
    void fetchList()
  } catch (e) {
    toast.show(pluginToastText(e), 'error')
  } finally {
    togglingId.value = null
  }
}

async function confirmUninstall(item: PluginItem): Promise<void> {
  if (uninstalling.value) return
  uninstalling.value = true
  try {
    await uninstallPlugin(item.id)
    confirmingId.value = null
    toast.show(t.list.uninstall_success, 'success')
    void fetchList()
  } catch (e) {
    toast.show(pluginToastText(e), 'error')
  } finally {
    uninstalling.value = false
  }
}

function statusText(status: PluginStatus): string {
  const map: Record<PluginStatus, string> = {
    installed: t.list.status_installed,
    enabled: t.list.status_enabled,
    disabled: t.list.status_disabled,
    uninstalled: t.list.status_uninstalled,
  }
  return map[status]
}

function statusTone(status: PluginStatus): CatalogTag['tone'] {
  if (status === 'enabled') return 'ok'
  if (status === 'uninstalled') return 'muted'
  return 'warn'
}

// ---------- 目录外壳状态 ----------
const { keyword, tab, sort, view, page, size, paged, total, tabCounts, sortDefs, tabs } = useCatalog<PluginItem>(items, {
  text: (p) => `${p.name} ${p.code} ${p.version} ${p.contains.skills.join(' ')}`,
  tabs: [
    { key: '', label: c.tab_all },
    { key: 'enabled', label: c.tab_enabled },
    { key: 'disabled', label: c.tab_disabled },
    { key: 'other', label: c.tab_other },
  ],
  tabOf: (p) => (p.status === 'enabled' ? 'enabled' : p.status === 'disabled' ? 'disabled' : 'other'),
  sorts: [
    { key: 'created', label: c.sort_created, cmp: (a, b) => b.created_at.localeCompare(a.created_at) },
    { key: 'name', label: c.sort_name, cmp: byNameAsc((p) => p.name) },
  ],
  defaultSort: 'created',
  storageKey: 'plugins',
})

const meta = computed(() => {
  const enabled = items.value.filter((p) => p.status === 'enabled').length
  return c.meta_count.replace('{enabled}', String(enabled)).replace('{total}', String(items.value.length))
})

function cardTags(p: PluginItem): CatalogTag[] {
  const out: CatalogTag[] = [{ text: `v${p.version}`, mono: true }]
  if (p.contains.skills.length > 0) out.push({ text: `${t.list.col_skills} ${p.contains.skills.length}`, key: p.code })
  const connectors = p.contains.connectors?.length ?? 0
  if (connectors > 0) out.push({ text: c.tag_connector.replace('{n}', String(connectors)) })
  return out
}

function cardMeta(p: PluginItem): string[] {
  return [p.contains.skills.length > 0 ? c.meta_skills.replace('{n}', String(p.contains.skills.length)) : c.meta_skills_empty, fmtDateTime(p.created_at)]
}

function onCardAction(key: string, p: PluginItem): void {
  if (key === 'uninstall') confirmingId.value = p.id
}

function openDetail(p: PluginItem): void {
  void router.push(`/dev/plugins/${p.id}`)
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
    :sort-options="sortDefs.map((s) => ({ value: s.key, label: s.label }))"
    :loading="loading"
    :loading-text="t.common.loading"
    :error-text="loadErrorCode !== null ? pluginErrorText(loadErrorCode) : ''"
    :retry-text="t.common.retry"
    :empty="paged.length === 0"
    :empty-text="t.list.empty"
    :total="total"
    v-model:keyword="keyword"
    v-model:tab="tab"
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
        class="rounded-control bg-primary px-4 py-2 text-[13px] font-medium text-white transition-colors hover:bg-primary-hover disabled:opacity-60"
        :disabled="uploading"
        @click="pickFile"
      >
        {{ uploading ? t.list.uploading : t.list.upload_button }}
      </button>
      <input ref="fileInput" type="file" accept=".zip" class="hidden" @change="onFileChange" />
    </template>

    <template #cards>
      <CatalogCard
        v-for="p in paged"
        :key="p.id"
        :name="p.name"
        :sub="p.code"
        :desc="p.description || c.desc_fallback"
        :icon="p.icon"
        :icon-path="p.icon ? undefined : CAT_ICON.plugin"
        :icon-class="p.icon ? undefined : CAT_ICON_CLASS.plugin"
        :tags="cardTags(p)"
        :meta="cardMeta(p)"
        :status="statusText(p.status)"
        :status-tone="statusTone(p.status)"
        :switch-on="p.status === 'uninstalled' ? null : p.status === 'enabled'"
        :switch-disabled="togglingId !== null"
        :switch-title="p.status === 'enabled' ? t.list.op_disable : t.list.op_enable"
        :menu="[{ key: 'uninstall', label: c.op_uninstall_menu, danger: true }]"
        :detail-label="catalogTexts.detail"
        @open="openDetail(p)"
        @toggle="onToggle(p)"
        @menu="(k: string) => onCardAction(k, p)"
      />
    </template>

    <template #table>
      <table class="tbl w-full border-collapse text-[13px]">
        <thead>
          <tr class="bg-sidebar text-left text-[12px] text-ink-secondary">
            <th class="px-4 py-2.5 font-medium">{{ t.list.col_name }}</th>
            <th class="w-40 px-4 py-2.5 font-medium">{{ t.list.col_code }}</th>
            <th class="w-20 px-4 py-2.5 font-medium">{{ t.list.col_version }}</th>
            <th class="w-24 px-4 py-2.5 font-medium">{{ t.list.col_status }}</th>
            <th class="px-4 py-2.5 font-medium">{{ t.list.col_skills }}</th>
            <th class="w-40 px-4 py-2.5 font-medium">{{ t.list.col_created }}</th>
            <th class="w-36 px-4 py-2.5 font-medium">{{ t.list.col_actions }}</th>
          </tr>
        </thead>
        <tbody>
          <template v-for="p in paged" :key="p.id">
            <tr class="border-t border-line">
              <td class="px-4 py-2.5">
                <span class="font-medium text-ink">{{ p.name }}</span>
              </td>
              <td class="px-4 py-2.5 font-mono text-[12px] text-ink-secondary">{{ p.code }}</td>
              <td class="px-4 py-2.5 font-mono text-[12px] text-ink-secondary">{{ p.version }}</td>
              <td class="px-4 py-2.5">
                <span class="cat-tag" :class="statusTone(p.status) === 'ok' ? 'bg-[#ecfdf3] text-[#12805c]' : statusTone(p.status) === 'warn' ? 'bg-[#fffaeb] text-[#b25e09]' : 'bg-sidebar text-ink-faint'">
                  {{ statusText(p.status) }}
                </span>
              </td>
              <td class="max-w-[180px] truncate px-4 py-2.5 font-mono text-[11px] text-ink-secondary">
                {{ p.contains.skills.length > 0 ? p.contains.skills.join(', ') : t.list.skills_empty }}
              </td>
              <td class="px-4 py-2.5 text-[12px] text-ink-secondary">{{ fmtDateTime(p.created_at) }}</td>
              <td class="px-4 py-2.5">
                <div class="flex items-center gap-1">
                  <button
                    type="button"
                    class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary"
                    @click="openDetail(p)"
                  >
                    {{ catalogTexts.detail }}
                  </button>
                  <span v-if="p.status !== 'uninstalled'" class="inline-flex">
                    <button
                      type="button"
                      class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-[#c0342b]"
                      @click="confirmingId = p.id"
                    >
                      {{ t.list.op_uninstall }}
                    </button>
                  </span>
                </div>
              </td>
            </tr>
            <!-- 卸载二次确认（内联条，替代 window.confirm；文案与改版前一致） -->
            <tr v-if="confirmingId === p.id" class="border-t border-line">
              <td colspan="7" class="px-4 py-2">
                <div class="cat-confirm">
                  <span class="flex-1">{{ t.list.uninstall_confirm_text }}</span>
                  <button
                    type="button"
                    class="rounded-control bg-[#c0342b] px-3 py-1 text-[12px] font-medium text-white disabled:opacity-60"
                    :disabled="uninstalling"
                    @click="confirmUninstall(p)"
                  >
                    {{ t.list.uninstall_confirm_yes }}
                  </button>
                  <button
                    type="button"
                    class="rounded-control border border-line bg-white px-3 py-1 text-[12px] text-ink-secondary hover:bg-sidebar"
                    :disabled="uninstalling"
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
</template>
