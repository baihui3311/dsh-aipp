<script setup lang="ts">
/**
 * 知识库详情页（迭代 7，路由 /dev/kb/:id；PRD §7.2）。
 * - 头部：库名 + 描述 + 状态徽标 + 操作(编辑·停用/启用)；库信息经 GET /kb/bases 列表定位
 *   （契约 §7.2 无单库 GET 端点，不新增契约外调用）
 * - 三标签页：文档 / 绑定智能体 / 检索测试台
 * - 文档标签页：拖拽上传（pdf/docx/xlsx ≤20MB 前端预校验）/ 五态徽标（待处理·解析中呼吸动画·完成·
 *   失败·等待模型悬浮说明）/ 失败原因首 80 字+展开 / 解析中 5s 轮询 / 重新解析二次确认(40903) / 删除二次确认
 * - 库已停用：提示条 + 文档操作禁用（服务端 40001 兜底）
 * 页面文案全部来自 components/kb/texts.json（JSON 豁免硬编码扫描，白名单注释补记）。
 */
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ApiError } from '../api/http'
import {
  KB_FILE_EXTS,
  KB_FILE_MAX_BYTES,
  deleteKbDoc,
  listKbBases,
  listKbDocs,
  reparseKbDoc,
  toggleKbBase,
  uploadKbDoc,
} from '../api/kb'
import { useToast } from '../composables/useToast'
import { kbErrorText, kbFileSizeText, kbTexts, kbToastText } from '../components/kb/kbShared'
import KbAccessPanel from '../components/kb/KbAccessPanel.vue'
import KbBaseFormDrawer from '../components/kb/KbBaseFormDrawer.vue'
import KbBindingPanel from '../components/kb/KbBindingPanel.vue'
import KbChunkDrawer from '../components/kb/KbChunkDrawer.vue'
import KbDocAccessDrawer from '../components/kb/KbDocAccessDrawer.vue'
import KbSearchPanel from '../components/kb/KbSearchPanel.vue'
import { fmtDateTime, fmtInt } from '../utils/format'
import type { KbBase, KbDoc, KbDocParseStatus } from '../types'
import PageHead from '../components/page/PageHead.vue'

const route = useRoute()
const router = useRouter()
const toast = useToast()
const t = kbTexts

const baseId = Number(route.params.id)

const base = ref<KbBase | null>(null)
const docs = ref<KbDoc[]>([])
const loaded = ref(false)
const loading = ref(false)
const loadErrorCode = ref<number | null>(null)

// 列表页「检索测试」经 ?tab=search 直达检索测试台；非法值落 docs
const qTab = route.query.tab
const activeTab = ref<'docs' | 'bindings' | 'search' | 'access'>(
  qTab === 'search' || qTab === 'bindings' || qTab === 'access' ? qTab : 'docs',
)

/** 上传态 */
const uploading = ref(false)
const dragOver = ref(false)
const fileInput = ref<HTMLInputElement | null>(null)

/** 重新解析/删除二次确认进行中的文档 id */
const reparseConfirmId = ref<number | null>(null)
const deleteConfirmId = ref<number | null>(null)
const reparsing = ref(false)
const deleting = ref(false)

/** 失败原因展开的文档 id 集合 */
const errorExpanded = ref<Set<number>>(new Set())

/** chunk 抽屉目标文档 */
const chunkDoc = ref<KbDoc | null>(null)

/** 054：文档权限抽屉目标文档 */
const docAccessDoc = ref<KbDoc | null>(null)

/** 编辑抽屉 */
const drawerOpen = ref(false)

/** 5s 轮询定时器（解析中文档存在时运转） */
let pollTimer: number | undefined

const ERROR_PREVIEW_LEN = 80

const isDisabled = computed(() => base.value?.status === 'disabled')

/** 054：当前用户对该库的最高 perm（read/write/manage）——非 manage 隐藏全部管理控件 */
const canManage = computed(() => (base.value?.my_perm ?? 'read') === 'manage')

