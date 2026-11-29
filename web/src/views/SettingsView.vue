<script setup lang="ts">
/**
 * 个人设置（路由 /settings 静态路由仅登录校验；侧栏底部「设置」齿轮入口）。
 * - 个人资料只读卡：姓名/登录名/角色（catalog user 块优先、登录档案兜底，UserCard 同口径）；
 *   无自助资料修改接口，展示层提示由管理员维护
 * - 修改密码：POST /auth/change-password（token_version+1 旧 token 全失效）；
 *   策略与错误分支同 ChangePasswordView（40101 旧密码不正确 / 40001 不合策略），
 *   成功 → 清本地会话 → 跳登录页
 * 文案全部来自 components/settings/texts.json（UI 框架层常量）。
 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { changePassword } from '../api/auth'
import { getClientSetupInfo, type ClientSetupInfo } from '../api/client'
import { ApiError, BIZ } from '../api/http'
import { useAuthStore } from '../stores/auth'
import { useCatalogStore } from '../stores/catalog'
import { useChatStore } from '../stores/chat'
import { useDatasourceStore } from '../stores/datasource'
import { useToast } from '../composables/useToast'
import { useTheme, type ThemePref } from '../composables/useTheme'
import { useSkin, type SkinId } from '../composables/useSkin'
import texts from '../components/settings/texts.json'
import { fmtDateTime } from '../utils/format'
import { createMyMcpConn, listMyMcpConns, revokeMyMcpConn, type McpConnItem } from '../api/mcpConn'
import { clearMemories, consolidateMemories, deleteMemory, listMemories, type MemoryItem } from '../api/memory'

const auth = useAuthStore()
const catalog = useCatalogStore()
const chat = useChatStore()
const datasource = useDatasourceStore()
const router = useRouter()
const toast = useToast()
const t = texts.settings

const displayName = computed(() => catalog.user?.name ?? auth.user?.name ?? '')
const username = computed(() => auth.user?.username ?? '')
const roleLabel = computed(() => catalog.user?.role_label ?? auth.roleLabel)
const avatarText = computed(() => catalog.user?.avatar_text ?? displayName.value.slice(0, 1))

// ---------- 外观（配色轴四选一 + 跟随系统 / 版式轴二选一，两轴正交，localStorage 记忆） ----------
const { pref, setTheme } = useTheme()
const { skin, setSkin } = useSkin()
const themeOptions: Array<{ id: ThemePref; label: string; desc: string }> = [
  { id: 'logo-blue', label: t.appearance_logo_blue, desc: t.appearance_logo_blue_desc },
  { id: 'classic', label: t.appearance_classic, desc: t.appearance_classic_desc },
  { id: 'chatgpt', label: t.appearance_chatgpt, desc: t.appearance_chatgpt_desc },
  { id: 'dark', label: t.appearance_dark, desc: t.appearance_dark_desc },
  { id: 'system', label: t.appearance_system, desc: t.appearance_system_desc },
]
const skinOptions: Array<{ id: SkinId; label: string; desc: string }> = [
  { id: 'office', label: t.appearance_skin_office, desc: t.appearance_skin_office_desc },
  { id: 'chatgpt', label: t.appearance_skin_chatgpt, desc: t.appearance_skin_chatgpt_desc },
]

// ---------- 桌面客户端安装包（/client-setup 免鉴权端点；未部署隐藏入口） ----------
/** 取不到信息时的占位（含全部字段，避免端点加字段后这里静默漏一项） */
const SETUP_UNAVAILABLE: ClientSetupInfo = {
  available: false,
  filename: null,
  size_bytes: null,
  version: null,
  built_at: null,
  server_version: null,
}
const setupInfo = ref<ClientSetupInfo | null>(null)
const setupLoaded = ref(false)
const setupSizeText = computed(() => {
  const n = setupInfo.value?.size_bytes
  if (!n || n <= 0) return ''
  return (n / 1024 / 1024).toFixed(1) + ' MB'
})
/** 安装包生成时间（后端取 exe mtime）；拿不到就不显示这一项，不编时间 */
const setupBuiltText = computed(() => fmtDateTime(setupInfo.value?.built_at ?? null))

/**
 * 当前桌面客户端壳版本：Electron 默认 UA 带 `<产品名>/<版本>` 段，解析在 `Electron/` 之前。
 * 解析不出就整行不显示——宁可少给一项，也不拿 Electron 运行时版本冒充产品版本。
 */
