<script setup lang="ts">
/**
 * 同步方案详情页（迭代 15 / 030，挂 sync:manage，路由 /dev/sync/users/:id）。
 * 两步同步流：
 * - 第一步「拉取用户」：previewSyncScheme 从来源系统取用户仅展示不写入；
 *   行内标注 平台已有/新用户 与 跳过（内设/空账号不可勾选），支持全选可同步行；
 * - 第二步「同步所选」：runSyncScheme 仅同步勾选账号，回显 created/updated/skipped；
 * - 已同步名单：listSyncSchemeUsers（source=方案编码）。
 * 文案来自 components/sync/texts.json（JSON 豁免硬编码扫描）。
 */
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ApiError } from '../api/http'
import { listSyncSchemeUsers, listSyncSchemes, previewSyncScheme, runSyncScheme } from '../api/sync'
import { syncErrorText, syncTexts as t, syncToastText } from '../components/sync/syncShared'
import { useToast } from '../composables/useToast'
import ToggleSwitch from '../components/common/ToggleSwitch.vue'
import type { SyncK3RunOut, SyncK3UserItem, SyncSchemeItem, SyncSchemePreviewItem } from '../types'
import PageHead from '../components/page/PageHead.vue'

const route = useRoute()
const router = useRouter()
const toast = useToast()

const schemeId = Number(route.params.id)

const scheme = ref<SyncSchemeItem | null>(null)
const loaded = ref(false)
const loadErrorCode = ref<number | null>(null)

// ---- 第一步：拉取预览 ----
const previewItems = ref<SyncSchemePreviewItem[]>([])
const previewTotal = ref(0)
const previewFetched = ref(false)
const previewLoading = ref(false)

// ---- 勾选态（仅可同步行） ----
const selected = ref<Record<string, boolean>>({})

// ---- 第二步：同步结果 ----
const syncing = ref(false)
const result = ref<SyncK3RunOut | null>(null)

/**
 * 分步条（第 13 期，设计稿 P23）：1 预览 → 2 选择 → 3 执行。
 * 步骤由状态推导而非单独维护游标——重新拉取预览即自然回到第 1 步（每步可回退），
 * 不会出现"游标停在第 3 步但数据已失效"的错位。
 */
const currentStep = computed(() => (result.value !== null ? 3 : previewFetched.value ? 2 : 1))
const stepLabels = computed(() => [
  { n: 1, label: t.detail.step_preview },
  { n: 2, label: t.detail.step_select },
  { n: 3, label: t.detail.step_run },
])

// ---- 已同步名单 ----
const roster = ref<SyncK3UserItem[]>([])
const rosterLoading = ref(false)
const rosterLoaded = ref(false)

const syncable = computed(() => previewItems.value.filter((i) => !i.skip && i.username))
const selectedCount = computed(
  () => syncable.value.filter((i) => selected.value[i.username]).length,
)
const allSelected = computed(
  () => syncable.value.length > 0 && selectedCount.value === syncable.value.length,
)

function statusText(s: string | null): string {
  if (s === 'disabled') return t.scheme.status_disabled
  if (s === 'active') return t.scheme.status_active
  return '-'
}

function sourceLine(s: SyncSchemeItem): string {
  if (s.source_type === 'k3cloud') return t.scheme.source_k3cloud_hint
  if (s.source_type === 'm10cloud') return t.scheme.source_m10cloud_hint
  return `${s.ds_name ?? '-'} · ${s.object_name ?? '-'}`
}

function typeText(sourceType: string): string {
  if (sourceType === 'k3cloud') return t.scheme.type_k3cloud
  if (sourceType === 'm10cloud') return t.scheme.type_m10cloud
  return t.scheme.type_datasource
}

function selectedCountText(): string {
  return t.detail.selected_count.replace('{n}', String(selectedCount.value))
}

async function loadScheme(): Promise<void> {
  try {
    const items = (await listSyncSchemes()).items
    scheme.value = items.find((s) => s.id === schemeId) ?? null
    loaded.value = true
    loadErrorCode.value = null
  } catch (e) {
    loadErrorCode.value = e instanceof ApiError ? e.code : -1
  }
}

