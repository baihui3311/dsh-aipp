<script setup lang="ts">
/**
 * 视图管理面板（PRD 5.3；契约 7.3）：DS 卡片内展开的视图区。
 * - 已注册表格：视图名 / 中文名 / 说明 / 列数 / 状态 / 注册时间 / 预览·注销
 * - 注册弹窗：视图名输入（前端预校验两段式正则）+「从库扫描」下拉辅助（R3-15，失败不阻塞手工录入）
 *   + 中文名 + 用途说明；服务端 40001 内联报错（如「库中未找到该视图」「该视图已注册」）
 * - 注销二次确认（软删 D3-8，注销后预览 40401）；「显示已注销」含历史供审计对照
 * 文案全部来自 texts.json（UI 框架层常量，JSON 豁免硬编码扫描同 mock 数据口径）。
 */
import { computed, reactive, ref } from 'vue'
import { ApiError, BIZ } from '../../api/http'
import { dsErrorText, useDatasourceStore } from '../../stores/datasource'
import { useToast } from '../../composables/useToast'
import texts from './texts.json'
import type { DsViewItem } from '../../types'

const store = useDatasourceStore()
const toast = useToast()
const t = texts

/** 注册弹窗态 */
const registerOpen = ref(false)
const regForm = reactive({ view_name: '', display_name: '', description: '' })
const regError = ref('')
const submitting = ref(false)
/** 从库扫描下拉态（null=未扫描） */
const scanNames = ref<string[] | null>(null)
const scanLoading = ref(false)
const scanFailed = ref(false)
/** 注销二次确认进行中的视图 id */
const confirmingUnregisterId = ref<number | null>(null)
const unregistering = ref(false)

/** 两段式视图名（D3-5① 前端预校验，与服务端正则同口径；仅 SQL 类型） */
const VIEW_NAME_RE = /^[A-Za-z_][A-Za-z0-9_]{0,127}(\.[A-Za-z_][A-Za-z0-9_]{0,127})?$/
/** api 端点路径（多类型批次 2026-09-23，与 API_PATH_PATTERN 同口径） */
const API_PATH_RE = /^\/?[A-Za-z0-9_][A-Za-z0-9_\-./]*(\?[A-Za-z0-9_\-%.=*&]*)?$/

/** 当前展开数据源的类型（api=端点路径；SQL=两段式视图名） */
const dsType = computed(
  () => store.items.find((i) => i.id === store.viewsForId)?.type ?? 'mssql',
)
const isApiDs = computed(() => dsType.value === 'api')

function columnCount(v: DsViewItem): string {
  return v.columns ? String(v.columns.length) : t.views.columns_unknown
}

function formatTime(iso: string): string {
  const ts = new Date(iso).getTime()
  return Number.isNaN(ts) ? '' : new Date(ts).toLocaleString()
}

function openRegister(): void {
  regForm.view_name = ''
  regForm.display_name = ''
  regForm.description = ''
  regError.value = ''
  scanNames.value = null
  scanFailed.value = false
  registerOpen.value = true
}

async function onScan(): Promise<void> {
  if (scanLoading.value) return
  scanLoading.value = true
  scanFailed.value = false
  try {
    const r = await store.scanLibraryViews()
    scanNames.value = r.view_names
    scanFailed.value = r.scan_error === true
  } catch {
    // 扫描失败不阻塞手工录入（R3-15）
    scanNames.value = []
    scanFailed.value = true
  } finally {
    scanLoading.value = false
  }
}

async function submitRegister(): Promise<void> {
  const viewName = regForm.view_name.trim()
  const displayName = regForm.display_name.trim()
  if (viewName.length === 0) {
    regError.value = t.views.v_view_name_required
    return
  }
  if (isApiDs.value) {
    // api 类型：登记的是端点路径，注册时服务端会实测拉取一次生成列快照
    if (!API_PATH_RE.test(viewName)) {
      regError.value = t.views.v_view_name_pattern_api
      return
    }
  } else if (!VIEW_NAME_RE.test(viewName)) {
    regError.value = t.views.v_view_name_pattern
    return
  }
  if (displayName.length === 0) {
    regError.value = t.views.v_display_name_required
    return
  }
  submitting.value = true
  regError.value = ''
  try {
    await store.register({
      view_name: viewName,
      display_name: displayName,
      description: regForm.description.trim(),
    })
    toast.show(t.views.register_success, 'success')
    registerOpen.value = false
  } catch (e) {
    // 40001 内联明细（视图不存在/重名/格式等服务端校验口径）；其余按 code 分支 toast
    if (e instanceof ApiError && e.code === BIZ.BAD_REQUEST) {
      regError.value = e.message
    } else {
      toast.show(dsErrorText(e instanceof ApiError ? e.code : -1), 'error')
    }
  } finally {
    submitting.value = false
  }
}

