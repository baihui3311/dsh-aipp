<script setup lang="ts">
/**
 * 会话审计查看页（024 批次5③，/dev/sessions，权限点 session:read）：
 * - 跨用户只读会话列表（keyword 模糊匹配标题/用户名，含已删除会话，updated_at 倒序）
 * - 会话原始详情：原始消息流+meta_json 全量原样（含撤回墓碑行 hidden=true，不脱敏）
 * - 越权直达：首接口 40301 统一错误面板；demo 菜单由服务端 catalog 过滤零特判
 */
import { computed, onMounted, ref } from 'vue'
import { adminGetSession, adminListSessions } from '../api/chat'
import { ApiError } from '../api/http'
import { adminErrorText } from '../components/admin/adminShared'
import { useToast } from '../composables/useToast'
import { fmtDateTime } from '../utils/format'
import type { AdminMessageOut, AdminSessionInfo, AdminSessionSummary } from '../types'
import PageHead from '../components/page/PageHead.vue'

const toast = useToast()

const keyword = ref('')
const items = ref<AdminSessionSummary[]>([])
const total = ref(0)
const page = ref(1)
const size = ref(20)
const loading = ref(false)
const loaded = ref(false)
const errorCode = ref<number | null>(null)

const detail = ref<AdminSessionInfo | null>(null)
const messages = ref<AdminMessageOut[]>([])
const detailLoading = ref(false)

const totalPages = computed(() => Math.max(1, Math.ceil(total.value / size.value)))