async function fetchPreview(): Promise<void> {
  if (previewLoading.value) return
  previewLoading.value = true
  selected.value = {}
  result.value = null
  try {
    const out = await previewSyncScheme(schemeId)
    previewItems.value = out.items
    previewTotal.value = out.total
    previewFetched.value = true
    if (out.scheme) scheme.value = out.scheme
  } catch (e) {
    toast.show(syncToastText(e), 'error')
  } finally {
    previewLoading.value = false
  }
}

function toggle(i: SyncSchemePreviewItem): void {
  if (i.skip || !i.username) return
  selected.value[i.username] = !selected.value[i.username]
}

function toggleAll(): void {
  const next = !allSelected.value
  const sel: Record<string, boolean> = {}
  if (next) for (const i of syncable.value) sel[i.username] = true
  selected.value = sel
}

async function onSyncSelected(): Promise<void> {
  const usernames = syncable.value.filter((i) => selected.value[i.username]).map((i) => i.username)
  if (usernames.length === 0 || syncing.value) return
  syncing.value = true
  try {
    result.value = await runSyncScheme(schemeId, usernames)
    toast.show(t.detail.sync_success, 'success')
    void loadScheme()
    void fetchRoster()
  } catch (e) {
    toast.show(syncToastText(e), 'error')
  } finally {
    syncing.value = false
  }
}

async function fetchRoster(): Promise<void> {
  rosterLoading.value = true
  try {
    roster.value = (await listSyncSchemeUsers(schemeId)).items
    rosterLoaded.value = true
  } catch (e) {
    toast.show(syncToastText(e), 'error')
  } finally {
    rosterLoading.value = false
  }
}

onMounted(() => {
  void loadScheme()
  void fetchRoster()
})
</script>