const clientShellVersion = computed(() => {
  const ua = navigator.userAgent
  if (!ua.includes('Electron')) return ''
  const m = ua.match(/(?:^|\s)(?:M10 Agent|m10-agent-client)\/([0-9][0-9.]*)/)
  return m ? m[1] : ''
})

/** 点分数字版本比较（'1.4.10' > '1.4.2'）；字符串比较会在两位数进位时判反 */
function cmpVersion(a: string, b: string): number {
  const pa = a.split('.').map((x) => Number(x) || 0)
  const pb = b.split('.').map((x) => Number(x) || 0)
  for (let i = 0; i < Math.max(pa.length, pb.length); i += 1) {
    const d = (pa[i] ?? 0) - (pb[i] ?? 0)
    if (d !== 0) return d
  }
  return 0
}

/** 更新态只在「CS 内 + 解析到壳版本 + 服务端有包版本」三件齐全时给，BS 浏览器里没有当前客户端 */
const clientUpdateState = computed(() => {
  const cur = clientShellVersion.value
  const latest = setupInfo.value?.version ?? ''
  if (!cur || !latest) return ''
  // 本机比服务器上的包还新（灰度/回迁机器）时不能说"可更新到旧版本"，按已是最新处理
  return cmpVersion(cur, latest) < 0
    ? t.update_state_available.replace('{version}', latest)
    : t.update_state_latest
})

/** 徽标配色走既有语义档：可更新＝警告橙，已是最新＝成功绿 */
const clientUpdateClass = computed(() =>
  clientUpdateState.value === t.update_state_latest
    ? 'bg-[#ecfdf3] text-[#12805c]'
    : 'bg-[#fffaeb] text-[#b25e09]',
)
// ---------- 我的 MCP 连接（043 自助；owner=self，明文 Key 仅一次） ----------
const myConns = ref<McpConnItem[]>([])
const myConnKeyOnce = ref('')
const myConnBusy = ref(false)

async function fetchMyConns(): Promise<void> {
  try {
    myConns.value = (await listMyMcpConns()).items
  } catch {
    myConns.value = []
  }
}

async function createMyConn(): Promise<void> {
  myConnBusy.value = true
  try {
    const out = await createMyMcpConn({})
    myConnKeyOnce.value = out.api_key_once ?? ''
    toast.show('连接已生成，密钥仅本次显示', 'success')
    await fetchMyConns()
  } catch (e) {
    toast.show(e instanceof ApiError ? e.message : '生成失败', 'error')
  } finally {
    myConnBusy.value = false
  }
}

async function revokeConn(id: number): Promise<void> {
  try {
    await revokeMyMcpConn(id)
    toast.show('已吊销', 'success')
    await fetchMyConns()
  } catch (e) {
    toast.show(e instanceof ApiError ? e.message : '吊销失败', 'error')
  }
}

// ---------- 对话记忆（2.1.47：列表/搜索/删除/清空/整理） ----------
const memories = ref<MemoryItem[]>([])
const memTotal = ref(0)
const memKeyword = ref('')
const memBusy = ref(false)
const memConsolidating = ref(false)

async function fetchMemories(): Promise<void> {
  memBusy.value = true
  try {
    const out = await listMemories(1, 100, memKeyword.value)
    memories.value = out.items
    memTotal.value = out.total
  } catch {
    memories.value = []
    memTotal.value = 0
  } finally {
    memBusy.value = false
  }
}

function memUsageText(c: MemoryItem): string {
  const parts: string[] = []
  if (c.usage_count > 0) parts.push(t.mem_usage.replace('{n}', String(c.usage_count)))
  if (c.last_used_at) parts.push(t.mem_last_used.replace('{time}', c.last_used_at))
  return parts.join(' · ')
}

async function removeMemory(id: number): Promise<void> {
  try {
    await deleteMemory(id)
    toast.show(t.mem_deleted_toast, 'success')
    await fetchMemories()
  } catch {
    toast.show(t.mem_fail_toast, 'error')
  }
}

async function clearAllMemories(): Promise<void> {
  if (!window.confirm(t.mem_clear_confirm)) return
  try {
    const out = await clearMemories()
    toast.show(t.mem_cleared_toast.replace('{n}', String(out.removed)), 'success')
    await fetchMemories()
  } catch {
    toast.show(t.mem_fail_toast, 'error')
  }
}