async function fetchList(targetPage: number): Promise<void> {
  loading.value = true
  errorCode.value = null
  try {
    const data = await adminListSessions(targetPage, size.value, keyword.value)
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
  void fetchList(1)
}

function onPageChange(next: number): void {
  if (next < 1 || next > totalPages.value || next === page.value) return
  void fetchList(next)
}

async function openDetail(id: number): Promise<void> {
  if (detailLoading.value) return
  detailLoading.value = true
  try {
    const data = await adminGetSession(id)
    detail.value = data.session
    messages.value = data.messages
  } catch (e) {
    const code = e instanceof ApiError ? e.code : -1
    toast.show(adminErrorText(code), 'error')
  } finally {
    detailLoading.value = false
  }
}

function backToList(): void {
  detail.value = null
  messages.value = []
}

/** 消息正文摘要：content.text 优先（tool/confirm 行回退整段 JSON） */
function contentText(m: AdminMessageOut): string {
  const text = m.content?.text
  if (typeof text === 'string' && text.length > 0) return text
  return JSON.stringify(m.content, null, 2)
}

function metaJson(m: AdminMessageOut): string {
  return JSON.stringify(m.meta, null, 2)
}

function statusText(s: string): string {
  if (s === 'active') return '活跃'
  if (s === 'deleted') return '已删除'
  return s
}

onMounted(() => {
  void fetchList(1)
})
</script>

<template>
  <div class="flex flex-1 flex-col overflow-hidden bg-white">
    <!-- 顶栏：标题 + 计数 -->
    <PageHead title="会话审计" desc="跨用户只读视图，含已删除会话">
      <template #meta>
        <span v-if="loaded && errorCode === null && detail === null" class="shrink-0 text-[12px] text-ink-faint">
          共 {{ total }} 个会话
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
            @click="fetchList(1)"
          >
            重试
          </button>
        </div>

        <!-- ==================== 原始详情视图 ==================== -->
        <template v-else-if="detail !== null">
          <div class="flex items-center justify-between">
            <button
              type="button"
              class="rounded-control border border-line bg-white px-3 py-1.5 text-[13px] text-ink-secondary transition-colors hover:border-primary hover:text-primary"
              @click="backToList"
            >
              ← 返回列表
            </button>
            <div class="text-[12px] text-ink-faint">原始消息流（含撤回墓碑行，未脱敏）</div>
          </div>

          <!-- 会话信息块 -->
          <div class="rounded-card border border-line p-4">
            <div class="mb-2 flex items-center gap-2">
              <span class="text-body font-medium text-ink">{{ detail.title || `会话 #${detail.id}` }}</span>
              <span class="rounded bg-sidebar px-1.5 py-0.5 font-mono text-[11px] text-ink-secondary">#{{ detail.id }}</span>
              <span
                class="rounded px-1.5 py-0.5 text-[11px]"
                :class="detail.status === 'active' ? 'bg-[#ecfdf3] text-[#12805c]' : 'bg-sidebar text-ink-faint'"
              >
                {{ statusText(detail.status) }}
              </span>
            </div>
            <div class="grid grid-cols-2 gap-x-6 gap-y-1 text-[12px] text-ink-secondary md:grid-cols-3">
              <div>用户：{{ detail.user_name }}（{{ detail.username }}）</div>
              <div>智能体：{{ detail.agent_name }}（{{ detail.agent_code }}）</div>
              <div>来源：{{ detail.source }}</div>
              <div>创建：{{ fmtDateTime(detail.created_at) }}</div>
              <div>更新：{{ fmtDateTime(detail.updated_at) }}</div>
              <div>摘要边界：seq {{ detail.summary_seq ?? '—' }}</div>
            </div>
            <div v-if="detail.summary" class="mt-2 rounded bg-sidebar p-2 text-[12px] text-ink-secondary">
              <div class="mb-1 text-ink-faint">滚动摘要：</div>
              <div class="whitespace-pre-wrap">{{ detail.summary }}</div>
            </div>
            <div v-if="detail.initial_state" class="mt-2 rounded bg-sidebar p-2 font-mono text-[11px] text-ink-secondary">
              <div class="mb-1 font-sans text-ink-faint">初始背景种子：</div>
              <div class="whitespace-pre-wrap">{{ JSON.stringify(detail.initial_state, null, 2) }}</div>
            </div>
          </div>

          <!-- 原始消息流 -->
          <div class="flex flex-col gap-2">
            <div
              v-for="m in messages"
              :key="m.id"
              class="rounded-card border p-3"
              :class="m.hidden ? 'border-dashed border-line bg-sidebar opacity-70' : 'border-line'"
            >
              <div class="mb-1 flex flex-wrap items-center gap-2 text-[11px] text-ink-faint">
                <span class="font-mono">seq {{ m.seq }}</span>
                <span
                  class="rounded px-1.5 py-0.5 font-mono"
                  :class="m.role === 'user' ? 'bg-primary-light text-primary' : 'bg-sidebar text-ink-secondary'"
                >{{ m.role }}/{{ m.msg_type }}</span>
                <span v-if="m.hidden" class="rounded bg-[#fef0f0] px-1.5 py-0.5 text-[#c0342b]">已撤回墓碑</span>
                <span v-if="m.truncated" class="rounded bg-[#fffaeb] px-1.5 py-0.5 text-[#b25e09]">已截断</span>
                <span v-if="m.model" class="font-mono">{{ m.model }}</span>
                <span v-if="m.tokens_out !== null">out {{ m.tokens_out }}</span>
                <span>{{ fmtDateTime(m.created_at) }}</span>
              </div>
              <div class="whitespace-pre-wrap break-words text-[13px] text-ink">{{ contentText(m) }}</div>
              <details v-if="m.meta" class="mt-2">
                <summary class="cursor-pointer text-[11px] text-primary">meta</summary>
                <pre class="mt-1 overflow-x-auto rounded bg-sidebar p-2 font-mono text-[11px] text-ink-secondary">{{ metaJson(m) }}</pre>
              </details>
            </div>
            <div v-if="messages.length === 0 && !detailLoading" class="py-8 text-center text-body text-ink-faint">
              该会话无消息
            </div>
          </div>
        </template>

        <!-- ==================== 列表视图 ==================== -->
        <template v-else>
          <!-- 搜索栏 -->
          <div class="flex items-center gap-2">
            <input
              v-model="keyword"
              type="text"
              placeholder="按标题或用户名模糊搜索"
              class="w-56 rounded-control border border-line px-2 py-1.5 text-[13px] text-ink outline-none focus:border-primary"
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
          <div v-else-if="items.length === 0" class="py-16 text-center text-body text-ink-faint">暂无会话</div>

          <!-- 表格：ID | 标题 | 用户 | 智能体 | 状态 | 消息数 | 更新时间 | 操作 -->
          <div v-else class="overflow-x-auto rounded-card border border-line" :class="loading ? 'opacity-60' : ''">
            <table class="tbl w-full border-collapse text-[13px]">
              <thead>
                <tr class="bg-sidebar text-left text-[12px] text-ink-secondary">
                  <th class="px-3 py-2 font-medium">ID</th>
                  <th class="px-3 py-2 font-medium">标题</th>
                  <th class="px-3 py-2 font-medium">用户</th>
                  <th class="px-3 py-2 font-medium">智能体</th>
                  <th class="px-3 py-2 font-medium">状态</th>
                  <th class="text-right px-3 py-2 font-medium">消息数</th>
                  <th class="px-3 py-2 font-medium">更新时间</th>
                  <th class="px-3 py-2 font-medium">操作</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="row in items" :key="row.id" class="border-t border-line">
                  <td class="whitespace-nowrap px-3 py-2 font-mono text-[12px] text-ink-secondary">{{ row.id }}</td>
                  <td class="max-w-[200px] truncate px-3 py-2 text-ink">{{ row.title }}</td>
                  <td class="whitespace-nowrap px-3 py-2 text-ink">{{ row.user_name }}（{{ row.username }}）</td>
                  <td class="whitespace-nowrap px-3 py-2 font-mono text-[12px] text-ink-secondary">{{ row.agent_code }}</td>
                  <td class="whitespace-nowrap px-3 py-2">
                    <span :class="row.status === 'active' ? 'text-ink' : 'text-ink-faint'">{{ statusText(row.status) }}</span>
                  </td>
                  <td class="text-right whitespace-nowrap px-3 py-2 text-ink-secondary">{{ row.message_count }}</td>
                  <td class="whitespace-nowrap px-3 py-2 text-ink-secondary">{{ fmtDateTime(row.updated_at) }}</td>
                  <td class="whitespace-nowrap px-3 py-2">
                    <button
                      type="button"
                      class="rounded-control px-1.5 py-0.5 text-[12px] text-primary hover:bg-primary-light"
                      :disabled="detailLoading"
                      @click="openDetail(row.id)"
                    >
                      查看
                    </button>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>

          <!-- 分页器 -->
          <div v-if="loaded && items.length > 0" class="flex items-center justify-between">
            <div class="flex items-center gap-2 text-[13px] text-ink-secondary">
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
          </div>
        </template>
      </div>
    </div>
  </div>
</template>
