<script setup lang="ts">
/**
 * 数据权限同步方案明细页（迭代 15 / 032 方案制，路由 /dev/sync/dataperm/:id）。
 * 两级结构第二级：方案信息 + 账套数据源 + 授权派生用户表（角色/可查表/字段/规则计数，
 * 行内展开明细）；生成用户数据源走方案端点（code=内置 k3perm-<内码>，
 * 数据源型 k3perm-<方案编码>-<内码>）。
 * 数据源型方案派生链未接入（权限表未分析）时顶部警示，生成按钮禁用。
 * 文案全部来自 components/sync/texts.json（JSON 豁免硬编码扫描，同 kb 口径）。
 */
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ApiError } from '../api/http'
import { generateDataPermForScheme, previewDataPermScheme } from '../api/sync'
import { syncTexts as t, syncToastText } from '../components/sync/syncShared'
import { useToast } from '../composables/useToast'
import type { DataPermPreviewOut, DataPermUserItem } from '../types'
import PageHead from '../components/page/PageHead.vue'

const route = useRoute()
const router = useRouter()
const toast = useToast()

const schemeId = Number(route.params.id)

const loaded = ref(false)
const loadErrorCode = ref<number | null>(null)
const preview = ref<DataPermPreviewOut | null>(null)

const expanded = ref<Record<string, boolean>>({})
const generating = ref<Record<string, boolean>>({})

const scheme = computed(() => preview.value?.scheme ?? null)
const items = computed(() => preview.value?.items ?? [])
const deriveBlocked = computed(
  () => preview.value !== null && !preview.value.derive_available,
)
const isM10 = computed(() => scheme.value?.source_type === 'm10cloud')

const dsHint = computed(() =>
  scheme.value?.source_type === 'k3cloud'
    ? t.dataperm.ds_hint
    : isM10.value
      ? t.dataperm.ds_hint_m10
      : t.dataperm.ds_hint_scoped,
)

function statusText(s: string | null): string {
  if (s === 'disabled') return t.scheme.status_disabled
  if (s === 'active') return t.scheme.status_active
  return '-'
}

function rolesLine(i: DataPermUserItem): string {
  if (isM10.value) {
    if (i.form_count === 0) return t.dataperm.pages_none_m10
    return t.dataperm.pages_line_m10.replace('{n}', String(i.form_count))
  }
  if (i.role_count === 0) return t.dataperm.roles_none
  return i.roles.map((r) => r.name ?? `#${r.id}`).join('、')
}

function toggleDetail(u: string): void {
  expanded.value[u] = !expanded.value[u]
}

async function load(): Promise<void> {
  try {
    preview.value = await previewDataPermScheme(schemeId)
    loaded.value = true
    loadErrorCode.value = null
  } catch (e) {
    loadErrorCode.value = e instanceof ApiError ? e.code : -1
  }
}

async function onGenerate(i: DataPermUserItem): Promise<void> {
  if (generating.value[i.username]) return
  generating.value[i.username] = true
  try {
    const out = await generateDataPermForScheme(schemeId, i.username)
    i.datasource = {
      id: out.datasource.id,
      code: out.datasource.code,
      name: out.datasource.name,
      status: out.datasource.status,
    }
    toast.show(
      out.action === 'created' ? t.dataperm.generate_success : t.dataperm.regenerate_success,
      'success',
    )
  } catch (e) {
    toast.show(syncToastText(e), 'error')
  } finally {
    generating.value[i.username] = false
  }
}

onMounted(() => {
  void load()
})
</script>