async function consolidateNow(): Promise<void> {
  memConsolidating.value = true
  try {
    const out = await consolidateMemories()
    toast.show(out.scheduled ? t.mem_consolidate_toast : t.mem_consolidate_skip_toast, out.scheduled ? 'success' : 'info')
  } catch {
    toast.show(t.mem_fail_toast, 'error')
  } finally {
    memConsolidating.value = false
  }
}

onMounted(async () => {
  void fetchMyConns()
  void fetchMemories()
  try {
    setupInfo.value = await getClientSetupInfo()
  } catch {
    setupInfo.value = SETUP_UNAVAILABLE
  } finally {
    setupLoaded.value = true
  }
})

// ---------- 修改密码（ChangePasswordView 同口径） ----------
const oldPwd = ref('')
const newPwd = ref('')
const confirmPwd = ref('')
const submitting = ref(false)
const errorText = ref('')

/** 新密码策略：≥8 位且含大小写字母+数字（与后端 UserCreateIn 同规则） */
const policyOk = computed(() => /^(?=.*[a-z])(?=.*[A-Z])(?=.*\d).{8,128}$/.test(newPwd.value))
const confirmOk = computed(() => confirmPwd.value.length > 0 && confirmPwd.value === newPwd.value)
const canSubmit = computed(
  () => oldPwd.value.length > 0 && policyOk.value && confirmOk.value && !submitting.value,
)
const policyHint = computed(() => newPwd.value.length > 0 && !policyOk.value)
const confirmHint = computed(() => confirmPwd.value.length > 0 && confirmPwd.value !== newPwd.value)

function applyError(e: unknown): void {
  if (e instanceof ApiError) {
    switch (e.code) {
      case BIZ.BAD_CREDENTIALS:
        errorText.value = t.pwd_err_old
        break
      case BIZ.BAD_REQUEST:
        errorText.value = t.pwd_err_policy
        break
      default:
        errorText.value = e.message || t.pwd_err_default
    }
  } else {
    errorText.value = t.pwd_err_default
  }
}

async function onSubmit(): Promise<void> {
  if (!canSubmit.value) return
  submitting.value = true
  errorText.value = ''
  try {
    await changePassword(oldPwd.value, newPwd.value)
    toast.show(t.pwd_success_toast, 'success')
    // 服务端 token_version+1：旧 token 即刻全失效；清本地会话跳登录（PRD 5.6）
    auth.forceLogout()
    catalog.reset()
    chat.reset()
    datasource.reset()
    await router.replace('/login')
  } catch (e) {
    applyError(e)
  } finally {
    submitting.value = false
  }
}
</script>