/** 054：文档可见性徽标（继承库级/全员/仅指定角色/仅拥有者与授权） */
function docVisBadge(doc: KbDoc): { text: string; cls: string } {
  if (!doc.visibility_json) {
    return { text: t.docs.vis_inherit, cls: 'bg-[#ecfdf3] text-[#12805c]' }
  }
  try {
    const rule = JSON.parse(doc.visibility_json) as { mode?: string; role_codes?: string[] }
    if (rule.mode === 'all') {
      return { text: t.docs.vis_all, cls: 'bg-[#ecfdf3] text-[#12805c]' }
    }
    if (rule.mode === 'roles' && (rule.role_codes ?? []).length === 0) {
      return { text: t.docs.vis_owner_only, cls: 'bg-[#eef4fe] text-[#1558b0]' }
    }
    return {
      text: `${t.docs.vis_roles}${(rule.role_codes ?? []).length}`,
      cls: 'bg-[#fffbeb] text-[#b25e09]',
    }
  } catch {
    return { text: t.docs.vis_roles, cls: 'bg-[#fffbeb] text-[#b25e09]' }
  }
}

async function fetchBase(): Promise<void> {
  const res = await listKbBases('', 1, 100)
  const found = res.items.find((b) => b.id === baseId)
  if (!found) {
    throw new ApiError(40401, '资源不存在或已被删除', 404)
  }
  base.value = found
}

async function fetchDocs(): Promise<void> {
  const res = await listKbDocs(baseId, 1, 100)
  docs.value = res.items
  syncPolling()
}

async function fetchAll(): Promise<void> {
  loading.value = true
  try {
    await fetchBase()
    await fetchDocs()
    loaded.value = true
    loadErrorCode.value = null
  } catch (e) {
    loadErrorCode.value = e instanceof ApiError ? e.code : -1
  } finally {
    loading.value = false
  }
}

/** 存在 pending/parsing 文档时保持 5s 轮询，否则停表（PRD §7.2） */
function syncPolling(): void {
  const inflight = docs.value.some((d) => d.parse_status === 'pending' || d.parse_status === 'parsing')
  if (inflight && pollTimer === undefined) {
    pollTimer = window.setInterval(() => {
      void fetchDocs().then(() => {
        void fetchBase()
      })
    }, 5000)
  } else if (!inflight && pollTimer !== undefined) {
    window.clearInterval(pollTimer)
    pollTimer = undefined
  }
}

function statusText(status: KbDocParseStatus): string {
  const map: Record<KbDocParseStatus, string> = {
    pending: t.docs.status_pending,
    parsing: t.docs.status_parsing,
    done: t.docs.status_done,
    failed: t.docs.status_failed,
    blocked_model: t.docs.status_blocked_model,
  }
  return map[status]
}

function statusClass(status: KbDocParseStatus): string {
  switch (status) {
    case 'done':
      return 'bg-[#ecfdf3] text-[#12805c]'
    case 'failed':
      return 'bg-[#fef2f2] text-[#c0342b]'
    case 'parsing':
      // 呼吸动画（PRD §7.2：解析中徽标呼吸动画）
      return 'bg-primary-light text-primary animate-pulse'
    case 'blocked_model':
      return 'bg-[#fffaeb] text-[#b25e09]'
    default:
      return 'bg-muted text-ink-faint'
  }
}

// ---------- 上传（拖拽 + 点击；扩展名/20MB 前端预校验，服务端校验链兜底） ----------

function pickFile(): void {
  if (isDisabled.value || uploading.value) return
  fileInput.value?.click()
}

function onFileChange(e: Event): void {
  const input = e.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (file) void doUpload(file)
}

function onDrop(e: DragEvent): void {
  dragOver.value = false
  if (isDisabled.value || uploading.value) return
  const file = e.dataTransfer?.files?.[0]
  if (file) void doUpload(file)
}

/** 前端预校验（40001 场景红字本地文案；服务端 40001 明细直显兜底） */
function prevalidate(file: File): string | null {
  const ext = file.name.includes('.') ? file.name.split('.').pop()!.toLowerCase() : ''
  if (!(KB_FILE_EXTS as readonly string[]).includes(ext)) return t.errors['40001_ext']
  if (file.size > KB_FILE_MAX_BYTES) return t.errors['40001_size']
  return null
}

async function doUpload(file: File): Promise<void> {
  const err = prevalidate(file)
  if (err !== null) {
    toast.show(err, 'error')
    return
  }
  uploading.value = true
  try {
    const res = await uploadKbDoc(baseId, file)
    toast.show(res.replaced ? t.docs.upload_success_replaced : t.docs.upload_success, 'success')
    await fetchDocs()
    await fetchBase()
  } catch (e) {
    toast.show(kbToastText(e), 'error')
  } finally {
    uploading.value = false
  }
}

