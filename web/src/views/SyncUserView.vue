<script setup lang="ts">
/**
 * 用户同步页（迭代 15 / 030 改版，挂 sync:manage，路由 /dev/sync/users）。
 * - 方案列表（k3cloud 内置 + 数据源方案）：名称/编码/类型/来源/已同步人数/状态 + 进入/删除
 * - 「新建同步方案」抽屉：来源类型（金蝶云星空内置 / 数据源）→ 数据源选择 →
 *   拉取表清单选对象 → 列映射（账号必填，姓名/状态/内码/停用值选填）
 * - 点方案行进入 /dev/sync/users/:id 详情页执行两步同步
 * 页面文案全部来自 components/sync/texts.json（JSON 豁免硬编码扫描，同 kb 口径）。
 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { listDatasources, listTables, previewTable } from '../api/datasources'
import { ApiError } from '../api/http'
import { createSyncScheme, deleteSyncScheme, listSyncSchemes } from '../api/sync'
import { syncErrorText, syncTexts as t, syncToastText } from '../components/sync/syncShared'
import { useToast } from '../composables/useToast'
import type { DatasourceItem, DsTableItem, SyncSchemeItem } from '../types'
import PageHead from '../components/page/PageHead.vue'

const router = useRouter()
const toast = useToast()

const schemes = ref<SyncSchemeItem[]>([])
const loaded = ref(false)
const loading = ref(false)
const loadErrorCode = ref<number | null>(null)

// ---- 新建方案抽屉态 ----
const drawerOpen = ref(false)
const creating = ref(false)
const formName = ref('')
const formCode = ref('')
const formDesc = ref('')
const formSourceType = ref<'k3cloud' | 'datasource'>('k3cloud')
const datasources = ref<DatasourceItem[]>([])
const dsLoading = ref(false)
const formDsId = ref<number | null>(null)
const tables = ref<DsTableItem[]>([])
const tablesLoading = ref(false)
const tablesFetched = ref(false)
const formObject = ref('')
const columns = ref<string[]>([])
const formMap = ref({ username: '', name: '', status: '', ext_id: '', disabled_value: '' })

const isDs = computed(() => formSourceType.value === 'datasource')
const canSubmit = computed(
  () =>
    formName.value.trim().length > 0 &&
    formCode.value.trim().length >= 2 &&
    (!isDs.value ||
      (formDsId.value !== null &&
        formObject.value.trim().length > 0 &&
        formMap.value.username.trim().length > 0)),
)

async function fetchSchemes(): Promise<void> {
  loading.value = true
  try {
    schemes.value = (await listSyncSchemes()).items
    loaded.value = true
    loadErrorCode.value = null
  } catch (e) {
    loadErrorCode.value = e instanceof ApiError ? e.code : -1
  } finally {
    loading.value = false
  }
}

async function openDrawer(): Promise<void> {
  drawerOpen.value = true
  formSourceType.value = 'k3cloud'
  formName.value = ''
  formCode.value = ''
  formDesc.value = ''
  formObject.value = ''
  formMap.value = { username: '', name: '', status: '', ext_id: '', disabled_value: '' }
  tables.value = []
  tablesFetched.value = false
  columns.value = []
  if (datasources.value.length === 0) {
    dsLoading.value = true
    try {
      datasources.value = (await listDatasources()).items
    } catch {
      /* 数据源清单失败不阻塞内置类型创建 */
    } finally {
      dsLoading.value = false
    }
  }
}

async function fetchTables(): Promise<void> {
  if (formDsId.value === null || tablesLoading.value) return
  tablesLoading.value = true
  try {
    tables.value = (await listTables(formDsId.value)).tables
    tablesFetched.value = true
  } catch (e) {
    toast.show(syncToastText(e), 'error')
  } finally {
    tablesLoading.value = false
  }
}

async function onPickObject(): Promise<void> {
  columns.value = []
  formMap.value = { username: '', name: '', status: '', ext_id: '', disabled_value: '' }
  if (formDsId.value === null || !formObject.value) return
  try {
    const pv = await previewTable(formDsId.value, formObject.value, 1)
    columns.value = pv.columns.map((c) => c.name)
  } catch (e) {
    toast.show(syncToastText(e), 'error')
  }
}

async function onSubmit(): Promise<void> {
  if (!canSubmit.value || creating.value) return
  creating.value = true
  try {
    const created = await createSyncScheme({
      name: formName.value.trim(),
      code: formCode.value.trim(),
      description: formDesc.value.trim() || null,
      source_type: formSourceType.value,
      datasource_id: isDs.value ? formDsId.value : null,
      object_name: isDs.value ? formObject.value.trim() : null,
      column_map: isDs.value
        ? {
            username: formMap.value.username,
            ...(formMap.value.name ? { name: formMap.value.name } : {}),
            ...(formMap.value.status ? { status: formMap.value.status } : {}),
            ...(formMap.value.ext_id ? { ext_id: formMap.value.ext_id } : {}),
            ...(formMap.value.disabled_value ? { disabled_value: formMap.value.disabled_value } : {}),
          }
        : null,
    })
    drawerOpen.value = false
    toast.show(t.scheme.form_success, 'success')
    router.push(`/dev/sync/users/${created.id}`)
  } catch (e) {
    toast.show(syncToastText(e), 'error')
  } finally {
    creating.value = false
  }
}

