<script setup lang="ts">
/**
 * 数据权限同步页（迭代 15 / 032 方案制改版，挂 sync:manage，路由 /dev/sync/dataperm）。
 * 两级结构：第一级方案列表（k3cloud 内置 + 数据源型方案），第二级方案明细页
 * （/dev/sync/dataperm/:id）执行授权派生与用户数据源生成。
 * 新建抽屉：对应用户同步方案（数据源型，且编码未被占用）→ 名称/描述/权限数据源
 * （权限数据源可不同于用户同步方案的数据源，默认预填同源）。
 * 文案全部来自 components/sync/texts.json（JSON 豁免硬编码扫描，同 kb 口径）。
 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ApiError } from '../api/http'
import {
  createDataPermScheme,
  deleteDataPermScheme,
  listDataPermSchemes,
  listSyncSchemes,
} from '../api/sync'
import { syncErrorText, syncTexts as t, syncToastText } from '../components/sync/syncShared'
import { useToast } from '../composables/useToast'
import type { DataPermSchemeItem, SyncSchemeItem } from '../types'
import PageHead from '../components/page/PageHead.vue'

const router = useRouter()
const toast = useToast()

const schemes = ref<DataPermSchemeItem[]>([])
const loaded = ref(false)
const loading = ref(false)
const loadErrorCode = ref<number | null>(null)

// ---- 新建方案抽屉态 ----
const drawerOpen = ref(false)
const creating = ref(false)
const syncSchemes = ref<SyncSchemeItem[]>([])
const syncSchemesLoading = ref(false)
const formSyncSchemeCode = ref('')
const formName = ref('')
const formDesc = ref('')
const formDsId = ref<number | null>(null)

/** 数据源型用户同步方案中编码尚未被数据权限方案占用的候选 */
const candidates = computed(() =>
  syncSchemes.value.filter(
    (s) =>
      s.source_type === 'datasource' &&
      !schemes.value.some((p) => p.code === s.code && p.id !== null),
  ),
)

const canSubmit = computed(
  () => formSyncSchemeCode.value !== '' && formName.value.trim().length > 0 && formDsId.value !== null,
)

function onPickSyncScheme(): void {
  const s = syncSchemes.value.find((x) => x.code === formSyncSchemeCode.value)
  if (s) {
    formName.value = `${s.name}数据权限`
    formDsId.value = s.datasource_id
  }
}

