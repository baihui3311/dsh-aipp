<script setup lang="ts">
/**
 * 审计查看页（迭代 5，/dev/audit 点亮；PRD 5.2 + 契约 7.3）：
 * - Tab（全部/登录日志，登录 Tab=auth.* 预设过滤 + 「结果」列友好文案 + 失败 IP 红字，R5-10）
 * - 四维筛选（操作者下拉=operators 接口 / action 按模块分组下拉显示中文名+code / 起止时间 / 对象关键字）
 * - 页码分页（20/50）+ 详情列摘要 80 字 + AuditDetailDialog 格式化弹层 + CSV 导出（超限 toast）
 * - 越权直达：首接口 40301 统一错误面板；demo 菜单由服务端 catalog 过滤零特判
 */
import { computed, onMounted, ref } from 'vue'
import { exportAuditCsv, getAuditLogs, getAuditOperators, type AuditFilters } from '../api/admin'
import { ApiError, BIZ } from '../api/http'
import { actionNameOf, adminErrorText, adminTexts, loginResultText } from '../components/admin/adminShared'
import AuditDetailDialog from '../components/admin/AuditDetailDialog.vue'
import { useToast } from '../composables/useToast'
import { fmtDateTime } from '../utils/format'
import type { AuditLogItem, AuditOperator } from '../types'
import PageHead from '../components/page/PageHead.vue'

const t = adminTexts
const toast = useToast()

type TabKey = 'all' | 'login'

const tab = ref<TabKey>('all')
const filterUserId = ref<number | ''>('')
const filterAction = ref('')
const filterFrom = ref('')
const filterTo = ref('')
const filterKeyword = ref('')

const operators = ref<AuditOperator[]>([])
const items = ref<AuditLogItem[]>([])
const total = ref(0)
const page = ref(1)
const size = ref(20)
const loading = ref(false)
const loaded = ref(false)
const errorCode = ref<number | null>(null)
const exporting = ref(false)
const detailJson = ref<string | null>(null)

const totalPages = computed(() => Math.max(1, Math.ceil(total.value / size.value)))

/** 当前筛选（登录 Tab 预设 action=auth.*，Tab 切换不改其他筛选条件，PRD R5-10） */
function currentFilters(): AuditFilters {
  return {
    user_id: filterUserId.value === '' ? undefined : filterUserId.value,
    action: tab.value === 'login' ? 'auth.*' : filterAction.value || undefined,
    from: filterFrom.value || undefined,
    to: filterTo.value || undefined,
    keyword: filterKeyword.value.trim() || undefined,
  }
}

async function fetchLogs(targetPage: number): Promise<void> {
  loading.value = true
  errorCode.value = null
  try {
    const data = await getAuditLogs(currentFilters(), targetPage, size.value)
    items.value = data.items
    total.value = data.total
    page.value = data.page
    loaded.value = true
  } catch (e) {
    errorCode.value = e instanceof ApiError ? e.code : -1
  } finally {
    loading.value = false
  }
}

function onSearch(): void {
  void fetchLogs(1)
}

function onTabChange(next: TabKey): void {
  if (tab.value === next) return
  tab.value = next
  void fetchLogs(1)
}

function onSizeChange(): void {
  void fetchLogs(1)
}

function onPageChange(next: number): void {
  if (next < 1 || next > totalPages.value || next === page.value) return
  void fetchLogs(next)
}

/** 操作者列展示：user_id IS NULL（登录失败）→（未登录）；删用户兜底 id */
function operatorText(row: AuditLogItem): string {
  if (row.user_id === null) return t.audit.operator_anonymous
  if (row.name && row.username) return `${row.name}（${row.username}）`
  return row.username ?? `#${row.user_id}`
}

/** 详情摘要（首 80 字；原文全量在弹层，PRD D3）；detail_json 可空（真实库 auth.* 部分行），空值同 ip 列 '—' 占位 */
function detailSummary(json: string | null): string {
  if (!json) return '—'
  return json.length > 80 ? `${json.slice(0, 80)}…` : json
}

function isLoginFailed(row: AuditLogItem): boolean {
  return row.action === 'auth.login_failed'
}

async function onExport(): Promise<void> {
  if (exporting.value) return
  exporting.value = true
  try {
    await exportAuditCsv(currentFilters())
    toast.show(t.audit.export_done, 'success')
  } catch (e) {
    const code = e instanceof ApiError ? e.code : -1
    // 超限（>1 万行）专用提示（PRD 5.2）；其余按 code 分支
    toast.show(code === BIZ.BAD_REQUEST ? t.audit.export_too_many : adminErrorText(code), 'error')
  } finally {
    exporting.value = false
  }
}

onMounted(() => {
  void fetchLogs(1)
  getAuditOperators()
    .then((d) => {
      operators.value = d.items
    })
    .catch(() => {
      // 下拉数据失败不阻塞主列表（operators 与列表同权限，理论同成败）
    })
})
</script>

