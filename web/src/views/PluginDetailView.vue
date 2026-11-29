<script setup lang="ts">
/**
 * 插件整页详情（2026-10-16 能力目录改版，设计稿 §8-2 `/dev/plugins/:id`）。
 * 现网该页只有列表、无任何只读详情——本视图补齐「不点编辑就能读完一个对象」。
 * 数据源：GET /plugins 摘要行按 id 命中（服务端无单条端点，列表即全量，2 条量级零成本）；
 * manifest 原文（description/icon/contains/lifecycle）都在摘要里，不再额外请求。
 * 只读：不提供确认/卸载等写操作，卸载仍回列表的 ··· 菜单（内联确认条）。
 */
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { listPlugins } from '../api/plugin'
import CatalogDetail from '../components/catalog/CatalogDetail.vue'
import type { CatalogTag } from '../components/catalog/CatalogCard.vue'
import { CAT_ICON, CAT_ICON_CLASS } from '../components/catalog/catalogShared'
import { pluginTexts } from '../components/plugin/pluginShared'
import { fmtDateTime } from '../utils/format'
import type { PluginItem } from '../types'

const route = useRoute()
const router = useRouter()
const t = pluginTexts
const d = t.detail

const item = ref<PluginItem | null>(null)
const loading = ref(true)
const errorText = ref('')
const tab = ref('overview')

const tabs = [
  { key: 'overview', label: d.tab_overview },
  { key: 'skills', label: d.tab_skills },
  { key: 'meta', label: d.tab_meta },
]

async function fetchOne(): Promise<void> {
  loading.value = true
  errorText.value = ''
  try {
    const id = Number(route.params.id)
    const rows = await listPlugins()
    item.value = rows.find((r) => r.id === id) ?? null
    if (!item.value) errorText.value = d.not_found
  } catch (e) {
    errorText.value = e instanceof Error ? e.message : d.not_found
  } finally {
    loading.value = false
  }
}

const statusTags = computed<CatalogTag[]>(() => {
  const p = item.value
  if (!p) return []
  const tone: CatalogTag['tone'] = p.status === 'enabled' ? 'ok' : p.status === 'uninstalled' ? 'muted' : 'warn'
  return [{ text: p.status === 'enabled' ? t.list.status_enabled : p.status === 'disabled' ? t.list.status_disabled : p.status === 'uninstalled' ? t.list.status_uninstalled : t.list.status_installed, tone }]
})

const subtitle = computed(() => {
  const p = item.value
  if (!p) return ''
  return d.hero_sub.replace('{code}', p.code).replace('{version}', p.version).replace('{created}', fmtDateTime(p.created_at))
})

function back(): void {
  void router.push('/dev/plugins')
}

onMounted(fetchOne)
</script>

<template>
  <CatalogDetail
    :title="item?.name ?? '—'"
    :subtitle="subtitle"
    :status-tags="statusTags"
    :icon="item?.icon"
    :icon-path="item && !item.icon ? CAT_ICON.plugin : undefined"
    :icon-class="item && !item.icon ? CAT_ICON_CLASS.plugin : undefined"
    :tabs="tabs"
    :back-label="d.back"
    :loading="loading"
    :loading-text="t.common.loading"
    :error-text="errorText"
    v-model:tab="tab"
    @back="back"
  >
    <template #content>
      <template v-if="item">
        <div v-if="tab === 'overview'" class="cat-sec">
          <div class="cat-sec__h">{{ d.sec_desc }}</div>
          <div class="cat-sec__b" :class="{ 'text-ink-faint': !item.description }">
            {{ item.description || t.catalog.desc_fallback }}
          </div>
        </div>

        <div v-if="tab === 'skills'" class="cat-sec">
          <div class="cat-sec__h">
            {{ d.sec_skills }}<span>{{ item.contains.skills.length }}</span>
          </div>
          <div class="cat-sec__b">
            <div v-if="item.contains.skills.length === 0" class="text-ink-faint">{{ d.sec_skills_empty }}</div>
            <ul v-else class="flex flex-col gap-1.5">
              <li v-for="code in item.contains.skills" :key="code" class="flex items-center gap-2">
                <span class="cat-tag font-mono">@{{ code }}</span>
                <button type="button" class="cat-btn" @click="router.push(`/dev/skills/${code}`)">{{ t.catalog.view_skill }}</button>
              </li>
            </ul>
            <template v-if="item.contains.connectors?.length">
              <div class="mt-3 text-[12px] text-ink-faint">{{ d.sec_connectors }}</div>
              <div class="mt-1 flex flex-wrap gap-1">
                <span v-for="cn in item.contains.connectors" :key="cn" class="cat-tag font-mono">{{ cn }}</span>
              </div>
            </template>
            <div v-else class="mt-3 text-[12px] text-ink-faint">{{ d.sec_connectors_empty }}</div>
          </div>
        </div>

        <div v-if="tab === 'meta'" class="cat-sec">
          <div class="cat-sec__h">{{ d.sec_manifest }}</div>
          <div class="cat-sec__b">
            <p class="text-[12px] text-ink-faint">{{ d.manifest_note }}</p>
            <ul class="mt-2 flex flex-col gap-1 font-mono text-[12px]">
              <li>{{ d.kv_code }}：{{ item.code }}</li>
              <li>{{ d.kv_version }}：{{ item.version }}</li>
              <li>{{ d.kv_skill_count }}：{{ item.contains.skills.length }}</li>
            </ul>
          </div>
        </div>
      </template>
    </template>

    <template #aside>
      <div v-if="item" class="cat-kv">
        <div>
          <div class="cat-kv__k">{{ d.kv_status }}</div>
          <div class="cat-kv__v">{{ statusTags[0]?.text }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_created }}</div>
          <div class="cat-kv__v">{{ fmtDateTime(item.created_at) }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_icon }}</div>
          <div class="cat-kv__v text-[12px]" :class="{ 'text-ink-faint': !item.icon }">
            {{ item.icon ? d.kv_icon_custom : d.kv_icon_none }}
          </div>
        </div>
      </div>
    </template>
  </CatalogDetail>
</template>