// ---------- 行操作：查看分块 / 重新解析 / 删除 ----------

function openChunks(doc: KbDoc): void {
  chunkDoc.value = doc
}

function askReparse(doc: KbDoc): void {
  deleteConfirmId.value = null
  reparseConfirmId.value = doc.id
}

async function confirmReparse(doc: KbDoc): Promise<void> {
  if (reparsing.value) return
  reparsing.value = true
  try {
    await reparseKbDoc(doc.id)
    reparseConfirmId.value = null
    toast.show(t.docs.reparse_success, 'success')
    await fetchDocs()
  } catch (e) {
    // 40903 管道执行中（按 code 分支，kbToastText 已含场景文案）；40001 停用库服务端明细直显
    toast.show(kbToastText(e), 'error')
  } finally {
    reparsing.value = false
  }
}

function askDelete(doc: KbDoc): void {
  reparseConfirmId.value = null
  deleteConfirmId.value = doc.id
}

async function confirmDelete(doc: KbDoc): Promise<void> {
  if (deleting.value) return
  deleting.value = true
  try {
    await deleteKbDoc(doc.id)
    deleteConfirmId.value = null
    toast.show(t.docs.delete_success, 'success')
    await fetchDocs()
    await fetchBase()
  } catch (e) {
    toast.show(kbToastText(e), 'error')
  } finally {
    deleting.value = false
  }
}