<template>
  <div class="flex flex-1 flex-col overflow-hidden bg-white">
    <!-- 顶栏：标题 + 计数（PRD 5.2） -->
    <PageHead :title="t.audit.title" :desc="t.audit.desc">
      <template #meta>
        <span v-if="loaded && errorCode === null" class="shrink-0 text-[12px] text-ink-faint">
          {{ t.audit.subtitle_prefix }}{{ total }}{{ t.audit.subtitle_suffix }}
        </span>
      </template>
    </PageHead>

    <div class="min-h-0 flex-1 overflow-y-auto px-6 py-4">
      <div class="flex w-full flex-col gap-3">
        <!-- 首接口失败统一错误面板（40301 越权直达） -->
        <div
          v-if="errorCode !== null"
          class="flex flex-col items-center rounded-card border border-line bg-sidebar py-16"
        >
          <div class="text-body text-ink-secondary">{{ adminErrorText(errorCode) }}</div>
          <button
            type="button"
            class="mt-4 rounded-control border border-line bg-white px-5 py-2 text-[13px] text-ink-secondary transition-colors hover:border-primary hover:text-primary"
            @click="fetchLogs(1)"
          >
            {{ t.common.retry }}
          </button>
        </div>

        <template v-else>
          <!-- Tab 行：全部 / 登录日志（登录=auth.* 预设，R5-10） -->
          <div class="flex items-center gap-1 border-b border-line">
            <button
              type="button"
              class="-mb-px border-b-2 px-3 py-1.5 text-[13px] transition-colors"
              :class="tab === 'all' ? 'border-primary font-medium text-primary' : 'border-transparent text-ink-secondary hover:text-ink'"
              @click="onTabChange('all')"
            >
              {{ t.audit.tab_all }}
            </button>
            <button
              type="button"
              class="-mb-px border-b-2 px-3 py-1.5 text-[13px] transition-colors"
              :class="tab === 'login' ? 'border-primary font-medium text-primary' : 'border-transparent text-ink-secondary hover:text-ink'"
              @click="onTabChange('login')"
            >
              {{ t.audit.tab_login }}
            </button>
          </div>

          <!-- 筛选栏：操作者 / 动作类型（按模块分组） / 起止时间 / 对象关键字 / 查询 / 导出 -->
          <div class="flex flex-wrap items-center gap-2">
            <select
              v-model="filterUserId"
              class="rounded-control border border-line bg-white px-2 py-1.5 text-[13px] text-ink outline-none focus:border-primary"
              @change="onSearch"
            >
              <option value="">{{ t.audit.filter_operator }}</option>
              <option v-for="op in operators" :key="op.user_id" :value="op.user_id">
                {{ op.name }}（{{ op.username }}）
              </option>
            </select>
            <select
              v-if="tab === 'all'"
              v-model="filterAction"
              class="max-w-[220px] rounded-control border border-line bg-white px-2 py-1.5 text-[13px] text-ink outline-none focus:border-primary"
              @change="onSearch"
            >
              <option value="">{{ t.audit.filter_action }}</option>
              <optgroup v-for="g in t.action_groups" :key="g.label" :label="g.label">
                <option v-for="item in g.items" :key="item.code" :value="item.code">
                  {{ item.name }} {{ item.code }}
                </option>
              </optgroup>
            </select>
            <input
              v-model="filterFrom"
              type="date"
              class="rounded-control border border-line px-2 py-1.5 text-[13px] text-ink outline-none focus:border-primary"
              @change="onSearch"
            />
            <span class="text-[12px] text-ink-faint">{{ t.usage.range_to }}</span>
            <input
              v-model="filterTo"
              type="date"
              class="rounded-control border border-line px-2 py-1.5 text-[13px] text-ink outline-none focus:border-primary"
              @change="onSearch"
            />
            <input
              v-model="filterKeyword"
              type="text"
              :placeholder="t.audit.filter_keyword_placeholder"
              class="w-40 rounded-control border border-line px-2 py-1.5 text-[13px] text-ink outline-none focus:border-primary"
              @keyup.enter="onSearch"
            />
            <button
              type="button"
              class="rounded-control bg-primary px-3 py-1.5 text-[13px] font-medium text-white transition-colors hover:bg-primary-hover disabled:opacity-50"
              :disabled="loading"
              @click="onSearch"
            >
              {{ t.common.search }}
            </button>
            <div class="flex-1"></div>
            <button
              type="button"
              class="rounded-control border border-line bg-white px-3 py-1.5 text-[13px] text-ink-secondary transition-colors hover:border-primary hover:text-primary disabled:opacity-50"
              :disabled="exporting"
              @click="onExport"
            >
              {{ t.audit.btn_export }}
            </button>
          </div>

          <!-- 首次加载 -->
          <div v-if="loading && !loaded" class="py-16 text-center text-body text-ink-faint">
            {{ t.common.loading }}
          </div>

          <!-- 空结果态 -->
          <div v-else-if="items.length === 0" class="py-16 text-center text-body text-ink-faint">
            {{ t.audit.empty }}
          </div>

          <!-- 表格：时间 | 操作者 | 动作 | 对象 | IP | （登录 Tab：结果） | 详情 -->
          <div v-else class="overflow-x-auto rounded-card border border-line" :class="loading ? 'opacity-60' : ''">
            <table class="tbl w-full border-collapse text-[13px]">
              <thead>
                <tr class="bg-sidebar text-left text-[12px] text-ink-secondary">
                  <th class="px-3 py-2 font-medium">{{ t.audit.col_time }}</th>
                  <th class="px-3 py-2 font-medium">{{ t.audit.col_operator }}</th>
                  <th class="px-3 py-2 font-medium">{{ t.audit.col_action }}</th>
                  <th class="px-3 py-2 font-medium">{{ t.audit.col_target }}</th>
                  <th class="px-3 py-2 font-medium">{{ t.audit.col_ip }}</th>
                  <th v-if="tab === 'login'" class="px-3 py-2 font-medium">{{ t.audit.col_result }}</th>
                  <th class="px-3 py-2 font-medium">{{ t.audit.col_detail }}</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="row in items" :key="row.id" class="border-t border-line">
                  <td class="whitespace-nowrap px-3 py-2 text-ink-secondary">{{ fmtDateTime(row.created_at) }}</td>
                  <td class="whitespace-nowrap px-3 py-2 text-ink">{{ operatorText(row) }}</td>
                  <td class="whitespace-nowrap px-3 py-2">
                    <span class="text-ink">{{ actionNameOf(row.action) }}</span>
                    <span class="ml-1 font-mono text-[11px] text-ink-faint">{{ row.action }}</span>
                  </td>
                  <td class="max-w-[180px] truncate px-3 py-2 font-mono text-[12px] text-ink-secondary">{{ row.target }}</td>
                  <td class="whitespace-nowrap px-3 py-2 font-mono text-[12px]" :class="isLoginFailed(row) ? 'text-[#c0342b]' : 'text-ink-secondary'">
                    {{ row.ip ?? '—' }}
                  </td>
                  <td v-if="tab === 'login'" class="whitespace-nowrap px-3 py-2" :class="isLoginFailed(row) ? 'text-[#c0342b]' : 'text-ink'">
                    {{ loginResultText(row.action, row.detail_json ?? '') }}
                  </td>
                  <td class="max-w-[280px] px-3 py-2">
                    <div class="flex items-center gap-2">
                      <span class="truncate font-mono text-[11px] text-ink-faint">{{ detailSummary(row.detail_json) }}</span>
                      <button
                        v-if="row.detail_json"
                        type="button"
                        class="shrink-0 rounded-control px-1.5 py-0.5 text-[11px] text-primary hover:bg-primary-light"
                        @click="detailJson = row.detail_json"
                      >
                        {{ t.audit.detail_expand }}
                      </button>
                    </div>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>

          <!-- 分页器：◀ 页码 ▶ + 每页 20|50 -->
          <div v-if="loaded && items.length > 0" class="flex items-center justify-between">
            <div class="flex items-center gap-2 text-[13px] text-ink-secondary">
              <button
                type="button"
                class="rounded-control border border-line bg-white px-3 py-1 transition-colors hover:border-primary hover:text-primary disabled:opacity-50"
                :disabled="page <= 1 || loading"
                @click="onPageChange(page - 1)"
              >
                {{ t.audit.page_prev }}
              </button>
              <span>
                {{ t.audit.page_info_prefix }}{{ page }}{{ t.audit.page_info_sep }}{{ totalPages }}{{ t.audit.page_info_suffix }}
              </span>
              <button
                type="button"
                class="rounded-control border border-line bg-white px-3 py-1 transition-colors hover:border-primary hover:text-primary disabled:opacity-50"
                :disabled="page >= totalPages || loading"
                @click="onPageChange(page + 1)"
              >
                {{ t.audit.page_next }}
              </button>
            </div>
            <label class="flex items-center gap-1 text-[13px] text-ink-secondary">
              {{ t.audit.page_size_label }}
              <select
                v-model="size"
                class="rounded-control border border-line bg-white px-2 py-1 text-[13px] outline-none focus:border-primary"
                @change="onSizeChange"
              >
                <option :value="20">20</option>
                <option :value="50">50</option>
              </select>
              {{ t.audit.page_size_unit }}
            </label>
          </div>
        </template>
      </div>
    </div>

    <!-- detail_json 格式化弹层（等宽/缩进/可复制） -->
    <AuditDetailDialog v-if="detailJson !== null" :detail-json="detailJson" @close="detailJson = null" />
  </div>
</template>
