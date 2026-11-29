<script setup lang="ts">
/**
 * 历史会话整页只读回放详情（2026-10-16 流水页目录改版 模块3，设计稿 CG08，路由 /dev/history/:id）。
 * 现网该模块只有列表 + 「点卡片直接续聊」，没有对象详情——本视图补齐「不改变当前对话上下文就能读完一个会话」：
 * CatalogDetail hero（标题 + 状态徽 + 一行元信息 + 操作组）→ 页签（消息 / 元数据）→ 左回放 / 右信息栏。
 *
 * 取数：GET /chat/sessions/{id}（现成端点，agent_name / agent_status / expert 三字段 /
 * channel 双字段 / source / created_at / updated_at）
 * 1 次；消息区复用 SessionReplay（内部走 openTaskSession 既有回放管线，自带只读横幅与
 * 「当前对话正在生成中不劫持」护栏，横幅文案由 banner prop 给，不再重复画）。
 * 请求口径：本页自己只发 1 个（详情），不为每一行/每一个字段再发请求；
 * 消息数**不在 SessionOut 里**，由列表跳转经 query.n 带上（详见 messageCount 注释），直链进入时该项不显示。
 *
 * 继续对话（唯一会切会话态的动作）：先清 taskReplay/previewMode，会话不同才 openSession，
 * 再回 /chat——回放态与续聊态的分工就是本页存在的理由（§8 第 2 条）。
 * 只读口径：重命名/置顶/删除走 hero 操作组，删除与列表同一套内联二次确认（禁 window.confirm），
 * 删完回列表；动作后 fetchOne() 回刷详情。
 * 文案来自 components/chat/texts.json 的 historyDetail 段；智能体下线提示沿用既有
 * chatErrorText(40304)「该智能体已下线，本会话仅供回看」，不新造重复语义。
 */
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ApiError, BIZ } from '../api/http'
import { exportSessionFile, getSession } from '../api/chat'
import CatalogDetail from '../components/catalog/CatalogDetail.vue'
import type { CatalogTag } from '../components/catalog/CatalogCard.vue'
import SessionReplay from '../components/chat/SessionReplay.vue'
import { CAT_ICON } from '../components/catalog/catalogShared'
import { chatErrorText, useChatStore } from '../stores/chat'
import { useToast } from '../composables/useToast'
import { fmtDateTime } from '../utils/format'
import chatTexts from '../components/chat/texts.json'
import type { ChatSessionDetail } from '../types'

const d = chatTexts.historyDetail

const route = useRoute()
const router = useRouter()
const chat = useChatStore()
const toast = useToast()

const sessionId = computed(() => Number(route.params.id))

const detail = ref<ChatSessionDetail | null>(null)
const loading = ref(true)
const errorText = ref('')
const tab = ref('messages')

/** 消息数：SessionOut.message_count（2026-10-16 流水页目录改版 additive，单条 COUNT 无 N+1） */
const messageCount = computed<number | null>(() => detail.value?.message_count ?? null)

/** 会话来源（user=用户对话 / task=任务系统会话）；后端 SessionOut 已回显 */
const source = computed<string>(() => detail.value?.source ?? 'user')
const isTask = computed(() => source.value === 'task')
const agentOffline = computed(
  () => detail.value !== null && detail.value.agent_status !== 'published',
)

const tabs = computed(() => [
  {
    key: 'messages',
    label:
      messageCount.value === null
        ? d.tab_messages_unknown
        : d.tab_messages.replace('{n}', String(messageCount.value)),
  },
  { key: 'meta', label: d.tab_meta },
])

const statusTags = computed<CatalogTag[]>(() => {
  const s = detail.value
  if (!s) return []
  const out: CatalogTag[] = []
  if (s.is_pinned) out.push({ text: d.tag_pinned, tone: 'ink' })
  else if (isTask.value) out.push({ text: chatTexts.task.badge, tone: 'skill' })
  if (messageCount.value !== null) {
    out.push({ text: d.tag_messages.replace('{n}', String(messageCount.value)), tone: 'muted' })
  }
  return out
})

const subtitle = computed(() => {
  const s = detail.value
  if (!s) return ''
  return d.hero_sub
    .replace('{agent}', s.agent_name)
    .replace('{source}', isTask.value ? d.source_task : d.source_user)
    .replace('{created}', fmtDateTime(s.created_at))
    .replace('{updated}', fmtDateTime(s.updated_at))
})

function statusText(status: string): string {
  if (status === 'published') return d.status_published
  if (status === 'draft') return d.status_draft
  if (status === 'offline') return d.status_offline
  return status
}

