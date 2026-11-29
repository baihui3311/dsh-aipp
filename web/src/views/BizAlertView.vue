<script setup lang="ts">
/**
 * 业务预警单据页（036，/dev/bizalerts，权限点 bizalert:manage）：
 * - 金蝶星空业务单据模式：biz_alert 表头 + biz_alert_item 表体，列表 + 详情抽屉；
 *   来源两路：对话 save_alert 工具生成（source_type=chat）/ 本页手工新建（manual）
 * - 状态四态：审核（未审核/已审核）× 关闭（未关闭/已关闭）；
 *   审核 unaudited→audited 单向一次性（重复 40901）；关闭须已审核（40901 分支提示）
 * - 越权直达：首接口 40301 → 统一错误面板；demo 菜单由服务端 catalog 过滤零特判
 */
import { computed, onMounted, ref } from 'vue'
import { auditBizAlert, closeBizAlert, createBizAlert, getBizAlert, listBizAlerts } from '../api/bizalerts'
import { ApiError } from '../api/http'
import { useToast } from '../composables/useToast'
import { fmtDateTime } from '../utils/format'
import type { BizAlertItem } from '../types'
import PageHead from '../components/page/PageHead.vue'

const toast = useToast()

// ---------- 列表 ----------
const items = ref<BizAlertItem[]>([])
const total = ref(0)
const page = ref(1)
const size = ref(20)
const loading = ref(false)
const loaded = ref(false)
const errorCode = ref<number | null>(null)

// 过滤：审核 Tab × 关闭 Tab × keyword（互不排斥，服务端过滤）
const filterAudit = ref<'' | 'unaudited' | 'audited'>('')
const filterClose = ref<'' | 'open' | 'closed'>('')
const keyword = ref('')

const totalPages = computed(() => Math.max(1, Math.ceil(total.value / size.value)))

function errorText(e: unknown): string {
  if (e instanceof ApiError) {
    if (e.code === 40301) return '无权限查看业务预警（需 bizalert:manage 权限点）'
    return `请求失败（业务码 ${e.code}）`
  }
  return '网络异常，请稍后重试'
}

function panelErrorText(code: number | null): string {
  if (code === 40301) return '无权限查看业务预警（需 bizalert:manage 权限点）'
  if (code === null || code === 0) return '加载失败'
  if (code === -1) return '网络异常，请稍后重试'
  return `请求失败（业务码 ${code}）`
}

async function fetchList(targetPage: number): Promise<void> {
  loading.value = true
  errorCode.value = null
  try {
    const data = await listBizAlerts({
      audit_status: filterAudit.value || undefined,
      close_status: filterClose.value || undefined,
      keyword: keyword.value || undefined,
      page: targetPage,
      size: size.value,
    })
    items.value = data.items
    total.value = data.total
    page.value = data.page
    loaded.value = true
  } catch (e) {
    errorCode.value = e instanceof ApiError ? e.code : -1
    if (loaded.value) toast.show(errorText(e), 'error')
  } finally {
    loading.value = false
  }
}

function onSearch(): void {
  void fetchList(1)
}

function onPageChange(next: number): void {
  if (next < 1 || next > totalPages.value || next === page.value) return
  void fetchList(next)
}

// ---------- 数据窗体（金蝶单据式：表头字段区 + 表体明细表格；新建可编辑 / 详情只读） ----------
const formOpen = ref(false)
const formMode = ref<'create' | 'view'>('create')
const detail = ref<BizAlertItem | null>(null)
const detailLoading = ref(false)

interface ItemRow {
  content: string
  detail: string
}

const form = ref({
  title: '',
  summary: '',
  rows: [{ content: '', detail: '' }] as ItemRow[],
})

function openCreate(): void {
  formMode.value = 'create'
  form.value = { title: '', summary: '', rows: [{ content: '', detail: '' }] }
  formOpen.value = true
}

async function openDetail(row: BizAlertItem): Promise<void> {
  formMode.value = 'view'
  detail.value = null
  formOpen.value = true
  detailLoading.value = true
  try {
    detail.value = await getBizAlert(row.id)
  } catch (e) {
    toast.show(errorText(e), 'error')
    formOpen.value = false
  } finally {
    detailLoading.value = false
  }
}

function closeForm(): void {
  formOpen.value = false
  detail.value = null
}