<template>
  <div class="flex flex-1 flex-col overflow-hidden bg-white">
    <!-- 顶栏：标题 + 说明行（TaskCenterView 同版式） -->
    <div class="border-b border-line px-6 py-4">
      <div class="flex items-center gap-3">
        <div class="text-title text-ink">{{ t.title }}</div>
        <div class="text-[12px] text-ink-faint">{{ t.subtitle }}</div>
      </div>
    </div>

    <!-- 内容区 -->
    <div class="min-h-0 flex-1 overflow-y-auto px-6 py-4">
      <div class="mx-auto flex w-full max-w-[768px] flex-col gap-4">
        <!-- 我的 MCP 连接（043 自助：把本人可见视图开成 MCP 服务） -->
        <div class="rounded-card border border-line bg-white p-5 shadow-card">
          <div class="mb-3 flex items-center gap-2">
            <div class="text-[15px] font-semibold text-ink">我的 MCP 连接</div>
            <div class="text-[11px] text-ink-faint">把你可见的数据视图开成 MCP 服务，在 Qoder / Claude 等客户端直接问数（只读，按你的权限收敛）</div>
          </div>
          <div v-for="c in myConns" :key="c.id" class="mb-2 flex items-center gap-3 rounded-control border border-line px-3 py-2">
            <div class="min-w-0 flex-1">
              <div class="truncate text-[13px] font-medium text-ink">{{ c.name }}
                <span class="ml-1 rounded-full bg-[#e8f7ee] px-2 py-0.5 text-[10.5px] font-semibold text-[#12805c]" v-if="c.status === 'active'">启用</span>
                <span class="ml-1 rounded-full bg-[#f1f4f9] px-2 py-0.5 text-[10.5px] font-semibold text-ink-secondary" v-else>{{ c.status }}</span>
              </div>
              <div class="truncate font-mono text-[11px] text-ink-faint">{{ c.endpoint }} · 作用域 {{ c.effective_view_count }} 视图 · 到期 {{ c.expire_at ? c.expire_at.slice(0, 10) : '长期' }}</div>
            </div>
            <button type="button" class="rounded-control border border-[#f3c4c0] px-2 py-1 text-[11.5px] text-[#c0342b] hover:bg-[#fef2f2]" @click="revokeConn(c.id)">吊销</button>
          </div>
          <div v-if="myConnKeyOnce" class="mb-2 rounded-control border border-dashed border-[#f0c000] bg-[#fff8e6] px-3 py-2">
            <div class="text-[11px] font-semibold text-[#b25e09]">密钥（仅本次显示）：{{ myConnKeyOnce }}</div>
          </div>
          <button
            type="button"
            class="rounded-control bg-primary px-3 py-1.5 text-[12px] font-semibold text-white hover:bg-primary-hover disabled:cursor-not-allowed disabled:bg-ghost"
            :disabled="myConnBusy"
            @click="createMyConn"
          >一键开一个默认连接</button>
        </div>

        <!-- 个人资料（只读） -->
        <div class="rounded-card border border-line bg-white p-5 shadow-card">
          <div class="mb-4 text-[15px] font-semibold text-ink">{{ t.profile_title }}</div>
          <div class="flex items-center gap-4">
            <div
              class="avatar-gradient flex h-12 w-12 shrink-0 items-center justify-center rounded-full text-[16px] font-semibold text-white"
            >
              {{ avatarText }}
            </div>
            <div class="grid flex-1 grid-cols-1 gap-x-8 gap-y-2 sm:grid-cols-3">
              <div>
                <div class="text-[11px] text-ink-faint">{{ t.profile_name }}</div>
                <div class="mt-0.5 truncate text-[13px] text-ink">{{ displayName || t.profile_empty }}</div>
              </div>
              <div>
                <div class="text-[11px] text-ink-faint">{{ t.profile_username }}</div>
                <div class="mt-0.5 truncate text-[13px] text-ink">{{ username || t.profile_empty }}</div>
              </div>
              <div>
                <div class="text-[11px] text-ink-faint">{{ t.profile_role }}</div>
                <div class="mt-0.5 truncate text-[13px] text-ink">{{ roleLabel || t.profile_empty }}</div>
              </div>
            </div>
          </div>
          <div class="mt-4 border-t border-line pt-3 text-[12px] text-ink-faint">{{ t.profile_note }}</div>
        </div>

        <!-- 对话记忆（2.1.47：列表/搜索/删除/清空/LLM 整理） -->
        <div class="rounded-card border border-line bg-white p-5 shadow-card">
          <div class="mb-3 flex items-center gap-2">
            <div class="text-[15px] font-semibold text-ink">{{ t.mem_title }}</div>
            <div class="min-w-0 flex-1 truncate text-[11px] text-ink-faint">{{ t.mem_subtitle }}</div>
          </div>
          <div class="mb-3 flex flex-wrap items-center gap-2">
            <input
              v-model="memKeyword"
              type="text"
              :placeholder="t.mem_search_ph"
              class="w-[240px] rounded-control border border-line bg-white px-3 py-1.5 text-[12.5px] text-ink outline-none transition placeholder:text-ghost focus:border-primary focus:ring-2 focus:ring-primary/20"
              @keydown.enter="fetchMemories"
            />
            <div class="text-[12px] text-ink-faint">共 {{ memTotal }} 条</div>
            <div class="flex-1" />
            <button
              type="button"
              class="rounded-control border border-line px-3 py-1.5 text-[12px] font-medium text-ink hover:bg-[#f6f8fb] disabled:cursor-not-allowed disabled:opacity-50"
              :disabled="memConsolidating"
              @click="consolidateNow"
            >{{ memConsolidating ? t.mem_consolidating : t.mem_consolidate }}</button>
            <button
              type="button"
              class="rounded-control border border-[#f3c4c0] px-3 py-1.5 text-[12px] font-medium text-[#c0342b] hover:bg-[#fef2f2]"
              @click="clearAllMemories"
            >{{ t.mem_clear }}</button>
          </div>
          <div v-if="memories.length === 0" class="py-4 text-center text-[12.5px] text-ink-faint">{{ t.mem_empty }}</div>
          <div v-else class="max-h-[320px] space-y-1.5 overflow-y-auto pr-1">
            <div v-for="m in memories" :key="m.id" class="flex items-start gap-3 rounded-control border border-line px-3 py-2">
              <div class="min-w-0 flex-1">
                <div class="break-words text-[12.5px] text-ink">{{ m.content }}</div>
                <div class="mt-0.5 text-[11px] text-ink-faint">
                  {{ m.created_at }}<template v-if="memUsageText(m)"> · {{ memUsageText(m) }}</template>
                </div>
              </div>
              <button
                type="button"
                class="shrink-0 rounded-control border border-[#f3c4c0] px-2 py-1 text-[11.5px] text-[#c0342b] hover:bg-[#fef2f2]"
                @click="removeMemory(m.id)"
              >{{ t.mem_delete }}</button>
            </div>
          </div>
        </div>

        <!-- 外观（配色轴 × 版式轴，两轴独立互切） -->
        <div class="rounded-card border border-line bg-white p-5 shadow-card">
          <div class="mb-4 flex items-baseline gap-3">
            <div class="text-[15px] font-semibold text-ink">{{ t.appearance_title }}</div>
            <div class="text-[12px] text-ink-faint">{{ t.appearance_subtitle }}</div>
          </div>
          <div class="grid grid-cols-1 gap-3 sm:grid-cols-3">
            <button
              v-for="opt in themeOptions"
              :key="opt.id"
              type="button"
              class="rounded-control border p-3 text-left transition-colors"
              :class="pref === opt.id ? 'border-primary bg-primary-light' : 'border-line hover:border-line-strong'"
              @click="setTheme(opt.id)"
            >
              <div class="flex items-center gap-2">
                <span
                  class="h-4 w-4 shrink-0 rounded-full border-2"
                  :class="pref === opt.id ? 'border-primary bg-primary' : 'border-ghost bg-transparent'"
                />
                <span class="text-[13px] font-semibold text-ink">{{ opt.label }}</span>
              </div>
              <div class="mt-1 pl-6 text-[12px] text-ink-secondary">{{ opt.desc }}</div>
            </button>
          </div>

          <div class="mt-5 border-t border-line pt-4">
            <div class="mb-3 flex items-baseline gap-3">
              <div class="text-[13px] font-semibold text-ink">{{ t.appearance_skin }}</div>
              <div class="text-[12px] text-ink-faint">{{ t.appearance_skin_note }}</div>
            </div>
            <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <button
                v-for="opt in skinOptions"
                :key="opt.id"
                type="button"
                class="rounded-control border p-3 text-left transition-colors"
                :class="skin === opt.id ? 'border-primary bg-primary-light' : 'border-line hover:border-line-strong'"
                @click="setSkin(opt.id)"
              >
                <div class="flex items-center gap-2">
                  <span
                    class="h-4 w-4 shrink-0 rounded-full border-2"
                    :class="skin === opt.id ? 'border-primary bg-primary' : 'border-ghost bg-transparent'"
                  />
                  <span class="text-[13px] font-semibold text-ink">{{ opt.label }}</span>
                </div>
                <div class="mt-1 pl-6 text-[12px] text-ink-secondary">{{ opt.desc }}</div>
              </button>
            </div>
          </div>
        </div>

        <!-- 修改密码 -->
        <div class="rounded-card border border-line bg-white p-5 shadow-card">
          <div class="mb-4 text-[15px] font-semibold text-ink">{{ t.pwd_title }}</div>
          <div class="max-w-[420px]">
            <label class="mb-1.5 block text-[13px] font-medium text-ink-secondary" for="set-old-pwd">{{ t.pwd_old }}</label>
            <input
              id="set-old-pwd"
              v-model="oldPwd"
              type="password"
              autocomplete="current-password"
              :placeholder="t.pwd_old_ph"
              class="mb-4 w-full rounded-control border border-line bg-white px-3 py-2.5 text-[13px] text-ink outline-none transition placeholder:text-ghost focus:border-primary focus:ring-2 focus:ring-primary/20"
            />

            <label class="mb-1.5 block text-[13px] font-medium text-ink-secondary" for="set-new-pwd">{{ t.pwd_new }}</label>
            <input
              id="set-new-pwd"
              v-model="newPwd"
              type="password"
              autocomplete="new-password"
              :placeholder="t.pwd_new_ph"
              class="mb-1 w-full rounded-control border border-line bg-white px-3 py-2.5 text-[13px] text-ink outline-none transition placeholder:text-ghost focus:border-primary focus:ring-2 focus:ring-primary/20"
            />
            <div class="mb-3 text-[12px]" :class="policyHint ? 'text-[#c0342b]' : 'text-ink-faint'">
              {{ t.pwd_policy_hint }}
            </div>

            <label class="mb-1.5 block text-[13px] font-medium text-ink-secondary" for="set-confirm-pwd">{{ t.pwd_confirm }}</label>
            <input
              id="set-confirm-pwd"
              v-model="confirmPwd"
              type="password"
              autocomplete="new-password"
              :placeholder="t.pwd_confirm_ph"
              class="mb-1 w-full rounded-control border border-line bg-white px-3 py-2.5 text-[13px] text-ink outline-none transition placeholder:text-ghost focus:border-primary focus:ring-2 focus:ring-primary/20"
              @keydown.enter="onSubmit"
            />
            <div v-if="confirmHint" class="mb-3 text-[12px] text-[#c0342b]">{{ t.pwd_confirm_mismatch }}</div>
            <div v-else class="mb-3" />

            <!-- 错误提示（按业务码分支渲染） -->
            <div v-if="errorText" class="mb-4 rounded-control border border-[#f5c2c7] bg-[#fef2f2] px-3 py-2.5">
              <div class="text-[13px] font-medium text-[#c0342b]">{{ errorText }}</div>
            </div>

            <button
              type="button"
              class="flex w-full items-center justify-center rounded-control py-2.5 text-[13px] font-semibold text-white transition-all duration-200"
              :class="canSubmit ? 'bg-primary hover:bg-primary-hover' : 'cursor-not-allowed bg-ghost'"
              :disabled="!canSubmit"
              @click="onSubmit"
            >
              {{ submitting ? t.pwd_submitting : t.pwd_submit }}
            </button>
          </div>
          <div class="mt-4 border-t border-line pt-3 text-[12px] text-ink-faint">{{ t.pwd_done_hint }}</div>
        </div>

        <!-- 软件更新（服务器版本 + 桌面客户端安装包；未部署隐藏整卡） -->
        <div
          v-if="setupLoaded && setupInfo?.available"
          class="rounded-card border border-line bg-white p-5 shadow-card"
        >
          <div class="mb-4 flex items-baseline gap-3">
            <div class="text-[15px] font-semibold text-ink">{{ t.update_title }}</div>
            <div class="text-[12px] text-ink-faint">{{ t.update_subtitle }}</div>
          </div>
          <div class="flex items-center gap-4">
            <div
              class="flex h-12 w-12 shrink-0 items-center justify-center rounded-control bg-primary-light text-[20px]"
            >
              ⬇
            </div>
            <div class="min-w-0 flex-1 space-y-1.5">
              <div class="flex flex-wrap items-center gap-x-2 gap-y-1 text-[13px]">
                <span class="text-ink-faint">{{ t.update_server_version }}</span>
                <span class="font-semibold text-ink">{{ setupInfo.server_version || '—' }}</span>
                <template v-if="clientShellVersion">
                  <span class="ml-3 text-ink-faint">{{ t.update_client_current }}</span>
                  <span class="font-medium text-ink">{{ clientShellVersion }}</span>
                  <span
                    v-if="clientUpdateState"
                    class="rounded-full px-2 py-0.5 text-[11px] font-medium"
                    :class="clientUpdateClass"
                  >
                    {{ clientUpdateState }}
                  </span>
                </template>
              </div>
              <div class="truncate text-[13px] font-medium text-ink">{{ setupInfo.filename }}</div>
              <div class="flex flex-wrap gap-x-4 text-[12px] text-ink-faint">
                <span v-if="setupInfo.version">
                  {{ t.update_client_latest }}：{{ setupInfo.version }}
                </span>
                <span v-if="setupSizeText">{{ t.client_size }}：{{ setupSizeText }}</span>
                <span v-if="setupBuiltText">
                  {{ t.update_built_at.replace('{time}', setupBuiltText) }}
                </span>
              </div>
              <div class="text-[12px] text-ink-secondary">{{ t.update_hint }}</div>
            </div>
            <a
              href="/api/v1/client-setup/download"
              class="shrink-0 rounded-control bg-primary px-4 py-2.5 text-[13px] font-semibold text-white transition-colors hover:bg-primary-hover"
            >
              {{ t.client_download }}
            </a>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>