/** 会话级通道：channel_name 优先，已删除时回落 code，都空才是「未绑定（走智能体默认通道）」 */
const channelText = computed(() => {
  const s = detail.value
  if (!s) return ''
  const name = s.channel_name ?? s.channel_code
  return name || d.channel_none
})
const expertText = computed(() => detail.value?.expert_name || d.none)

function idText(): string {
  return d.id_prefix.replace('{id}', String(sessionId.value))
}

function fail(e: unknown): void {
  toast.show(chatErrorText(e instanceof ApiError ? e.code : -1), 'error')
}

// ---------- 主接口 ----------
async function fetchOne(): Promise<void> {
  loading.value = true
  errorText.value = ''
  try {
    detail.value = await getSession(sessionId.value)
  } catch (e) {
    const code = e instanceof ApiError ? e.code : -1
    errorText.value = code === BIZ.NOT_FOUND ? d.not_found : chatErrorText(code)
  } finally {
    loading.value = false
  }
}

onMounted(fetchOne)

// ---------- 继续对话（唯一切会话态的动作） ----------
const continuing = ref(false)
async function continueChat(): Promise<void> {
  const s = detail.value
  if (!s || continuing.value) return
  continuing.value = true
  try {
    chat.taskReplay = false
    chat.previewMode = false
    if (chat.sessionId !== s.id) await chat.openSession(s.id)
    void router.push('/chat')
  } catch (e) {
    fail(e)
  } finally {
    continuing.value = false
  }
}

// ---------- 导出 / 重命名 / 置顶 / 删除 ----------
const exporting = ref(false)
async function onExport(): Promise<void> {
  if (exporting.value) return
  exporting.value = true
  try {
    await exportSessionFile(sessionId.value)
    toast.show(d.export_done, 'success')
  } catch (e) {
    fail(e)
  } finally {
    exporting.value = false
  }
}

const renaming = ref(false)
const renameOpen = ref(false)
const renameTitle = ref('')

function startRename(): void {
  confirmDelete.value = false
  renameOpen.value = true
  renameTitle.value = detail.value?.title ?? ''
}

function cancelRename(): void {
  renameOpen.value = false
  renameTitle.value = ''
}

async function saveRename(): Promise<void> {
  const s = detail.value
  if (!s || renaming.value) return
  const title = renameTitle.value.trim()
  if (title.length === 0) {
    toast.show(d.rename_empty, 'error')
    return
  }
  if (title === s.title) {
    cancelRename()
    return
  }
  renaming.value = true
  try {
    await chat.renameSession(s.id, title)
    cancelRename()
    await fetchOne()
  } catch (e) {
    fail(e)
  } finally {
    renaming.value = false
  }
}

function onRenameKeydown(e: KeyboardEvent): void {
  if (e.key === 'Enter') {
    e.preventDefault()
    void saveRename()
  } else if (e.key === 'Escape') {
    cancelRename()
  }
}

const pinning = ref(false)
/** 与列表页同一分支：侧栏 state 里有这一行才走 store action（顺带维护侧栏排序），否则直连接口 */
async function onTogglePin(): Promise<void> {
  const s = detail.value
  if (!s || pinning.value) return
  pinning.value = true
  try {
    await chat.togglePin(s.id, !s.is_pinned)
    await fetchOne()
  } catch (e) {
    fail(e)
  } finally {
    pinning.value = false
  }
}

const confirmDelete = ref(false)
const deleting = ref(false)
async function doDelete(): Promise<void> {
  const s = detail.value
  if (!s || deleting.value) return
  deleting.value = true
  try {
    await chat.removeSession(s.id)
    toast.show(d.delete_done, 'success')
    void router.push('/dev/history')
  } catch (e) {
    deleting.value = false
    confirmDelete.value = false
    fail(e)
  }
}

function back(): void {
  void router.push('/dev/history')
}
</script>