async function confirmUnregister(v: DsViewItem): Promise<void> {
  if (unregistering.value) return
  unregistering.value = true
  try {
    await store.unregister(v.id)
    confirmingUnregisterId.value = null
    toast.show(t.views.unregister_success, 'success')
  } catch (e) {
    toast.show(dsErrorText(e instanceof ApiError ? e.code : -1), 'error')
  } finally {
    unregistering.value = false
  }
}

function onPreview(v: DsViewItem): void {
  if (store.viewsForId === null) return
  store.openPreview(store.viewsForId, v)
}
</script>

<template>
  <div class="rounded-card border border-line bg-sidebar/60 p-3">
    <!-- 面板头：标题 + 显示已注销 + 注册按钮 -->
    <div class="flex items-center gap-3">
      <span class="text-[13px] font-medium text-ink">{{ t.views.title }}</span>
      <label class="flex cursor-pointer items-center gap-1 text-[12px] text-ink-faint">
        <input
          type="checkbox"
          class="accent-primary"
          :checked="store.includeHistory"
          @change="store.toggleHistory()"
        />
        {{ t.views.include_history }}
      </label>
      <div class="flex-1"></div>
      <button
        type="button"
        class="rounded-control bg-primary px-3 py-1.5 text-[12px] font-medium text-white transition-colors hover:bg-primary-hover"
        @click="openRegister"
      >
        {{ t.views.btn_register }}
      </button>
    </div>

    <!-- 加载态 -->
    <div v-if="store.viewsLoading" class="py-6 text-center text-[12px] text-ink-faint">
      {{ t.views.loading }}
    </div>

    <!-- 空态 -->
    <div v-else-if="store.views.length === 0" class="py-6 text-center text-[12px] text-ink-faint">
      {{ t.views.empty }}
    </div>

    <!-- 已注册表格 -->
    <div v-else class="mt-2 overflow-x-auto">
      <table class="w-full border-collapse text-[12px]">
        <thead>
          <tr class="text-left text-ink-faint">
            <th class="px-2 py-1.5 font-medium">{{ t.views.col_view_name }}</th>
            <th class="px-2 py-1.5 font-medium">{{ t.views.col_display_name }}</th>
            <th class="px-2 py-1.5 font-medium">{{ t.views.col_description }}</th>
            <th class="px-2 py-1.5 font-medium">{{ t.views.col_columns }}</th>
            <th class="px-2 py-1.5 font-medium">{{ t.views.col_status }}</th>
            <th class="px-2 py-1.5 font-medium">{{ t.views.col_registered_at }}</th>
            <th class="px-2 py-1.5 font-medium">{{ t.views.col_actions }}</th>
          </tr>
        </thead>
        <tbody>
          <template v-for="v in store.views" :key="v.id">
            <tr class="border-t border-line text-ink">
              <td class="px-2 py-2 font-mono">{{ v.view_name }}</td>
              <td class="px-2 py-2">{{ v.display_name }}</td>
              <td class="max-w-[160px] truncate px-2 py-2 text-ink-secondary">{{ v.description ?? '-' }}</td>
              <td class="px-2 py-2">{{ columnCount(v) }}</td>
              <td class="px-2 py-2">
                <span
                  class="rounded-full px-2 py-0.5 text-[11px]"
                  :class="v.status === 'active' ? 'bg-[#ecfdf3] text-[#12805c]' : 'bg-muted text-ink-faint'"
                >
                  {{ v.status === 'active' ? t.views.status_active : t.views.status_unregistered }}
                </span>
              </td>
              <td class="whitespace-nowrap px-2 py-2 text-ink-faint">{{ formatTime(v.registered_at) }}</td>
              <td class="whitespace-nowrap px-2 py-2">
                <template v-if="v.status === 'active'">
                  <button
                    type="button"
                    class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-white hover:text-primary"
                    @click="onPreview(v)"
                  >
                    {{ t.views.btn_preview }}
                  </button>
                  <button
                    type="button"
                    class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-white hover:text-[#c0342b]"
                    @click="confirmingUnregisterId = v.id"
                  >
                    {{ t.views.btn_unregister }}
                  </button>
                </template>
                <span v-else class="text-ink-faint">-</span>
              </td>
            </tr>
            <!-- 注销二次确认行 -->
            <tr v-if="confirmingUnregisterId === v.id">
              <td colspan="7" class="px-2 py-2">
                <div class="flex items-center gap-3 rounded-control border border-[#f5c2c7] bg-[#fef2f2] px-3 py-2">
                  <span class="flex-1 text-[12px] text-[#c0342b]">{{ t.views.unregister_confirm_text }}</span>
                  <button
                    type="button"
                    class="rounded-control bg-[#c0342b] px-3 py-1 text-[12px] font-medium text-white hover:bg-[#c0342b] disabled:opacity-60"
                    :disabled="unregistering"
                    @click="confirmUnregister(v)"
                  >
                    {{ t.views.unregister_confirm_yes }}
                  </button>
                  <button
                    type="button"
                    class="rounded-control border border-line bg-white px-3 py-1 text-[12px] text-ink-secondary hover:bg-sidebar"
                    @click="confirmingUnregisterId = null"
                  >
                    {{ t.views.unregister_confirm_no }}
                  </button>
                </div>
              </td>
            </tr>
          </template>
        </tbody>
      </table>
    </div>

    <!-- 注册弹窗 -->
    <template v-if="registerOpen">
      <div class="fixed inset-0 z-40 bg-black/30" @click="registerOpen = false"></div>
      <div class="fixed left-1/2 top-1/2 z-50 w-[440px] -translate-x-1/2 -translate-y-1/2 rounded-card bg-white p-5 shadow-pop">
        <div class="text-title text-ink">{{ t.views.register_title }}</div>
        <div class="mt-4 flex flex-col gap-4">
          <!-- 视图名 + 从库扫描 -->
          <div class="flex flex-col gap-1">
            <span class="text-[12px] font-medium text-ink-secondary">{{ t.views.field_view_name }}</span>
            <div class="flex gap-2">
              <input
                v-model="regForm.view_name"
                type="text"
                maxlength="260"
                :placeholder="isApiDs ? t.views.view_name_placeholder_api : t.views.view_name_placeholder"
                class="min-w-0 flex-1 rounded-control border border-line px-3 py-2 font-mono text-body text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
              />
              <!-- api 类型无库内视图可扫描（扫描语义仅 SQL 类型），隐藏扫描钮 -->
              <button
                v-if="!isApiDs"
                type="button"
                class="shrink-0 rounded-control border border-line bg-white px-3 py-2 text-[12px] text-ink-secondary transition-colors hover:border-primary hover:text-primary disabled:opacity-50"
                :disabled="scanLoading"
                @click="onScan"
              >
                {{ scanLoading ? t.views.scan_loading : t.views.btn_scan }}
              </button>
            </div>
            <!-- 扫描结果下拉 -->
            <select
              v-if="scanNames !== null && scanNames.length > 0"
              class="rounded-control border border-line bg-white px-3 py-2 font-mono text-body text-ink outline-none focus:border-primary"
              :value="regForm.view_name"
              @change="regForm.view_name = ($event.target as HTMLSelectElement).value"
            >
              <option value="" disabled>{{ t.views.scan_pick_placeholder }}</option>
              <option v-for="name in scanNames" :key="name" :value="name">{{ name }}</option>
            </select>
            <span v-if="scanNames !== null && scanNames.length === 0 && !scanFailed" class="text-[11px] text-ink-faint">
              {{ t.views.scan_empty }}
            </span>
            <span v-if="scanFailed" class="text-[11px] text-[#c0342b]">{{ t.views.scan_error_hint }}</span>
            <span class="text-[11px] text-ink-faint">{{ isApiDs ? t.views.view_name_hint_api : t.views.view_name_hint }}</span>
          </div>

          <!-- 中文名 -->
          <label class="flex flex-col gap-1">
            <span class="text-[12px] font-medium text-ink-secondary">{{ t.views.field_display_name }}</span>
            <input
              v-model="regForm.display_name"
              type="text"
              maxlength="128"
              :placeholder="t.views.display_name_placeholder"
              class="rounded-control border border-line px-3 py-2 text-body text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
            />
          </label>

          <!-- 用途说明 -->
          <label class="flex flex-col gap-1">
            <span class="text-[12px] font-medium text-ink-secondary">{{ t.views.field_description }}</span>
            <textarea
              v-model="regForm.description"
              rows="2"
              maxlength="500"
              :placeholder="t.views.description_placeholder"
              class="resize-none rounded-control border border-line px-3 py-2 text-body text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
            ></textarea>
          </label>

          <!-- 校验/服务端 40001 内联明细 -->
          <div v-if="regError" class="rounded-control border border-[#f5c2c7] bg-[#fef2f2] px-3 py-2 text-[12px] text-[#c0342b]">
            {{ regError }}
          </div>
        </div>

        <div class="mt-5 flex items-center justify-end gap-2">
          <button
            type="button"
            class="rounded-control border border-line bg-white px-4 py-2 text-[13px] text-ink-secondary transition-colors hover:bg-sidebar"
            @click="registerOpen = false"
          >
            {{ t.drawer.btn_cancel }}
          </button>
          <button
            type="button"
            class="rounded-control bg-primary px-5 py-2 text-[13px] font-medium text-white transition-colors hover:bg-primary-hover disabled:opacity-60"
            :disabled="submitting"
            @click="submitRegister"
          >
            {{ submitting ? t.views.submitting : t.views.btn_submit }}
          </button>
        </div>
      </div>
    </template>
  </div>
</template>