function addRow(): void {
  form.value.rows.push({ content: '', detail: '' })
}

function removeRow(idx: number): void {
  if (form.value.rows.length <= 1) return
  form.value.rows.splice(idx, 1)
}

const auditBadgeClass: Record<string, string> = {
  unaudited: 'bg-[#fef3c7] text-[#92400e]',
  audited: 'bg-[#ecfdf3] text-[#12805c]',
}
const auditBadgeText: Record<string, string> = { unaudited: '未审核', audited: '已审核' }
const closeBadgeClass: Record<string, string> = {
  open: 'bg-[#eff6ff] text-[#157eec]',
  closed: 'bg-[#f3f4f6] text-ink-secondary',
}
const closeBadgeText: Record<string, string> = { open: '未关闭', closed: '已关闭' }
const sourceText: Record<string, string> = { chat: '对话生成', manual: '手工新建' }

// ---------- 审核 / 关闭（40901 幂等友好提示） ----------
const actionBusy = ref(false)

async function doAudit(): Promise<void> {
  if (!detail.value || detail.value.audit_status === 'audited') return
  actionBusy.value = true
  try {
    detail.value = await auditBizAlert(detail.value.id, {})
    toast.show(`已审核：${detail.value.code}`, 'success')
    void fetchList(page.value)
  } catch (e) {
    if (e instanceof ApiError && e.code === 40901) {
      toast.show('该预警单已审核，无需重复操作', 'info')
      if (detail.value) detail.value = await getBizAlert(detail.value.id)
    } else {
      toast.show(errorText(e), 'error')
    }
  } finally {
    actionBusy.value = false
  }
}

async function doClose(): Promise<void> {
  if (!detail.value || detail.value.close_status === 'closed') return
  if (detail.value.audit_status !== 'audited') {
    toast.show('未审核的预警单须先审核再关闭', 'info')
    return
  }
  actionBusy.value = true
  try {
    detail.value = await closeBizAlert(detail.value.id, {})
    toast.show(`已关闭：${detail.value.code}`, 'success')
    void fetchList(page.value)
  } catch (e) {
    if (e instanceof ApiError && e.code === 40901) {
      toast.show('该预警单状态已变化（已关闭或未审核），请刷新后查看', 'info')
      if (detail.value) detail.value = await getBizAlert(detail.value.id)
    } else {
      toast.show(errorText(e), 'error')
    }
  } finally {
    actionBusy.value = false
  }
}

// ---------- 手工新建（数据窗体多行表体提交） ----------
const createBusy = ref(false)

async function submitCreate(): Promise<void> {
  const rows = form.value.rows.map((r) => ({ content: r.content.trim(), detail: r.detail.trim() || null }))
  if (!form.value.title.trim() || rows.length === 0 || rows.some((r) => !r.content)) {
    toast.show('标题与每行表体内容为必填项', 'info')
    return
  }
  createBusy.value = true
  try {
    const row = await createBizAlert({
      title: form.value.title.trim(),
      summary: form.value.summary.trim() || null,
      items: rows,
    })
    toast.show(`已新建预警单 ${row.code}（${rows.length} 行明细，未审核/未关闭）`, 'success')
    formOpen.value = false
    void fetchList(1)
  } catch (e) {
    toast.show(errorText(e), 'error')
  } finally {
    createBusy.value = false
  }
}

onMounted(() => {
  void fetchList(1)
})
</script>