async function fetchSchemes(): Promise<void> {
  loading.value = true
  try {
    schemes.value = (await listDataPermSchemes()).items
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
  formSyncSchemeCode.value = ''
  formName.value = ''
  formDesc.value = ''
  formDsId.value = null
  syncSchemesLoading.value = true
  try {
    syncSchemes.value = (await listSyncSchemes()).items
  } catch {
    syncSchemes.value = []
  } finally {
    syncSchemesLoading.value = false
  }
}

async function onSubmit(): Promise<void> {
  if (!canSubmit.value || creating.value) return
  creating.value = true
  try {
    const created = await createDataPermScheme({
      name: formName.value.trim(),
      code: formSyncSchemeCode.value,
      description: formDesc.value.trim() || null,
      source_type: 'datasource',
      datasource_id: formDsId.value,
    })
    drawerOpen.value = false
    toast.show(t.dataperm.form_success, 'success')
    router.push(`/dev/sync/dataperm/${created.id}`)
  } catch (e) {
    toast.show(syncToastText(e), 'error')
  } finally {
    creating.value = false
  }
}

async function onDelete(s: DataPermSchemeItem): Promise<void> {
  if (s.built_in) return
  const msg = t.dataperm.delete_confirm.replace('{name}', s.name)
  if (!window.confirm(msg)) return
  try {
    await deleteDataPermScheme(s.id)
    toast.show(t.dataperm.delete_success, 'success')
    void fetchSchemes()
  } catch (e) {
    toast.show(syncToastText(e), 'error')
  }
}

function enter(s: DataPermSchemeItem): void {
  router.push(`/dev/sync/dataperm/${s.id}`)
}

function sourceText(s: DataPermSchemeItem): string {
  if (s.source_type === 'k3cloud') return t.dataperm.source_k3cloud_hint
  if (s.source_type === 'm10cloud') return t.dataperm.source_m10cloud_hint
  return s.ds_name ?? '-'
}

onMounted(() => {
  void fetchSchemes()
})
</script>

<template>
  <div class="flex flex-1 flex-col overflow-hidden bg-white">
    <!-- 顶栏：标题 + 新建方案 -->
    <PageHead :title="t.dataperm.title" :desc="t.dataperm.subtitle">
        <button
          type="button"
          class="rounded-control bg-primary px-4 py-2 text-[13px] font-medium text-white transition-colors hover:bg-primary-hover"
          @click="openDrawer"
        >
          {{ t.dataperm.new_button }}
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
              {{ t.dataperm.list_title }}
              <span class="ml-1 text-[12px] font-normal text-ink-faint">{{ schemes.length }}</span>
            </div>
            <div
              v-if="schemes.length === 0"
              class="rounded-card border border-line py-12 text-center text-body text-ink-faint"
            >
              {{ t.dataperm.list_empty }}
            </div>
            <div v-else class="overflow-hidden rounded-card border border-line">
              <table class="tbl w-full border-collapse text-[13px]">
                <thead>
                  <tr class="bg-sidebar text-left text-[12px] text-ink-secondary">
                    <th class="px-4 py-2.5 font-medium">{{ t.dataperm.col_name }}</th>
                    <th class="w-28 px-4 py-2.5 font-medium">{{ t.dataperm.col_code }}</th>
                    <th class="w-28 px-4 py-2.5 font-medium">{{ t.dataperm.col_type }}</th>
                    <th class="px-4 py-2.5 font-medium">{{ t.dataperm.col_source }}</th>
                    <th class="w-16 px-4 py-2.5 font-medium">{{ t.dataperm.col_users }}</th>
                    <th class="w-16 px-4 py-2.5 font-medium">{{ t.dataperm.col_generated }}</th>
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
                      >{{ t.dataperm.builtin_badge }}</span>
                    </td>
                    <td class="whitespace-nowrap px-4 py-2.5 font-mono text-[12px] text-ink-secondary">{{ s.code }}</td>
                    <td class="whitespace-nowrap px-4 py-2.5 text-ink-secondary">
                      {{ s.source_type === 'k3cloud' ? t.dataperm.type_k3cloud : s.source_type === 'm10cloud' ? t.dataperm.type_m10cloud : t.dataperm.type_datasource }}
                    </td>
                    <td
                      class="max-w-[260px] truncate px-4 py-2.5 text-[12px] text-ink-secondary"
                      :title="sourceText(s)"
                    >
                      {{ sourceText(s) }}
                    </td>
                    <td class="whitespace-nowrap px-4 py-2.5 text-ink-secondary">{{ s.user_count }}</td>
                    <td class="whitespace-nowrap px-4 py-2.5 text-ink-secondary">{{ s.generated_count }}</td>
                    <td class="whitespace-nowrap px-4 py-2.5 text-right">
                      <button
                        type="button"
                        class="rounded-control border border-line px-2.5 py-1 text-[12px] text-ink-secondary transition-colors hover:border-primary hover:text-primary"
                        @click.stop="enter(s)"
                      >
                        {{ t.dataperm.enter }}
                      </button>
                      <button
                        v-if="!s.built_in"
                        type="button"
                        class="ml-1.5 rounded-control border border-line px-2.5 py-1 text-[12px] text-ink-secondary transition-colors hover:border-red-400 hover:text-red-500"
                        @click.stop="onDelete(s)"
                      >
                        {{ t.dataperm.delete }}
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
          <div class="text-[15px] font-medium text-ink">{{ t.dataperm.form_title }}</div>
          <button type="button" class="text-ink-faint hover:text-ink" @click="drawerOpen = false">✕</button>
        </div>
        <div class="min-h-0 flex-1 overflow-y-auto px-5 py-4">
          <div class="flex flex-col gap-4">
            <label class="flex flex-col gap-1.5">
              <span class="text-[12px] text-ink-secondary">{{ t.dataperm.form_source_scheme }}</span>
              <select
                v-model="formSyncSchemeCode"
                class="rounded-control border border-line px-3 py-2 text-[13px] outline-none focus:border-primary"
                @change="onPickSyncScheme"
              >
                <option value="" disabled>
                  {{ syncSchemesLoading ? t.common.loading : t.dataperm.form_source_scheme_ph }}
                </option>
                <option v-for="s in candidates" :key="s.code" :value="s.code">
                  {{ s.name }}（{{ s.code }}）
                </option>
              </select>
              <span v-if="candidates.length === 0 && !syncSchemesLoading" class="text-[11px] text-ink-faint">
                {{ t.dataperm.form_no_candidates }}
              </span>
              <span v-else class="text-[11px] text-ink-faint">{{ t.dataperm.form_source_scheme_hint }}</span>
            </label>

            <label class="flex flex-col gap-1.5">
              <span class="text-[12px] text-ink-secondary">{{ t.dataperm.form_name }}</span>
              <input
                v-model="formName"
                type="text"
                :placeholder="t.dataperm.form_name_ph"
                class="rounded-control border border-line px-3 py-2 text-[13px] outline-none focus:border-primary"
              />
            </label>

            <label class="flex flex-col gap-1.5">
              <span class="text-[12px] text-ink-secondary">{{ t.dataperm.form_datasource }}</span>
              <select
                v-model.number="formDsId"
                class="rounded-control border border-line px-3 py-2 text-[13px] outline-none focus:border-primary"
              >
                <option :value="null" disabled>{{ t.dataperm.form_ds_ph }}</option>
                <option v-for="s in candidates" :key="s.code" :value="s.datasource_id">
                  {{ s.ds_name }}
                </option>
              </select>
              <span class="text-[11px] text-ink-faint">{{ t.dataperm.form_ds_hint }}</span>
            </label>

            <label class="flex flex-col gap-1.5">
              <span class="text-[12px] text-ink-secondary">{{ t.dataperm.form_desc }}</span>
              <input
                v-model="formDesc"
                type="text"
                :placeholder="t.dataperm.form_desc_ph"
                class="rounded-control border border-line px-3 py-2 text-[13px] outline-none focus:border-primary"
              />
            </label>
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
            {{ creating ? t.dataperm.form_creating : t.dataperm.form_submit }}
          </button>
        </div>
      </aside>
    </template>
  </div>
</template>