<template>
  <div class="flex flex-1 flex-col overflow-hidden">
    <CatalogDetail
      :title="detail?.title ?? '—'"
      :subtitle="subtitle"
      :status-tags="statusTags"
      :icon-path="isTask ? CAT_ICON.task : 'M21 12a8 8 0 0 1-8 8H7l-4 3v-6a8 8 0 1 1 18-5z'"
      :tabs="tabs"
      :back-label="d.back"
      :loading="loading"
      :loading-text="d.loading"
      :error-text="errorText"
      v-model:tab="tab"
      @back="back"
      @retry="fetchOne"
    >
      <!-- hero 操作组：继续对话（主按钮，唯一切会话态）+ 导出 / 重命名 / 置顶 / 删除 -->
      <template #actions>
        <template v-if="detail">
          <button
            type="button"
            class="cat-btn cat-btn--dark"
            :disabled="continuing"
            @click="continueChat"
          >
            {{ d.op_continue }}
          </button>
          <button type="button" class="cat-btn" :disabled="exporting" @click="onExport">{{ d.op_export }}</button>
          <button type="button" class="cat-btn" @click="startRename">{{ d.op_rename }}</button>
          <button type="button" class="cat-btn" :disabled="pinning" @click="onTogglePin">
            {{ detail.is_pinned ? d.op_unpin : d.op_pin }}
          </button>
          <button type="button" class="cat-btn cat-btn--danger" @click="confirmDelete = true">{{ d.op_delete }}</button>
        </template>
      </template>

      <template #content>
        <!-- 危险/需确认动作统一内联确认条（§1 定稿，禁 window.confirm） -->
        <div v-if="renameOpen" class="mb-3 flex flex-wrap items-center gap-2 rounded-control border border-line bg-sidebar px-3 py-2" @click.stop>
          <span class="shrink-0 text-[12px] text-ink-secondary">{{ d.rename_title }}</span>
          <input
            v-model="renameTitle"
            type="text"
            maxlength="200"
            :placeholder="d.rename_placeholder"
            class="min-w-[180px] flex-1 rounded-control border border-primary px-2 py-1 text-[13px] text-ink outline-none ring-2 ring-primary/20"
            @keydown="onRenameKeydown"
          />
          <button
            type="button"
            class="rounded-control bg-primary px-3 py-1 text-[12px] font-medium text-white hover:bg-primary-hover disabled:opacity-60"
            :disabled="renaming"
            @click="saveRename"
          >
            {{ d.rename_save }}
          </button>
          <button
            type="button"
            class="rounded-control border border-line bg-white px-3 py-1 text-[12px] text-ink-secondary hover:bg-sidebar"
            @click="cancelRename"
          >
            {{ d.rename_cancel }}
          </button>
        </div>
        <div v-else-if="confirmDelete" class="cat-confirm mb-3">
          <span class="flex-1">{{ d.delete_confirm }}</span>
          <button
            type="button"
            class="rounded-control bg-[#c0342b] px-3 py-1 text-[12px] font-medium text-white hover:bg-[#c0342b] disabled:opacity-60"
            :disabled="deleting"
            @click="doDelete"
          >
            {{ d.delete_yes }}
          </button>
          <button
            type="button"
            class="rounded-control border border-line bg-white px-3 py-1 text-[12px] text-ink-secondary hover:bg-sidebar"
            @click="confirmDelete = false"
          >
            {{ d.delete_no }}
          </button>
        </div>

        <template v-if="detail">
          <!-- 消息：整页只读回放（SessionReplay 自带横幅与「不劫持」护栏，这里只补智能体下线提示） -->
          <div v-if="tab === 'messages'" class="flex min-h-[360px] flex-col">
            <div
              v-if="agentOffline"
              class="mb-2 rounded-control border border-[#f5c2c7] bg-[#fef2f2] px-3 py-2 text-[12px] text-[#c0342b]"
            >
              {{ chatErrorText(BIZ.AGENT_OFFLINE) }}
            </div>
            <SessionReplay :session-id="sessionId" :banner="d.replay_banner" :preload="detail" />
          </div>

          <!-- 元数据：会话标识 / 会话级绑定 / 时间（含卡片上没有的原始 code 字段） -->
          <template v-else>
            <div class="cat-sec">
              <div class="cat-sec__h">{{ d.sec_identify }}</div>
              <div class="cat-sec__b">
                <div class="flex flex-col gap-3">
                  <div>
                    <div class="cat-kv__k">{{ d.kv_title }}</div>
                    <div class="cat-kv__v">{{ detail.title }}</div>
                  </div>
                  <div>
                    <div class="cat-kv__k">{{ d.kv_id }}</div>
                    <div class="cat-kv__v font-mono">{{ idText() }}</div>
                  </div>
                  <div>
                    <div class="cat-kv__k">{{ d.kv_agent }}</div>
                    <div class="cat-kv__v">{{ detail.agent_name }}</div>
                  </div>
                  <div>
                    <div class="cat-kv__k">{{ d.kv_agent_code }}</div>
                    <div class="cat-kv__v font-mono text-[12px]">{{ detail.agent_code }}</div>
                  </div>
                  <div>
                    <div class="cat-kv__k">{{ d.kv_agent_status }}</div>
                    <div class="cat-kv__v">
                      <span
                        class="cat-tag"
                        :class="agentOffline ? 'bg-[#fef2f2] text-[#c0342b]' : 'bg-[#ecfdf3] text-[#12805c]'"
                      >{{ statusText(detail.agent_status) }}</span>
                      <span class="ml-1 font-mono text-[11px] text-ink-faint">{{ detail.agent_status }}</span>
                    </div>
                  </div>
                  <div>
                    <div class="cat-kv__k">{{ d.kv_source }}</div>
                    <div class="cat-kv__v">{{ isTask ? d.source_task : d.source_user }}<span class="ml-1 font-mono text-[11px] text-ink-faint">{{ source }}</span></div>
                  </div>
                  <div v-if="messageCount !== null">
                    <div class="cat-kv__k">{{ d.kv_messages }}</div>
                    <div class="cat-kv__v font-mono">{{ messageCount }}</div>
                  </div>
                </div>
              </div>
            </div>
            <div class="cat-sec">
              <div class="cat-sec__h">{{ d.sec_binding }}</div>
              <div class="cat-sec__b">
                <div class="flex flex-col gap-3">
                  <div>
                    <div class="cat-kv__k">{{ d.kv_expert }}</div>
                    <div class="cat-kv__v" :class="{ 'text-ink-faint': !detail.expert_name }">
                      {{ expertText }}
                      <span v-if="detail.expert_code" class="ml-1 font-mono text-[11px] text-ink-faint">{{ detail.expert_code }}</span>
                    </div>
                  </div>
                  <div>
                    <div class="cat-kv__k">{{ d.kv_channel }}</div>
                    <div class="cat-kv__v" :class="{ 'text-ink-faint': !detail.channel_code }">
                      {{ channelText }}
                      <span v-if="detail.channel_code && !detail.channel_name" class="ml-1 font-mono text-[11px] text-ink-faint">{{ detail.channel_code }}</span>
                    </div>
                  </div>
                </div>
              </div>
            </div>
            <div class="cat-sec">
              <div class="cat-sec__h">{{ d.sec_time }}</div>
              <div class="cat-sec__b">
                <div class="flex flex-col gap-3">
                  <div>
                    <div class="cat-kv__k">{{ d.kv_created }}</div>
                    <div class="cat-kv__v font-mono text-[12px]">{{ fmtDateTime(detail.created_at) }}</div>
                  </div>
                  <div>
                    <div class="cat-kv__k">{{ d.kv_updated }}</div>
                    <div class="cat-kv__v font-mono text-[12px]">{{ fmtDateTime(detail.updated_at) }}</div>
                  </div>
                </div>
              </div>
            </div>
          </template>
        </template>
      </template>

      <!-- 右信息栏（CG08 固定放法）：标识 / 状态 / 会话级绑定 / 时间 -->
      <template #aside>
        <div v-if="detail" class="cat-kv">
          <div>
            <div class="cat-kv__k">{{ d.kv_id }}</div>
            <div class="cat-kv__v font-mono">{{ idText() }}</div>
          </div>
          <div>
            <div class="cat-kv__k">{{ d.kv_agent }}</div>
            <div class="cat-kv__v">
              {{ detail.agent_name }}<span class="ml-1 text-[11px] text-ink-faint">（{{ statusText(detail.agent_status) }}）</span>
            </div>
          </div>
          <div>
            <div class="cat-kv__k">{{ d.kv_source }}</div>
            <div class="cat-kv__v">{{ isTask ? d.source_task : d.source_user }}</div>
          </div>
          <div v-if="messageCount !== null">
            <div class="cat-kv__k">{{ d.kv_messages }}</div>
            <div class="cat-kv__v font-mono">{{ messageCount }}</div>
          </div>
          <div>
            <div class="cat-kv__k">{{ d.kv_expert }}</div>
            <div class="cat-kv__v" :class="{ 'text-ink-faint': !detail.expert_name }">{{ expertText }}</div>
          </div>
          <div>
            <div class="cat-kv__k">{{ d.kv_channel }}</div>
            <div class="cat-kv__v" :class="{ 'text-ink-faint': !detail.channel_code }">{{ channelText }}</div>
          </div>
          <div>
            <div class="cat-kv__k">{{ d.kv_created }}</div>
            <div class="cat-kv__v font-mono text-[12px]">{{ fmtDateTime(detail.created_at) }}</div>
          </div>
          <div>
            <div class="cat-kv__k">{{ d.kv_updated }}</div>
            <div class="cat-kv__v font-mono text-[12px]">{{ fmtDateTime(detail.updated_at) }}</div>
          </div>
        </div>
        <div v-if="detail" class="cat-sec mt-3">
          <div class="cat-sec__h">{{ d.kv_binding }}</div>
          <div class="cat-sec__b text-[12px] text-ink-faint">{{ d.kv_binding_note }}</div>
        </div>
      </template>
    </CatalogDetail>
  </div>
</template>