<template>
  <div class="flex flex-1 flex-col overflow-hidden bg-white">
    <!-- 顶栏：标题 + 计数 + 新建 -->
    <PageHead title="业务预警" desc="对话生成的预警单：审核 × 关闭两维四态">
      <template #meta>
        <span v-if="loaded && errorCode === null" class="shrink-0 text-[12px] text-ink-faint">
          共 {{ total }} 张预警单
        </span>
      </template>
      <button
        type="button"
        class="rounded-control bg-primary px-3 py-1.5 text-[13px] font-medium text-white transition-colors hover:bg-primary-hover"
        @click="openCreate"
      >
        新建预警单
      </button>
    </PageHead>

    <div class="min-h-0 flex-1 overflow-y-auto px-6 py-4">
      <div class="flex w-full flex-col gap-3">
        <!-- 首接口失败统一错误面板（40301 越权直达） -->
        <div
          v-if="errorCode !== null"
          class="flex flex-col items-center rounded-card border border-line bg-sidebar py-16"
        >
          <div class="text-body text-ink-secondary">{{ panelErrorText(errorCode) }}</div>
          <button
            type="button"
            class="mt-4 rounded-control border border-line bg-white px-5 py-2 text-[13px] text-ink-secondary transition-colors hover:border-primary hover:text-primary"
            @click="fetchList(1)"
          >
            重试
          </button>
        </div>

        <template v-else>
          <!-- 过滤栏：审核 Tab × 关闭 Tab × keyword -->
          <div class="flex flex-wrap items-center gap-2">
            <select
              v-model="filterAudit"
              class="w-32 rounded-control border border-line bg-white px-2.5 py-1.5 text-[13px] text-ink outline-none focus:border-primary"
              @change="onSearch"
            >
              <option value="">全部审核状态</option>
              <option value="unaudited">未审核</option>
              <option value="audited">已审核</option>
            </select>
            <select
              v-model="filterClose"
              class="w-32 rounded-control border border-line bg-white px-2.5 py-1.5 text-[13px] text-ink outline-none focus:border-primary"
              @change="onSearch"
            >
              <option value="">全部关闭状态</option>
              <option value="open">未关闭</option>
              <option value="closed">已关闭</option>
            </select>
            <input
              v-model="keyword"
              type="text"
              placeholder="单号 / 标题 / 摘要"
              class="w-64 rounded-control border border-line bg-white px-2.5 py-1.5 text-[13px] text-ink outline-none focus:border-primary"
              @keyup.enter="onSearch"
            />
            <button
              type="button"
              class="rounded-control bg-primary px-3 py-1.5 text-[13px] font-medium text-white transition-colors hover:bg-primary-hover disabled:opacity-50"
              :disabled="loading"
              @click="onSearch"
            >
              查询
            </button>
          </div>

          <!-- 首次加载 -->
          <div v-if="loading && !loaded" class="py-16 text-center text-body text-ink-faint">加载中…</div>

          <!-- 空结果态 -->
          <div v-else-if="items.length === 0" class="py-16 text-center text-body text-ink-faint">
            暂无预警单——对话中开启智能体的「业务预警生成」后，异常数据可整理为预警单；也可点右上角「新建预警单」手工录入
          </div>

          <!-- 列表表格 -->
          <div v-else class="overflow-x-auto rounded-card border border-line" :class="loading ? 'opacity-60' : ''">
            <table class="tbl w-full border-collapse text-[13px]">
              <thead>
                <tr class="bg-sidebar text-left text-[12px] text-ink-secondary">
                  <th class="whitespace-nowrap px-3 py-2 font-medium">单号</th>
                  <th class="px-3 py-2 font-medium">标题</th>
                  <th class="whitespace-nowrap px-3 py-2 font-medium">来源</th>
                  <th class="whitespace-nowrap px-3 py-2 font-medium">预警日期</th>
                  <th class="whitespace-nowrap px-3 py-2 font-medium">审核</th>
                  <th class="whitespace-nowrap px-3 py-2 font-medium">关闭</th>
                  <th class="whitespace-nowrap px-3 py-2 font-medium">明细行</th>
                  <th class="whitespace-nowrap px-3 py-2 font-medium"></th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="row in items" :key="row.id" class="border-t border-line">
                  <td class="whitespace-nowrap px-3 py-2 font-mono text-[12px] font-medium text-primary">{{ row.code }}</td>
                  <td class="max-w-[280px] truncate px-3 py-2 text-ink" :title="row.title">{{ row.title }}</td>
                  <td class="whitespace-nowrap px-3 py-2 text-ink-secondary">{{ sourceText[row.source_type] ?? row.source_type }}</td>
                  <td class="whitespace-nowrap px-3 py-2 text-ink-secondary">{{ row.alert_date }}</td>
                  <td class="whitespace-nowrap px-3 py-2">
                    <span class="rounded-full px-2 py-0.5 text-[11px]" :class="auditBadgeClass[row.audit_status]">
                      {{ auditBadgeText[row.audit_status] }}
                    </span>
                  </td>
                  <td class="whitespace-nowrap px-3 py-2">
                    <span class="rounded-full px-2 py-0.5 text-[11px]" :class="closeBadgeClass[row.close_status]">
                      {{ closeBadgeText[row.close_status] }}
                    </span>
                  </td>
                  <td class="whitespace-nowrap px-3 py-2 text-ink-secondary">{{ row.item_count }} 行</td>
                  <td class="whitespace-nowrap px-3 py-2 text-right">
                    <button
                      type="button"
                      class="rounded-control px-1.5 py-0.5 text-[12px] text-primary hover:bg-primary-light"
                      @click="openDetail(row)"
                    >
                      详情
                    </button>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>

          <!-- 分页器 -->
          <div v-if="loaded && items.length > 0" class="flex items-center gap-2 text-[13px] text-ink-secondary">
            <button
              type="button"
              class="rounded-control border border-line bg-white px-3 py-1 transition-colors hover:border-primary hover:text-primary disabled:opacity-50"
              :disabled="page <= 1 || loading"
              @click="onPageChange(page - 1)"
            >
              上一页
            </button>
            <span>第 {{ page }} / {{ totalPages }} 页</span>
            <button
              type="button"
              class="rounded-control border border-line bg-white px-3 py-1 transition-colors hover:border-primary hover:text-primary disabled:opacity-50"
              :disabled="page >= totalPages || loading"
              @click="onPageChange(page + 1)"
            >
              下一页
            </button>
          </div>
        </template>
      </div>
    </div>

    <!-- 数据窗体（金蝶单据式）：表头字段区 + 表体明细表格；新建可编辑 / 详情只读+审核关闭 -->
    <div
      v-if="formOpen"
      class="fixed inset-0 z-50 flex items-center justify-center p-4"
      role="dialog"
      aria-modal="true"
      @click.self="closeForm"
    >
      <div class="absolute inset-0 bg-black/30" @click="closeForm"></div>
      <div class="relative flex max-h-[88vh] w-full max-w-[860px] flex-col rounded-card border border-line bg-white shadow-2xl">
        <!-- 窗体标题栏 -->
        <div class="flex items-center justify-between border-b border-line px-5 py-3">
          <div class="flex items-center gap-2">
            <span class="h-4 w-1 rounded bg-primary"></span>
            <span class="text-[15px] font-semibold text-ink">
              {{ formMode === 'create' ? '预警单数据窗体（新建）' : '预警单数据窗体' }}
            </span>
            <template v-if="formMode === 'view' && detail">
              <span class="font-mono text-[13px] font-medium text-primary">{{ detail.code }}</span>
              <span class="rounded-full px-2 py-0.5 text-[11px]" :class="auditBadgeClass[detail.audit_status]">
                {{ auditBadgeText[detail.audit_status] }}
              </span>
              <span class="rounded-full px-2 py-0.5 text-[11px]" :class="closeBadgeClass[detail.close_status]">
                {{ closeBadgeText[detail.close_status] }}
              </span>
            </template>
          </div>
          <button
            type="button"
            class="rounded-control px-2 py-1 text-[13px] text-ink-secondary hover:bg-sidebar"
            @click="closeForm"
          >
            关闭
          </button>
        </div>

        <!-- 窗体内容 -->
        <div class="min-h-0 flex-1 overflow-y-auto px-5 py-4">
          <!-- 详情模式加载中 -->
          <div v-if="formMode === 'view' && detailLoading" class="py-16 text-center text-body text-ink-faint">加载中…</div>

          <!-- ========== 详情（只读窗体） ========== -->
          <div v-else-if="formMode === 'view' && detail" class="flex flex-col gap-4">
            <!-- 表头字段区 -->
            <div class="overflow-hidden rounded-card border border-line">
              <div class="border-b border-line bg-sidebar px-3 py-2 text-[12px] font-medium text-ink-secondary">表头</div>
              <div class="grid grid-cols-2 gap-x-6 gap-y-2 px-4 py-3 text-[13px]">
                <div class="flex gap-2"><span class="w-20 shrink-0 text-ink-faint">单号</span><span class="font-mono text-primary">{{ detail.code }}</span></div>
                <div class="flex gap-2"><span class="w-20 shrink-0 text-ink-faint">来源</span><span class="text-ink">{{ sourceText[detail.source_type] ?? detail.source_type }}</span></div>
                <div class="col-span-2 flex gap-2"><span class="w-20 shrink-0 text-ink-faint">标题</span><span class="font-medium text-ink">{{ detail.title }}</span></div>
                <div class="col-span-2 flex gap-2"><span class="w-20 shrink-0 text-ink-faint">摘要</span><span class="text-ink-secondary">{{ detail.summary || '—' }}</span></div>
                <div class="flex gap-2"><span class="w-20 shrink-0 text-ink-faint">预警日期</span><span class="text-ink">{{ detail.alert_date }}</span></div>
                <div class="flex gap-2"><span class="w-20 shrink-0 text-ink-faint">创建时间</span><span class="text-ink">{{ fmtDateTime(detail.created_at) }}</span></div>
                <div v-if="detail.audit_at" class="flex gap-2"><span class="w-20 shrink-0 text-ink-faint">审核时间</span><span class="text-ink">{{ fmtDateTime(detail.audit_at) }}</span></div>
                <div v-if="detail.audit_remark" class="flex gap-2"><span class="w-20 shrink-0 text-ink-faint">审核备注</span><span class="text-ink">{{ detail.audit_remark }}</span></div>
                <div v-if="detail.close_at" class="flex gap-2"><span class="w-20 shrink-0 text-ink-faint">关闭时间</span><span class="text-ink">{{ fmtDateTime(detail.close_at) }}</span></div>
                <div v-if="detail.close_remark" class="flex gap-2"><span class="w-20 shrink-0 text-ink-faint">关闭备注</span><span class="text-ink">{{ detail.close_remark }}</span></div>
              </div>
            </div>

            <!-- 表体明细表格 -->
            <div class="overflow-hidden rounded-card border border-line">
              <div class="border-b border-line bg-sidebar px-3 py-2 text-[12px] font-medium text-ink-secondary">
                表体明细（{{ detail.items?.length ?? 0 }} 行）
              </div>
              <table class="tbl w-full border-collapse text-[13px]">
                <thead>
                  <tr class="bg-white text-left text-[12px] text-ink-secondary">
                    <th class="w-14 border-b border-line px-3 py-2 text-center font-medium">序号</th>
                    <th class="border-b border-line px-3 py-2 font-medium">内容</th>
                    <th class="w-[38%] border-b border-line px-3 py-2 font-medium">补充说明</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="it in detail.items ?? []" :key="it.seq" class="border-t border-line align-top">
                    <td class="px-3 py-2 text-center">
                      <span class="rounded bg-primary-light px-1.5 py-0.5 text-[11px] text-primary">{{ it.seq }}</span>
                    </td>
                    <td class="px-3 py-2 leading-relaxed text-ink">{{ it.content }}</td>
                    <td class="whitespace-pre-wrap break-all px-3 py-2 leading-relaxed text-ink-secondary">{{ it.detail || '—' }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>

          <!-- ========== 新建（可编辑窗体：表头字段 + 表体可增删行） ========== -->
          <div v-else class="flex flex-col gap-4">
            <!-- 表头字段区 -->
            <div class="overflow-hidden rounded-card border border-line">
              <div class="border-b border-line bg-sidebar px-3 py-2 text-[12px] font-medium text-ink-secondary">表头</div>
              <div class="grid grid-cols-2 gap-x-6 gap-y-3 px-4 py-3 text-[13px]">
                <label class="col-span-2 flex flex-col gap-1">
                  <span class="text-ink-secondary">标题 <span class="text-[#c0342b]">*</span></span>
                  <input
                    v-model="form.title"
                    type="text"
                    maxlength="200"
                    placeholder="如：成品库存周转预警"
                    class="rounded-control border border-line bg-white px-2.5 py-1.5 text-ink outline-none focus:border-primary"
                  />
                </label>
                <label class="flex flex-col gap-1">
                  <span class="text-ink-secondary">摘要</span>
                  <input
                    v-model="form.summary"
                    type="text"
                    maxlength="500"
                    class="rounded-control border border-line bg-white px-2.5 py-1.5 text-ink outline-none focus:border-primary"
                  />
                </label>
                <div class="flex flex-col gap-1">
                  <span class="text-ink-secondary">预警日期</span>
                  <div class="rounded-control border border-line bg-sidebar px-2.5 py-1.5 text-ink-faint">
                    今日（自动）
                  </div>
                </div>
              </div>
            </div>

            <!-- 表体明细表格（可增删行） -->
            <div class="overflow-hidden rounded-card border border-line">
              <div class="flex items-center border-b border-line bg-sidebar px-3 py-2 text-[12px] font-medium text-ink-secondary">
                <span>表体明细</span>
                <button
                  type="button"
                  class="ml-auto rounded-control border border-line bg-white px-2 py-0.5 text-[12px] text-primary transition-colors hover:border-primary"
                  @click="addRow"
                >
                  ＋ 增行
                </button>
              </div>
              <table class="tbl w-full border-collapse text-[13px]">
                <thead>
                  <tr class="text-left text-[12px] text-ink-secondary">
                    <th class="w-14 border-b border-line px-2 py-2 text-center font-medium">序号</th>
                    <th class="border-b border-line px-2 py-2 font-medium">内容 <span class="text-[#c0342b]">*</span></th>
                    <th class="w-[34%] border-b border-line px-2 py-2 font-medium">补充说明</th>
                    <th class="w-14 border-b border-line px-2 py-2 text-center font-medium">操作</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="(row, idx) in form.rows" :key="idx" class="border-t border-line">
                    <td class="px-2 py-1.5 text-center text-[12px] text-ink-faint">{{ idx + 1 }}</td>
                    <td class="px-2 py-1.5">
                      <textarea
                        v-model="row.content"
                        rows="2"
                        maxlength="500"
                        placeholder="异常数据描述"
                        class="w-full resize-none rounded-control border border-line bg-white px-2 py-1 text-ink outline-none focus:border-primary"
                      ></textarea>
                    </td>
                    <td class="px-2 py-1.5">
                      <textarea
                        v-model="row.detail"
                        rows="2"
                        maxlength="8000"
                        placeholder="阈值、实际值等（选填）"
                        class="w-full resize-none rounded-control border border-line bg-white px-2 py-1 text-ink outline-none focus:border-primary"
                      ></textarea>
                    </td>
                    <td class="px-2 py-1.5 text-center">
                      <button
                        type="button"
                        class="rounded-control px-1.5 py-0.5 text-[12px] text-[#c0342b] transition-colors hover:bg-[#fef2f2] disabled:cursor-not-allowed disabled:opacity-30"
                        :disabled="form.rows.length <= 1"
                        title="删行"
                        @click="removeRow(idx)"
                      >
                        删除
                      </button>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
            <div class="text-[12px] text-ink-faint">单号保存时自动生成；新建后为「未审核/未关闭」状态，审核通过后方可关闭。</div>
          </div>
        </div>

        <!-- 窗体底部操作条 -->
        <div class="flex items-center gap-2 border-t border-line px-5 py-3">
          <template v-if="formMode === 'create'">
            <button
              type="button"
              class="rounded-control bg-primary px-4 py-1.5 text-[13px] font-medium text-white transition-colors hover:bg-primary-hover disabled:opacity-50"
              :disabled="createBusy"
              @click="submitCreate"
            >
              保存
            </button>
            <button
              type="button"
              class="rounded-control border border-line bg-white px-4 py-1.5 text-[13px] text-ink-secondary transition-colors hover:border-primary hover:text-primary"
              @click="closeForm"
            >
              取消
            </button>
          </template>
          <template v-else-if="detail">
            <button
              type="button"
              class="rounded-control bg-primary px-4 py-1.5 text-[13px] font-medium text-white transition-colors hover:bg-primary-hover disabled:opacity-50"
              :disabled="actionBusy || detail.audit_status === 'audited'"
              @click="doAudit"
            >
              {{ detail.audit_status === 'audited' ? '已审核' : '审核' }}
            </button>
            <button
              type="button"
              class="rounded-control border border-line bg-white px-4 py-1.5 text-[13px] text-ink-secondary transition-colors hover:border-primary hover:text-primary disabled:opacity-50"
              :disabled="actionBusy || detail.close_status === 'closed' || detail.audit_status !== 'audited'"
              :title="detail.audit_status !== 'audited' ? '未审核的预警单须先审核再关闭' : ''"
              @click="doClose"
            >
              {{ detail.close_status === 'closed' ? '已关闭' : '关闭' }}
            </button>
          </template>
        </div>
      </div>
    </div>
  </div>
</template>