async function onDelete(s: SyncSchemeItem): Promise<void> {
  if (s.built_in) return
  const msg = t.scheme.delete_confirm.replace('{name}', s.name)
  if (!window.confirm(msg)) return
  try {
    await deleteSyncScheme(s.id)
    toast.show(t.scheme.delete_success, 'success')
    void fetchSchemes()
  } catch (e) {
    toast.show(syncToastText(e), 'error')
  }
}

function enter(s: SyncSchemeItem): void {
  router.push(`/dev/sync/users/${s.id}`)
}

function sourceText(s: SyncSchemeItem): string {
  if (s.source_type === 'k3cloud') return t.scheme.source_k3cloud_hint
  if (s.source_type === 'm10cloud') return t.scheme.source_m10cloud_hint
  return `${s.ds_name ?? '-'} · ${s.object_name ?? '-'}`
}

function typeText(sourceType: string): string {
  if (sourceType === 'k3cloud') return t.scheme.type_k3cloud
  if (sourceType === 'm10cloud') return t.scheme.type_m10cloud
  return t.scheme.type_datasource
}

onMounted(() => {
  void fetchSchemes()
})
</script>

<template>
  <div class="flex flex-1 flex-col overflow-hidden bg-white">
    <!-- 顶栏：标题 + 新建方案 -->
    <PageHead :title="t.scheme.title" :desc="t.scheme.subtitle">
        <button
          type="button"
          class="rounded-control bg-primary px-4 py-2 text-[13px] font-medium text-white transition-colors hover:bg-primary-hover"
          @click="openDrawer"
        >
          {{ t.scheme.new_button }}
        </button>
    </PageHead>

    <div class="min-h-0 flex-1 overflow-y-auto px-6 py-4">
      <div class="flex w-full flex-col gap-4">
        <!-- 首载失败统一错误面板 -->
        <div
          v-if="loadErrorCode !== null"
          class="flex flex-col items-center rounded-card border border-line bg-sidebar py-16"
        >
          <div class="text-body text-ink-secondary">{{ syncErrorText(loadErrorCode) }}</div>
          <button
            type="button"
            class="mt-4 rounded-control border border-line bg-white px-5 py-2 text-[13px] text-ink-secondary transition-colors hover:border-primary hover:text-primary"
            @click="fetchSchemes"
          >
            {{ t.common.retry }}
          </button>
        </div>

        <template v-else>
          <div v-if="loading && !loaded" class="py-12 text-center text-body text-ink-faint">
            {{ t.common.loading }}
          </div>

          <!-- 方案列表 -->
          <div v-else>
            <div class="mb-2 text-[13px] font-medium text-ink">
              {{ t.scheme.list_title }}
              <span class="ml-1 text-[12px] font-normal text-ink-faint">{{ schemes.length }}</span>
            </div>
            <div v-if="schemes.length === 0" class="rounded-card border border-line py-12 text-center text-body text-ink-faint">
              {{ t.scheme.list_empty }}
            </div>
            <div v-else class="overflow-hidden rounded-card border border-line">
              <table class="tbl w-full border-collapse text-[13px]">
                <thead>
                  <tr class="bg-sidebar text-left text-[12px] text-ink-secondary">
                    <th class="px-4 py-2.5 font-medium">{{ t.scheme.col_name }}</th>
                    <th class="w-28 px-4 py-2.5 font-medium">{{ t.scheme.col_code }}</th>
                    <th class="w-28 px-4 py-2.5 font-medium">{{ t.scheme.col_type }}</th>
                    <th class="px-4 py-2.5 font-medium">{{ t.scheme.col_source }}</th>
                    <th class="w-20 px-4 py-2.5 font-medium">{{ t.scheme.col_synced }}</th>
                    <th class="w-36 px-4 py-2.5 font-medium"></th>
                  </tr>
                </thead>
                <tbody>
                  <tr
                    v-for="s in schemes"
                    :key="s.id"
                    class="cursor-pointer border-t border-line transition-colors hover:bg-sidebar"
                    @click="enter(s)"
                  >
                    <td class="px-4 py-2.5 font-medium text-ink">
                      {{ s.name }}
                      <span
                        v-if="s.built_in"
                        class="ml-1.5 rounded-full bg-[#eff6ff] px-1.5 py-0.5 align-middle text-[10px] text-[#157eec]"
                      >{{ t.scheme.builtin_badge }}</span>
                    </td>
                    <td class="whitespace-nowrap px-4 py-2.5 font-mono text-[12px] text-ink-secondary">{{ s.code }}</td>
                    <td class="whitespace-nowrap px-4 py-2.5 text-ink-secondary">
                      {{ typeText(s.source_type) }}
                    </td>
                    <td class="max-w-[280px] truncate px-4 py-2.5 text-[12px] text-ink-secondary" :title="sourceText(s)">
                      {{ sourceText(s) }}
                    </td>
                    <td class="whitespace-nowrap px-4 py-2.5 text-ink-secondary">{{ s.synced_count }}</td>
                    <td class="whitespace-nowrap px-4 py-2.5 text-right">
                      <button
                        type="button"
                        class="rounded-control border border-line px-2.5 py-1 text-[12px] text-ink-secondary transition-colors hover:border-primary hover:text-primary"
                        @click.stop="enter(s)"
                      >
                        {{ t.scheme.enter }}
                      </button>
                      <button
                        v-if="!s.built_in"
                        type="button"
                        class="ml-1.5 rounded-control border border-line px-2.5 py-1 text-[12px] text-ink-secondary transition-colors hover:border-red-400 hover:text-red-500"
                        @click.stop="onDelete(s)"
                      >
                        {{ t.scheme.delete }}
                      </button>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>
        </template>
      </div>
    </div>

    <!-- 新建方案抽屉 -->
    <template v-if="drawerOpen">
      <div class="fixed inset-0 z-40 bg-black/30" @click="drawerOpen = false"></div>
      <aside class="drawer">
        <div class="flex items-center justify-between border-b border-line px-5 py-4">
          <div class="text-[15px] font-medium text-ink">{{ t.scheme.form_title }}</div>
          <button type="button" class="text-ink-faint hover:text-ink" @click="drawerOpen = false">✕</button>
        </div>
        <div class="min-h-0 flex-1 overflow-y-auto px-5 py-4">
          <div class="flex flex-col gap-4">
            <label class="flex flex-col gap-1.5">
              <span class="text-[12px] text-ink-secondary">{{ t.scheme.form_name }}</span>
              <input
                v-model="formName"
                type="text"
                :placeholder="t.scheme.form_name_ph"
                class="rounded-control border border-line px-3 py-2 text-[13px] outline-none focus:border-primary"
              />
            </label>
            <label class="flex flex-col gap-1.5">
              <span class="text-[12px] text-ink-secondary">{{ t.scheme.form_code }}</span>
              <input
                v-model="formCode"
                type="text"
                :placeholder="t.scheme.form_code_hint"
                class="rounded-control border border-line px-3 py-2 font-mono text-[13px] outline-none focus:border-primary"
              />
            </label>
            <label class="flex flex-col gap-1.5">
              <span class="text-[12px] text-ink-secondary">{{ t.scheme.form_desc }}</span>
              <input
                v-model="formDesc"
                type="text"
                :placeholder="t.scheme.form_desc_ph"
                class="rounded-control border border-line px-3 py-2 text-[13px] outline-none focus:border-primary"
              />
            </label>

            <div class="flex flex-col gap-1.5">
              <span class="text-[12px] text-ink-secondary">{{ t.scheme.form_source_type }}</span>
              <div class="grid grid-cols-2 gap-2">
                <button
                  type="button"
                  class="rounded-control border px-3 py-2 text-left text-[12px] transition-colors"
                  :class="formSourceType === 'k3cloud' ? 'border-primary bg-[#eff6ff] text-primary' : 'border-line text-ink-secondary hover:border-primary'"
                  @click="formSourceType = 'k3cloud'"
                >
                  {{ t.scheme.form_type_k3cloud }}
                  <div class="mt-0.5 text-[11px] text-ink-faint">{{ t.scheme.form_type_k3cloud_hint }}</div>
                </button>
                <button
                  type="button"
                  class="rounded-control border px-3 py-2 text-left text-[12px] transition-colors"
                  :class="isDs ? 'border-primary bg-[#eff6ff] text-primary' : 'border-line text-ink-secondary hover:border-primary'"
                  @click="formSourceType = 'datasource'"
                >
                  {{ t.scheme.form_type_ds }}
                  <div class="mt-0.5 text-[11px] text-ink-faint">{{ t.scheme.form_type_ds_hint }}</div>
                </button>
              </div>
            </div>

            <template v-if="isDs">
              <div class="flex items-end gap-2">
                <label class="flex min-w-0 flex-1 flex-col gap-1.5">
                  <span class="text-[12px] text-ink-secondary">{{ t.scheme.form_datasource }}</span>
                  <select
                    v-model.number="formDsId"
                    class="rounded-control border border-line px-3 py-2 text-[13px] outline-none focus:border-primary"
                    @change="tables = []; tablesFetched = false; formObject = ''; columns = []"
                  >
                    <option :value="null" disabled>{{ t.scheme.form_ds_ph }}</option>
                    <option v-for="ds in datasources" :key="ds.id" :value="ds.id">
                      {{ ds.name }}（{{ ds.code }}）
                    </option>
                  </select>
                </label>
                <button
                  type="button"
                  class="whitespace-nowrap rounded-control border border-line px-3 py-2 text-[12px] text-ink-secondary transition-colors hover:border-primary hover:text-primary disabled:opacity-50"
                  :disabled="formDsId === null || tablesLoading"
                  @click="fetchTables"
                >
                  {{ tablesLoading ? t.scheme.form_loading_tables : t.scheme.form_load_tables }}
                </button>
              </div>

              <label class="flex flex-col gap-1.5">
                <span class="text-[12px] text-ink-secondary">{{ t.scheme.form_object }}</span>
                <select
                  v-model="formObject"
                  class="rounded-control border border-line px-3 py-2 text-[13px] outline-none focus:border-primary"
                  :disabled="!tablesFetched"
                  @change="onPickObject"
                >
                  <option value="" disabled>{{ tablesFetched ? t.scheme.form_object_ph : t.scheme.form_tables_empty }}</option>
                  <option v-for="tb in tables" :key="tb.name" :value="tb.name">{{ tb.name }}</option>
                </select>
              </label>

              <template v-if="columns.length > 0">
                <div class="rounded-card border border-line bg-sidebar px-3 py-3">
                  <div class="text-[12px] font-medium text-ink">{{ t.scheme.form_map_title }}</div>
                  <div class="mt-2 grid grid-cols-2 gap-2">
                    <label class="flex flex-col gap-1">
                      <span class="text-[11px] text-ink-secondary">{{ t.scheme.form_map_username }}</span>
                      <select v-model="formMap.username" class="rounded-control border border-line px-2 py-1.5 text-[12px]">
                        <option value="" disabled>{{ t.scheme.form_column_ph }}</option>
                        <option v-for="c in columns" :key="c" :value="c">{{ c }}</option>
                      </select>
                    </label>
                    <label class="flex flex-col gap-1">
                      <span class="text-[11px] text-ink-secondary">{{ t.scheme.form_map_name }}</span>
                      <select v-model="formMap.name" class="rounded-control border border-line px-2 py-1.5 text-[12px]">
                        <option value="">{{ t.scheme.form_column_ph }}</option>
                        <option v-for="c in columns" :key="c" :value="c">{{ c }}</option>
                      </select>
                    </label>
                    <label class="flex flex-col gap-1">
                      <span class="text-[11px] text-ink-secondary">{{ t.scheme.form_map_status }}</span>
                      <select v-model="formMap.status" class="rounded-control border border-line px-2 py-1.5 text-[12px]">
                        <option value="">{{ t.scheme.form_column_ph }}</option>
                        <option v-for="c in columns" :key="c" :value="c">{{ c }}</option>
                      </select>
                    </label>
                    <label class="flex flex-col gap-1">
                      <span class="text-[11px] text-ink-secondary">{{ t.scheme.form_map_ext_id }}</span>
                      <select v-model="formMap.ext_id" class="rounded-control border border-line px-2 py-1.5 text-[12px]">
                        <option value="">{{ t.scheme.form_column_ph }}</option>
                        <option v-for="c in columns" :key="c" :value="c">{{ c }}</option>
                      </select>
                    </label>
                    <label class="col-span-2 flex flex-col gap-1">
                      <span class="text-[11px] text-ink-secondary">{{ t.scheme.form_map_disabled_value }}</span>
                      <input
                        v-model="formMap.disabled_value"
                        type="text"
                        class="rounded-control border border-line px-2 py-1.5 text-[12px] outline-none focus:border-primary"
                      />
                    </label>
                  </div>
                  <div class="mt-2 text-[11px] text-ink-faint">{{ t.scheme.form_map_hint }}</div>
                </div>
              </template>
            </template>
          </div>
        </div>
        <div class="flex justify-end gap-2 border-t border-line px-5 py-3">
          <button
            type="button"
            class="rounded-control border border-line px-4 py-2 text-[13px] text-ink-secondary hover:border-primary hover:text-primary"
            @click="drawerOpen = false"
          >
            {{ t.common.cancel }}
          </button>
          <button
            type="button"
            class="rounded-control bg-primary px-4 py-2 text-[13px] font-medium text-white transition-colors hover:bg-primary-hover disabled:opacity-60"
            :disabled="!canSubmit || creating"
            @click="onSubmit"
          >
            {{ creating ? t.scheme.form_creating : t.scheme.form_submit }}
          </button>
        </div>
      </aside>
    </template>
  </div>
</template>