<template>
  <div class="flex flex-1 flex-col overflow-hidden bg-white">
    <!-- 顶栏：返回 + 方案名 + 账套数据源 -->
    <PageHead :title="scheme?.name ?? '…'" :desc="scheme ? scheme.code : ''">
      <template #back>
        <button
          type="button"
          class="shrink-0 rounded-control border border-line px-3 py-1.5 text-[12px] text-ink-secondary transition-colors hover:border-primary hover:text-primary"
          @click="router.push('/dev/sync/dataperm')"
        >
          ← {{ t.dataperm.back }}
        </button>
      </template>
      <template #meta>
        <span
          v-if="scheme?.built_in"
          class="shrink-0 rounded-full bg-[#eff6ff] px-1.5 py-0.5 text-[10px] text-[#157eec]"
        >{{ t.dataperm.builtin_badge }}</span>
      </template>
      <div
        v-if="preview?.account"
        class="rounded-full bg-[#eff6ff] px-2.5 py-1 text-[11px] text-[#157eec]"
        :title="`${t.dataperm.account_prefix} · ${preview.account.database}`"
      >
        {{ t.dataperm.account_prefix }}：{{ preview.account.name }}
      </div>
    </PageHead>

    <div class="min-h-0 flex-1 overflow-y-auto px-6 py-4">
      <div class="flex w-full flex-col gap-4">
        <!-- 首载失败 -->
        <div
          v-if="loadErrorCode !== null"
          class="flex flex-col items-center rounded-card border border-line bg-sidebar py-16"
        >
          <div class="text-body text-ink-secondary">{{ t.dataperm.detail_load_error }}</div>
          <button
            type="button"
            class="mt-4 rounded-control border border-line bg-white px-5 py-2 text-[13px] text-ink-secondary transition-colors hover:border-primary hover:text-primary"
            @click="load"
          >
            {{ t.common.retry }}
          </button>
        </div>

        <template v-else-if="loaded && preview">
          <!-- 方案信息 -->
          <div class="rounded-card border border-line px-4 py-3">
            <div class="text-[13px] font-medium text-ink">{{ t.dataperm.scheme_info_title }}</div>
            <div class="mt-2 grid grid-cols-2 gap-x-6 gap-y-1.5 text-[12px] text-ink-secondary">
              <div>{{ t.dataperm.col_code }}：<span class="font-mono">{{ scheme?.code }}</span></div>
              <div>{{ t.dataperm.col_type }}：{{ scheme?.source_type === 'k3cloud' ? t.dataperm.type_k3cloud : isM10 ? t.dataperm.type_m10cloud : t.dataperm.type_datasource }}</div>
              <div class="col-span-2 truncate">{{ t.dataperm.col_source }}：{{ scheme?.ds_name ?? '-' }}</div>
              <div v-if="scheme?.description" class="col-span-2">{{ scheme.description }}</div>
            </div>
          </div>

          <!-- 权限表尚未分析接入警示 -->
          <div
            v-if="deriveBlocked"
            class="rounded-card border border-amber-300 bg-amber-50 px-4 py-3"
          >
            <div class="text-[13px] font-medium text-amber-800">{{ t.dataperm.not_analyzed_title }}</div>
            <div class="mt-1 text-[12px] leading-5 text-amber-700">{{ t.dataperm.not_analyzed_hint }}</div>
          </div>

          <!-- 无同步用户 -->
          <div
            v-if="!deriveBlocked && items.length === 0"
            class="flex flex-col items-center rounded-card border border-line bg-sidebar px-6 py-14"
          >
            <div class="text-body font-medium text-ink">{{ t.dataperm.empty_users_title }}</div>
            <div class="mt-2 max-w-[560px] text-center text-[13px] leading-6 text-ink-secondary">
              {{ t.dataperm.empty_users_text }}
            </div>
          </div>

          <!-- 用户列表 -->
          <template v-else-if="!deriveBlocked">
            <div class="rounded-card border border-line">
              <table class="tbl w-full border-collapse text-[13px]">
                <thead>
                  <tr class="bg-sidebar text-left text-[12px] text-ink-secondary">
                    <th class="px-4 py-2 font-medium">{{ t.dataperm.col_user }}</th>
                    <th class="px-4 py-2 font-medium">{{ t.dataperm.col_name }}</th>
                    <th class="w-16 px-4 py-2 font-medium">{{ t.dataperm.col_status }}</th>
                    <th class="px-4 py-2 font-medium">{{ isM10 ? t.dataperm.col_roles_m10 : t.dataperm.col_roles }}</th>
                    <th class="w-16 px-4 py-2 text-center font-medium">{{ t.dataperm.col_tables }}</th>
                    <th class="w-16 px-4 py-2 text-center font-medium">{{ t.dataperm.col_fields }}</th>
                    <th class="w-16 px-4 py-2 text-center font-medium">{{ t.dataperm.col_rules }}</th>
                    <th class="px-4 py-2 font-medium">{{ t.dataperm.col_datasource }}</th>
                    <th class="w-44 px-4 py-2 text-right font-medium">{{ t.dataperm.col_actions }}</th>
                  </tr>
                </thead>
                <tbody>
                  <template v-for="i in items" :key="i.username">
                    <tr class="border-t border-line align-top">
                      <td class="px-4 py-2.5 font-mono text-[12px]">
                        {{ i.username }}
                        <span
                          v-if="i.ext_id === null"
                          class="ml-1.5 rounded-full bg-sidebar px-1.5 py-0.5 align-middle text-[10px] text-ink-faint"
                        >{{ t.dataperm.no_ext_id }}</span>
                      </td>
                      <td class="px-4 py-2.5">{{ i.name }}</td>
                      <td class="px-4 py-2.5">
                        <span
                          class="rounded-full px-2 py-0.5 text-[11px]"
                          :class="i.status === 'active' ? 'bg-emerald-50 text-emerald-700' : 'bg-sidebar text-ink-faint'"
                        >{{ statusText(i.status) }}</span>
                      </td>
                      <td
                        class="max-w-[200px] truncate px-4 py-2.5 text-[12px] text-ink-secondary"
                        :title="rolesLine(i)"
                      >
                        {{ rolesLine(i) }}
                      </td>
                      <td class="px-4 py-2.5 text-center font-mono text-[12px]">{{ i.table_count }}</td>
                      <td class="px-4 py-2.5 text-center font-mono text-[12px]">{{ i.field_count }}</td>
                      <td class="px-4 py-2.5 text-center font-mono text-[12px]">{{ i.rule_count }}</td>
                      <td class="px-4 py-2.5">
                        <template v-if="i.datasource">
                          <div class="font-mono text-[11px] text-ink">{{ i.datasource.name }}</div>
                          <div class="text-[11px] text-ink-faint">{{ i.datasource.code }} · {{ t.dataperm.ds_untested }}</div>
                        </template>
                        <span v-else class="text-[12px] text-ink-faint">-</span>
                      </td>
                      <td class="whitespace-nowrap px-4 py-2.5 text-right">
                        <button
                          type="button"
                          class="mr-1 text-[12px] text-ink-secondary transition-colors hover:text-primary"
                          @click="toggleDetail(i.username)"
                        >
                          {{ expanded[i.username] ? t.dataperm.detail_hide : t.dataperm.detail_toggle }}
                        </button>
                        <button
                          type="button"
                          class="rounded-control bg-primary px-3 py-1.5 text-[12px] font-medium text-white transition-colors hover:bg-primary-hover disabled:opacity-60"
                          :disabled="i.ext_id === null || generating[i.username]"
                          @click="onGenerate(i)"
                        >
                          {{
                            generating[i.username]
                              ? t.dataperm.generating
                              : i.datasource
                                ? t.dataperm.regenerate
                                : t.dataperm.generate
                          }}
                        </button>
                      </td>
                    </tr>
                    <tr v-if="expanded[i.username]" class="border-t border-line bg-sidebar">
                      <td colspan="9" class="px-6 py-4">
                        <div class="flex flex-col gap-3 text-[12px]">
                          <!-- 功能授权 · 表单与可查表 -->
                          <div>
                            <div class="mb-1.5 font-medium text-ink">{{ t.dataperm.detail_forms_title }}</div>
                            <div v-if="i.form_count === 0" class="text-ink-faint">{{ isM10 ? t.dataperm.pages_none_m10 : t.dataperm.roles_none }}</div>
                            <div
                              v-for="f in i.forms"
                              :key="f.form_id"
                              class="mb-2 rounded-card border border-line bg-white px-3 py-2"
                            >
                              <div class="flex items-baseline gap-2">
                                <span class="font-medium text-ink">{{ f.form_name ?? f.form_id }}</span>
                                <span class="font-mono text-[11px] text-ink-faint">{{ f.form_id }}</span>
                              </div>
                              <div
                                v-if="f.tables.length > 0"
                                class="mt-1 flex flex-wrap gap-x-3 gap-y-0.5 font-mono text-[11px] text-ink-secondary"
                              >
                                <span v-for="tb in f.tables" :key="tb">{{ tb }}</span>
                              </div>
                              <div v-else class="mt-1 text-[11px] text-ink-faint">{{ t.dataperm.detail_no_tables }}</div>
                              <div
                                v-if="f.items.length > 0"
                                class="mt-1 flex flex-wrap gap-x-3 gap-y-0.5 text-[11px] text-ink-secondary"
                              >
                                <span v-for="it in f.items" :key="it.name">{{ it.name }}</span>
                              </div>
                              <div v-else class="mt-1 text-[11px] text-ink-faint">{{ t.dataperm.detail_items_none }}</div>
                            </div>
                          </div>
                          <!-- 字段授权（m10cloud=输出字段别名） -->
                          <div>
                            <div class="mb-1.5 font-medium text-ink">
                              {{ isM10 ? t.dataperm.detail_fields_title_m10 : t.dataperm.detail_fields_title }}
                            </div>
                            <div
                              v-if="i.fields.length === 0"
                              class="text-ink-faint"
                            >{{ isM10 ? t.dataperm.detail_fields_none_m10 : t.dataperm.detail_fields_none }}</div>
                            <div v-else-if="isM10" class="flex flex-wrap gap-x-4 gap-y-1">
                              <span
                                v-for="fl in i.fields"
                                :key="`m10-${fl.field}`"
                                class="font-mono text-[11px] text-ink-secondary"
                              >{{ fl.field }}</span>
                            </div>
                            <div v-else class="flex flex-wrap gap-x-4 gap-y-1">
                              <span
                                v-for="fl in i.fields"
                                :key="`${fl.form_id}-${fl.entity}-${fl.field}`"
                                class="font-mono text-[11px] text-ink-secondary"
                              >
                                {{ fl.form_id ?? '-' }} · {{ fl.entity ?? '-' }} · {{ fl.field }}
                                <span class="text-[#157eec]">{{ t.dataperm.detail_field_view }}</span>
                                <span v-if="fl.edit" class="ml-0.5 text-emerald-600">{{ t.dataperm.detail_field_edit }}</span>
                              </span>
                            </div>
                          </div>
                          <!-- 数据规则 -->
                          <div>
                            <div class="mb-1.5 font-medium text-ink">{{ t.dataperm.detail_rules_title }}</div>
                            <div v-if="i.rules.length === 0" class="text-ink-faint">{{ t.dataperm.detail_rules_none }}</div>
                            <div
                              v-for="r in i.rules"
                              :key="`${r.form_id}-${r.name}`"
                              class="text-[11px] text-ink-secondary"
                            >
                              <span class="font-medium">{{ r.name ?? r.form_id }}</span>：
                              <span class="font-mono">{{ r.filter ?? '-' }}</span>
                            </div>
                          </div>
                        </div>
                      </td>
                    </tr>
                  </template>
                </tbody>
              </table>
            </div>
            <div class="text-[11px] text-ink-faint">{{ dsHint }}</div>
          </template>
        </template>
      </div>
    </div>
  </div>
</template>