function toggleErrorExpand(id: number): void {
  const next = new Set(errorExpanded.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  errorExpanded.value = next
}

// ---------- 头部操作：编辑 / 停用·启用 ----------

async function onToggle(): Promise<void> {
  if (!base.value) return
  const next = base.value.status === 'active' ? 'disabled' : 'active'
  try {
    await toggleKbBase(base.value.id, { status: next })
    toast.show(next === 'active' ? t.list.toggle_success_active : t.list.toggle_success_disabled, 'success')
    await fetchBase()
  } catch (e) {
    toast.show(kbToastText(e), 'error')
  }
}

function onSaved(): void {
  void fetchBase()
}

function goBack(): void {
  void router.push('/dev/kb')
}

/**
 * 发给智能体分析（ADK 对照 create_session(state)，024）：跳 /chat 携带会话状态种子
 * （kb_base_id+source+库概述），目标智能体缺省 general-agent；ChatHome 解析 ?agent=&state=
 * 暂存种子，首轮发送随 session_state 持久化（消费即清）。
 */
function askAgent(): void {
  if (!base.value) return
  const state: Record<string, string | number> = {
    kb_base_id: base.value.id,
    source: 'kb',
  }
  if (base.value.name) state.kb_name = base.value.name
  const seed = encodeURIComponent(JSON.stringify(state))
  void router.push(`/chat?agent=general-agent&state=${seed}`)
}

onMounted(() => {
  // 加载失败由 loadErrorCode 驱动错误面板（含 40301 越权直达 / 40401 不存在），无需 toast
  void fetchAll()
})

onBeforeUnmount(() => {
  if (pollTimer !== undefined) window.clearInterval(pollTimer)
})
</script>

<template>
  <div class="flex flex-1 flex-col overflow-hidden bg-white">
    <!-- 头部：返回 + 库名 + 描述 + 状态徽标 + 操作（PRD §7.2） -->
    <PageHead :title="base ? base.name : ''" :desc="base?.description || ''">
      <template #back>
        <button
          type="button"
          class="flex shrink-0 items-center gap-1 rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary"
          @click="goBack"
        >
          <svg viewBox="0 0 24 24" class="h-3.5 w-3.5" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M19 12H5m7-7-7 7 7 7" /></svg>
          {{ t.detail.back }}
        </button>
      </template>
      <template v-if="base" #meta>
        <span
          class="shrink-0 rounded-full px-2 py-0.5 text-[11px] font-medium"
          :class="base.status === 'active' ? 'bg-[#ecfdf3] text-[#12805c]' : 'bg-muted text-ink-faint'"
        >
          {{ base.status === 'active' ? t.detail.status_active : t.detail.status_disabled }}
        </span>
        <span class="shrink-0 text-[12px] text-ink-faint">
          {{ t.detail.stat_docs }}{{ fmtInt(base.doc_count) }} · {{ t.detail.stat_chunks }}{{ fmtInt(base.chunk_count) }}
        </span>
      </template>
      <template v-if="base && loadErrorCode === null">
        <button
          type="button"
          class="rounded-control border border-line bg-white px-4 py-2 text-[13px] text-ink-secondary transition-colors hover:border-primary hover:text-primary"
          @click="askAgent"
        >
          {{ t.detail.ask_agent }}
        </button>
        <button
          v-if="canManage"
          type="button"
          class="rounded-control border border-line bg-white px-4 py-2 text-[13px] text-ink-secondary transition-colors hover:border-primary hover:text-primary"
          @click="drawerOpen = true"
        >
          {{ t.detail.op_edit }}
        </button>
        <button
          v-if="canManage"
          type="button"
          class="rounded-control border border-line bg-white px-4 py-2 text-[13px] text-ink-secondary transition-colors hover:border-primary hover:text-primary"
          @click="onToggle"
        >
          {{ base.status === 'active' ? t.detail.op_disable : t.detail.op_enable }}
        </button>
      </template>
    </PageHead>

    <div class="min-h-0 flex-1 overflow-y-auto px-6 py-4">
      <div class="flex w-full flex-col gap-3">
        <!-- 首次加载 -->
        <div v-if="loading && !loaded" class="py-16 text-center text-body text-ink-faint">
          {{ t.common.loading }}
        </div>

        <!-- 首接口失败统一错误面板（40301 越权直达 / 40401 不存在） -->
        <div
          v-else-if="loadErrorCode !== null"
          class="flex flex-col items-center rounded-card border border-line bg-sidebar py-16"
        >
          <div class="text-body text-ink-secondary">{{ kbErrorText(loadErrorCode) }}</div>
          <button
            type="button"
            class="mt-4 rounded-control border border-line bg-white px-5 py-2 text-[13px] text-ink-secondary transition-colors hover:border-primary hover:text-primary"
            @click="fetchAll"
          >
            {{ t.common.retry }}
          </button>
        </div>

        <template v-else-if="base">
          <!-- 库已停用提示条（检索与注入跳过、绑定保留、文档操作 40001，契约 §7.2） -->
          <div
            v-if="isDisabled"
            class="rounded-control border border-[#f4d06f] bg-[#fffaeb] px-4 py-2.5 text-[12px] text-[#b25e09]"
          >
            {{ t.detail.disabled_hint }}
          </div>

          <!-- 标签页栏 -->
          <div class="flex items-center gap-1 border-b border-line">
            <button
              type="button"
              class="-mb-px border-b-2 px-3 py-1.5 text-[13px] transition-colors"
              :class="activeTab === 'docs' ? 'border-primary font-medium text-primary' : 'border-transparent text-ink-secondary hover:text-ink'"
              @click="activeTab = 'docs'"
            >
              {{ t.detail.tab_docs }}
            </button>
            <button
              type="button"
              class="-mb-px border-b-2 px-3 py-1.5 text-[13px] transition-colors"
              :class="activeTab === 'bindings' ? 'border-primary font-medium text-primary' : 'border-transparent text-ink-secondary hover:text-ink'"
              @click="activeTab = 'bindings'"
            >
              {{ t.detail.tab_bindings }}
            </button>
            <button
              type="button"
              class="-mb-px border-b-2 px-3 py-1.5 text-[13px] transition-colors"
              :class="activeTab === 'search' ? 'border-primary font-medium text-primary' : 'border-transparent text-ink-secondary hover:text-ink'"
              @click="activeTab = 'search'"
            >
              {{ t.detail.tab_search }}
            </button>
            <button
              type="button"
              class="-mb-px border-b-2 px-3 py-1.5 text-[13px] transition-colors"
              :class="activeTab === 'access' ? 'border-primary font-medium text-primary' : 'border-transparent text-ink-secondary hover:text-ink'"
              @click="activeTab = 'access'"
            >
              {{ t.detail.tab_access }}
            </button>
          </div>

          <!-- ── 文档标签页 ── -->
          <template v-if="activeTab === 'docs'">
            <!-- 上传区（拖拽 + 点击；停用库/无 manage 权禁用） -->
            <div
              v-if="canManage"
              class="flex flex-col items-center rounded-card border border-dashed px-4 py-6 transition-colors"
              :class="[
                dragOver ? 'border-primary bg-primary-light' : 'border-line bg-sidebar',
                isDisabled ? 'cursor-not-allowed opacity-60' : 'cursor-pointer',
              ]"
              @click="pickFile"
              @dragover.prevent="dragOver = !isDisabled"
              @dragleave.prevent="dragOver = false"
              @drop.prevent="onDrop"
            >
              <div class="text-[13px] text-ink-secondary">
                {{ uploading ? t.docs.uploading : t.docs.upload_drag_hint }}
              </div>
              <div class="mt-1 text-[11px] text-ink-faint">{{ t.docs.upload_type_hint }}</div>
              <input
                ref="fileInput"
                type="file"
                accept=".pdf,.docx,.xlsx,.md"
                class="hidden"
                @change="onFileChange"
              />
            </div>

            <!-- 文档表格（七列，PRD §7.2） -->
            <div class="rounded-card border border-line">
              <table class="tbl w-full border-collapse text-[13px]">
                <thead>
                  <tr class="bg-sidebar text-left text-[12px] text-ink-secondary">
                    <th class="px-4 py-2.5 font-medium">{{ t.docs.col_file_name }}</th>
                    <th class="text-right w-20 px-4 py-2.5 font-medium">{{ t.docs.col_size }}</th>
                    <th class="w-24 px-4 py-2.5 font-medium">{{ t.docs.col_status }}</th>
                    <th class="text-right w-20 px-4 py-2.5 font-medium">{{ t.docs.col_chunk_count }}</th>
                    <th class="px-4 py-2.5 font-medium">{{ t.docs.col_error }}</th>
                    <th class="w-40 px-4 py-2.5 font-medium">{{ t.docs.col_created_at }}</th>
                    <th class="w-48 px-4 py-2.5 font-medium">{{ t.docs.col_actions }}</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-if="docs.length === 0">
                    <td colspan="7" class="px-4 py-12 text-center text-body text-ink-faint">
                      {{ t.docs.empty }}
                    </td>
                  </tr>
                  <template v-for="doc in docs" :key="doc.id">
                    <tr class="border-t border-line">
                      <td class="max-w-[200px] truncate px-4 py-2.5 font-medium text-ink">
                        {{ doc.file_name }}
                        <span
                          class="ml-1.5 inline-block rounded-full px-2 py-0.5 text-[10.5px] font-medium align-middle"
                          :class="docVisBadge(doc).cls"
                          :title="doc.visibility_json ? t.docs.vis_badge_tip : undefined"
                        >
                          {{ docVisBadge(doc).text }}
                        </span>
                      </td>
                      <td class="text-right px-4 py-2.5 text-ink-secondary">{{ kbFileSizeText(doc.file_size_bytes) }}</td>
                      <td class="px-4 py-2.5">
                        <span
                          class="rounded-full px-2 py-0.5 text-[11px] font-medium"
                          :class="statusClass(doc.parse_status)"
                          :title="doc.parse_status === 'blocked_model' ? t.docs.blocked_model_tip : undefined"
                        >
                          {{ statusText(doc.parse_status) }}
                        </span>
                      </td>
                      <td class="text-right px-4 py-2.5 text-ink">{{ fmtInt(doc.chunk_count) }}</td>
                      <!-- 失败原因（首 80 字+展开，PRD §7.2） -->
                      <td class="max-w-[200px] px-4 py-2.5 text-[12px] text-[#c0342b]">
                        <template v-if="doc.error_summary">
                          <span>
                            {{ errorExpanded.has(doc.id) ? doc.error_summary : doc.error_summary.slice(0, ERROR_PREVIEW_LEN) }}
                          </span>
                          <button
                            v-if="doc.error_summary.length > ERROR_PREVIEW_LEN"
                            type="button"
                            class="ml-1 text-[11px] text-primary hover:underline"
                            @click="toggleErrorExpand(doc.id)"
                          >
                            {{ errorExpanded.has(doc.id) ? t.common.collapse : t.docs.error_expand }}
                          </button>
                        </template>
                        <span v-else class="text-ink-faint">—</span>
                      </td>
                      <td class="px-4 py-2.5 text-[12px] text-ink-secondary">{{ fmtDateTime(doc.created_at) }}</td>
                      <td class="px-4 py-2.5">
                        <div class="flex items-center gap-1">
                          <button
                            type="button"
                            class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary disabled:opacity-50"
                            :disabled="doc.parse_status !== 'done'"
                            @click="openChunks(doc)"
                          >
                            {{ t.docs.op_chunks }}
                          </button>
                          <button
                            type="button"
                            class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary"
                            @click="docAccessDoc = doc"
                          >
                            {{ t.docs.op_access }}
                          </button>
                          <template v-if="canManage && !isDisabled">
                            <button
                              type="button"
                              class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary disabled:opacity-50"
                              :disabled="doc.parse_status === 'pending' || doc.parse_status === 'parsing'"
                              @click="askReparse(doc)"
                            >
                              {{ t.docs.op_reparse }}
                            </button>
                            <button
                              type="button"
                              class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-[#c0342b]"
                              @click="askDelete(doc)"
                            >
                              {{ t.docs.op_delete }}
                            </button>
                          </template>
                        </div>
                      </td>
                    </tr>
                    <!-- 重新解析二次确认（将清除现有分块重新处理；parsing 中 40903） -->
                    <tr v-if="reparseConfirmId === doc.id" class="border-t border-line">
                      <td colspan="7" class="px-4 py-2">
                        <div class="flex items-center gap-3 rounded-control border border-[#f4d06f] bg-[#fffaeb] px-3 py-2">
                          <span class="flex-1 text-[12px] text-[#b25e09]">{{ t.docs.reparse_confirm_text }}</span>
                          <button
                            type="button"
                            class="rounded-control bg-primary px-3 py-1 text-[12px] font-medium text-white hover:bg-primary-hover disabled:opacity-60"
                            :disabled="reparsing"
                            @click="confirmReparse(doc)"
                          >
                            {{ t.docs.reparse_confirm_yes }}
                          </button>
                          <button
                            type="button"
                            class="rounded-control border border-line bg-white px-3 py-1 text-[12px] text-ink-secondary hover:bg-sidebar"
                            @click="reparseConfirmId = null"
                          >
                            {{ t.common.cancel }}
                          </button>
                        </div>
                      </td>
                    </tr>
                    <!-- 删除二次确认 -->
                    <tr v-if="deleteConfirmId === doc.id" class="border-t border-line">
                      <td colspan="7" class="px-4 py-2">
                        <div class="flex items-center gap-3 rounded-control border border-[#f5c2c7] bg-[#fef2f2] px-3 py-2">
                          <span class="flex-1 text-[12px] text-[#c0342b]">{{ t.docs.delete_confirm_text }}</span>
                          <button
                            type="button"
                            class="rounded-control bg-[#c0342b] px-3 py-1 text-[12px] font-medium text-white hover:bg-[#c0342b] disabled:opacity-60"
                            :disabled="deleting"
                            @click="confirmDelete(doc)"
                          >
                            {{ deleting ? t.docs.deleting : t.docs.delete_confirm_yes }}
                          </button>
                          <button
                            type="button"
                            class="rounded-control border border-line bg-white px-3 py-1 text-[12px] text-ink-secondary hover:bg-sidebar"
                            @click="deleteConfirmId = null"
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

          <!-- ── 绑定智能体标签页 ── -->
          <KbBindingPanel v-else-if="activeTab === 'bindings'" :base-id="baseId" />

          <!-- ── 权限标签页（052：库级可见性 + 点状授权） ── -->
          <KbAccessPanel v-else-if="activeTab === 'access'" :base-id="baseId" />

          <!-- ── 检索测试台标签页 ── -->
          <KbSearchPanel v-else :base-id="baseId" />
        </template>
      </div>
    </div>

    <!-- 编辑抽屉 + chunk 预览抽屉 + 文档权限抽屉 -->
    <KbBaseFormDrawer
      v-if="drawerOpen && base"
      :base="base"
      @close="drawerOpen = false"
      @saved="onSaved"
    />
    <KbChunkDrawer v-if="chunkDoc" :doc="chunkDoc" @close="chunkDoc = null" />
    <KbDocAccessDrawer
      v-if="docAccessDoc"
      :doc="docAccessDoc"
      @close="docAccessDoc = null"
      @saved="onSaved"
    />
  </div>
</template>