<template>
  <div class="flex flex-1 flex-col overflow-hidden bg-white">
    <!-- 顶栏：返回 + 方案名 -->
    <PageHead :title="scheme?.name ?? '…'" :desc="scheme ? sourceLine(scheme) : ''">
      <template #back>
        <button
          type="button"
          class="shrink-0 rounded-control border border-line px-3 py-1.5 text-[12px] text-ink-secondary transition-colors hover:border-primary hover:text-primary"
          @click="router.push('/dev/sync/users')"
        >
          ← {{ t.detail.back }}
        </button>
      </template>
      <template v-if="scheme?.built_in" #meta>
        <span class="shrink-0 rounded-full bg-[#eff6ff] px-1.5 py-0.5 text-[10px] text-[#157eec]">{{ t.scheme.builtin_badge }}</span>
      </template>
    </PageHead>

    <div class="min-h-0 flex-1 overflow-y-auto px-6 py-4">
      <div class="flex w-full flex-col gap-4">
        <!-- 首载失败 -->
        <div v-if="loadErrorCode !== null" class="flex flex-col items-center rounded-card border border-line bg-sidebar py-16">
          <div class="text-body text-ink-secondary">{{ syncErrorText(loadErrorCode) }}</div>
          <button
            type="button"
            class="mt-4 rounded-control border border-line bg-white px-5 py-2 text-[13px] text-ink-secondary transition-colors hover:border-primary hover:text-primary"
            @click="loadScheme"
          >
            {{ t.common.retry }}
          </button>
        </div>

        <template v-else>
          <!-- 方案信息 -->
          <div v-if="scheme" class="rounded-card border border-line px-4 py-3">
            <div class="text-[13px] font-medium text-ink">{{ t.detail.info_title }}</div>
            <div class="mt-2 grid grid-cols-2 gap-x-6 gap-y-1.5 text-[12px] text-ink-secondary">
              <div>{{ t.scheme.col_code }}：<span class="font-mono">{{ scheme.code }}</span></div>
              <div>{{ t.scheme.col_type }}：{{ typeText(scheme.source_type) }}</div>
              <div class="col-span-2 truncate">{{ t.scheme.col_source }}：{{ sourceLine(scheme) }}</div>
              <div v-if="scheme.description" class="col-span-2">{{ scheme.description }}</div>
              <div class="col-span-2 text-[11px] text-ink-faint">{{ t.detail.rules_new }}；{{ t.detail.rules_status }}；{{ t.detail.rules_protect }}</div>
            </div>
          </div>

          <!-- 分步条（P23）：1 预览 → 2 选择 → 3 执行；已完成的步骤可点回第 1 步重拉 -->
          <div class="flex items-center gap-2 rounded-card border border-line bg-white px-4 py-3">
            <template v-for="(s, si) in stepLabels" :key="s.n">
              <button
                type="button"
                class="flex items-center gap-2 rounded-control px-2 py-1 transition-colors"
                :class="currentStep === s.n ? 'bg-muted' : currentStep > s.n ? 'cursor-pointer hover:bg-muted' : 'cursor-default'"
                :disabled="currentStep < s.n"
                @click="s.n === 1 && currentStep > 1 ? fetchPreview() : null"
              >
                <span
                  class="flex h-[20px] w-[20px] items-center justify-center rounded-full text-[11px] font-semibold"
                  :class="currentStep >= s.n ? 'bg-primary text-white' : 'bg-muted text-ink-faint'"
                >{{ s.n }}</span>
                <span class="text-[13px]" :class="currentStep === s.n ? 'font-medium text-ink' : 'text-ink-secondary'">{{ s.label }}</span>
              </button>
              <span v-if="si < 2" class="h-px w-8 shrink-0 bg-line" />
            </template>
            <span class="ml-auto text-[11.5px] text-ink-faint">{{ t.detail.stepper_hint }}</span>
          </div>

          <!-- 第一步 · 拉取用户 -->
          <div class="rounded-card border border-line">
            <div class="flex items-center gap-3 border-b border-line px-4 py-3">
              <div class="text-[13px] font-medium text-ink">{{ t.detail.step1_title }}</div>
              <div class="hidden text-[11px] text-ink-faint lg:block">{{ t.detail.step1_hint }}</div>
              <div class="flex-1"></div>
              <button
                type="button"
                class="rounded-control bg-primary px-3.5 py-1.5 text-[12px] font-medium text-white transition-colors hover:bg-primary-hover disabled:opacity-60"
                :disabled="previewLoading"
                @click="fetchPreview"
              >
                {{ previewLoading ? t.detail.fetching : previewFetched ? t.detail.refetch : t.detail.fetch_button }}
              </button>
            </div>

            <div v-if="!previewFetched && !previewLoading" class="px-4 py-10 text-center text-body text-ink-faint">
              {{ t.detail.preview_empty }}
            </div>

            <template v-else>
              <div class="flex items-center gap-3 px-4 py-2 text-[12px] text-ink-secondary">
                <label class="flex cursor-pointer items-center gap-1.5">
                  <input type="checkbox" :checked="allSelected" @change="toggleAll" />
                  {{ t.detail.select_all }}
                </label>
                <div>{{ selectedCountText() }}</div>
                <div class="flex-1"></div>
                <div>{{ t.detail.preview_total }} {{ previewTotal }}</div>
              </div>
              <table class="tbl w-full border-collapse text-[13px]">
                <thead>
                  <tr class="bg-sidebar text-left text-[12px] text-ink-secondary">
                    <th class="w-10 px-4 py-2"></th>
                    <th class="px-4 py-2 font-medium">{{ t.scheme.col_user }}</th>
                    <th class="px-4 py-2 font-medium">{{ t.scheme.col_name2 }}</th>
                    <th class="w-20 px-4 py-2 font-medium">{{ t.scheme.col_status }}</th>
                    <th class="w-24 px-4 py-2 font-medium">{{ t.scheme.col_ext_id }}</th>
                    <th class="w-24 px-4 py-2 font-medium">{{ t.detail.col_exists }}</th>
                  </tr>
                </thead>
                <tbody>
                  <tr
                    v-for="i in previewItems"
                    :key="`${i.username}-${i.ext_id}`"
                    class="border-t border-line"
                    :class="i.skip ? 'cursor-not-allowed text-ink-faint' : 'cursor-pointer hover:bg-sidebar'"
                    @click="toggle(i)"
                  >
                    <td class="px-4 py-2">
                      <!-- 行首用开关表达「是否执行」（P23），不用复选框 -->
                      <ToggleSwitch
                        :model-value="!!selected[i.username]"
                        :disabled="i.skip"
                        @update:model-value="toggle(i)"
                        @click.stop
                      />
                    </td>
                    <td class="px-4 py-2 font-mono text-[12px]">
                      {{ i.username || '-' }}
                      <span v-if="i.skip" class="ml-1.5 rounded-full bg-sidebar px-1.5 py-0.5 align-middle text-[10px] text-ink-faint">{{ t.detail.skip_badge }}</span>
                    </td>
                    <td class="px-4 py-2">{{ i.name || '-' }}</td>
                    <td class="px-4 py-2 text-ink-secondary">{{ statusText(i.status) }}</td>
                    <td class="whitespace-nowrap px-4 py-2 font-mono text-[12px] text-ink-secondary">{{ i.ext_id ?? '-' }}</td>
                    <td class="px-4 py-2">
                      <span :class="i.exists ? 'text-[#157eec]' : 'text-emerald-600'">
                        {{ i.exists ? t.detail.exists_yes : t.detail.exists_no }}
                      </span>
                    </td>
                  </tr>
                </tbody>
              </table>
            </template>
          </div>

          <!-- 第二步 · 同步所选 -->
          <div class="rounded-card border border-line px-4 py-3">
            <div class="flex items-center gap-3">
              <div class="text-[13px] font-medium text-ink">{{ t.detail.step2_title }}</div>
              <div class="text-[12px] text-ink-secondary">{{ selectedCountText() }}</div>
              <div class="flex-1"></div>
              <button
                type="button"
                class="rounded-control bg-primary px-4 py-2 text-[13px] font-medium text-white transition-colors hover:bg-primary-hover disabled:opacity-60"
                :disabled="selectedCount === 0 || syncing"
                @click="onSyncSelected"
              >
                {{ syncing ? t.detail.syncing : t.detail.sync_selected }}
              </button>
            </div>
            <div v-if="result" class="mt-3 rounded-card bg-sidebar px-3 py-2.5 text-[12px] text-ink-secondary">
              <div class="flex gap-4">
                <span>{{ t.detail.result_total }} {{ result.total }}</span>
                <span class="text-emerald-600">{{ t.detail.result_created }} {{ result.created }}</span>
                <span>{{ t.detail.result_updated }} {{ result.updated }}</span>
                <span>{{ t.detail.result_skipped }} {{ result.skipped }}</span>
              </div>
              <div v-if="result.items.length > 0" class="mt-1.5 flex flex-wrap gap-x-3 gap-y-0.5 font-mono text-[11px]">
                <span v-for="it in result.items" :key="it.username" :title="it.action">
                  {{ it.username }}（{{ it.action }}）
                </span>
              </div>
            </div>
          </div>

          <!-- 已同步名单 -->
          <div class="rounded-card border border-line">
            <div class="flex items-center gap-3 border-b border-line px-4 py-3">
              <div class="text-[13px] font-medium text-ink">{{ t.detail.roster_title }}</div>
              <div class="text-[12px] text-ink-faint">{{ roster.length }}</div>
            </div>
            <div v-if="rosterLoaded && roster.length === 0" class="px-4 py-10 text-center text-body text-ink-faint">
              {{ t.detail.roster_empty }}
            </div>
            <table v-else class="tbl w-full border-collapse text-[13px]">
              <thead>
                <tr class="bg-sidebar text-left text-[12px] text-ink-secondary">
                  <th class="px-4 py-2 font-medium">{{ t.scheme.col_user }}</th>
                  <th class="px-4 py-2 font-medium">{{ t.scheme.col_name2 }}</th>
                  <th class="w-20 px-4 py-2 font-medium">{{ t.scheme.col_status }}</th>
                  <th class="w-24 px-4 py-2 font-medium">{{ t.scheme.col_ext_id }}</th>
                  <th class="w-44 px-4 py-2 font-medium">{{ t.detail.col_updated }}</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="u in roster" :key="u.id" class="border-t border-line">
                  <td class="px-4 py-2 font-mono text-[12px]">{{ u.username }}</td>
                  <td class="px-4 py-2">{{ u.name }}</td>
                  <td class="px-4 py-2">
                    <span
                      class="rounded-full px-2 py-0.5 text-[11px]"
                      :class="u.status === 'active' ? 'bg-emerald-50 text-emerald-700' : 'bg-sidebar text-ink-faint'"
                    >{{ statusText(u.status) }}</span>
                  </td>
                  <td class="whitespace-nowrap px-4 py-2 font-mono text-[12px] text-ink-secondary">{{ u.ext_id ?? '-' }}</td>
                  <td class="whitespace-nowrap px-4 py-2 text-[12px] text-ink-secondary">{{ u.updated_at ?? t.detail.never }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </template>
      </div>
    </div>
  </div>
</template>
