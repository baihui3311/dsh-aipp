<script setup lang="ts">
/**
 * API 密钥管理页（迭代 10，R10-14 P1；契约 §7.8，挂 apikey:manage）。
 * - 列表八列：名称/Key 前缀/权限范围/过期时间/状态/最近调用/调用次数/创建时间/操作（吊销）
 * - 签发抽屉（ApiKeyIssueDrawer）：scope=本人权限点子集多选、过期时间可空
 * - 明文一次性展示（D10-19 红线）：仅签发响应展示于 secretPanel，复制提示+关闭即销毁；
 *   列表/吊销全链路零回显（接口出行无 api_key/key_hash 字段，见 mock 自检断言）
 * - 吊销行内二次确认（同 McpServerView 版式）；越权直达 40301 → 统一错误面板 + 重试
 * 页面文案全部来自 components/apikey/texts.json（JSON 豁免硬编码扫描，同 mcp 口径）。
 */
import { onMounted, ref } from 'vue'
import { ApiError } from '../api/http'
import { listApiKeys, revokeApiKey } from '../api/apikey'
import ApiKeyIssueDrawer from '../components/apikey/ApiKeyIssueDrawer.vue'
import { apikeyErrorText, apikeyTexts, apikeyToastText } from '../components/apikey/apikeyShared'
import { useToast } from '../composables/useToast'
import { fmtDateTime } from '../utils/format'
import type { ApiKeyCreatedOut, ApiKeyItem } from '../types'
import PageHead from '../components/page/PageHead.vue'

const toast = useToast()
const t = apikeyTexts

const items = ref<ApiKeyItem[]>([])
const loaded = ref(false)
const loading = ref(false)
const loadErrorCode = ref<number | null>(null)

/** 签发抽屉开关 */
const drawerOpen = ref(false)

/** 吊销二次确认进行中的密钥 id */
const confirmingId = ref<number | null>(null)
const revoking = ref(false)

/** 明文一次性面板（仅签发响应存活；关闭即清空，组件内零持久化） */
const issuedSecret = ref<ApiKeyCreatedOut | null>(null)
const copied = ref(false)

async function fetchList(): Promise<void> {
  loading.value = true
  try {
    items.value = await listApiKeys()
    loaded.value = true
    loadErrorCode.value = null
  } catch (e) {
    loadErrorCode.value = e instanceof ApiError ? e.code : -1
  } finally {
    loading.value = false
  }
}

function openIssue(): void {
  drawerOpen.value = true
}

/** 签发成功：明文面板弹出（列表静默刷新，面板关闭前不阻塞操作） */
function onIssued(payload: ApiKeyCreatedOut): void {
  issuedSecret.value = payload
  copied.value = false
  void fetchList()
}

async function copySecret(): Promise<void> {
  if (!issuedSecret.value) return
  try {
    await navigator.clipboard.writeText(issuedSecret.value.api_key)
    copied.value = true
  } catch {
    // 剪贴板不可用（非安全上下文等）：用户可手选复制，不阻断
  }
}

function closeSecret(): void {
  issuedSecret.value = null
  copied.value = false
}

function askRevoke(item: ApiKeyItem): void {
  confirmingId.value = item.id
}

async function confirmRevoke(item: ApiKeyItem): Promise<void> {
  if (revoking.value) return
  revoking.value = true
  try {
    await revokeApiKey(item.id)
    confirmingId.value = null
    toast.show(t.list.revoke_success, 'success')
    void fetchList()
  } catch (e) {
    toast.show(apikeyToastText(e), 'error')
  } finally {
    revoking.value = false
  }
}

function scopeText(scope: string[]): string {
  return scope.length === 0 ? t.list.scope_empty : scope.join(', ')
}

onMounted(() => {
  // 加载失败由 loadErrorCode 驱动错误面板（含 40301 越权直达），无需 toast
  void fetchList()
})
</script>

<template>
  <div class="flex flex-1 flex-col overflow-hidden bg-white">
    <!-- 顶栏：标题 + 说明 + 签发按钮 -->
    <PageHead :title="t.list.title" :desc="t.list.subtitle">
        <button
          v-if="loadErrorCode === null"
          type="button"
          class="rounded-control bg-primary px-4 py-2 text-[13px] font-medium text-white transition-colors hover:bg-primary-hover"
          @click="openIssue"
        >
          {{ t.list.new_button }}
        </button>
    </PageHead>

    <div class="min-h-0 flex-1 overflow-y-auto px-6 py-4">
      <div class="flex w-full flex-col gap-3">
        <!-- 首次加载 -->
        <div v-if="loading && !loaded" class="py-16 text-center text-body text-ink-faint">
          {{ t.common.loading }}
        </div>

        <!-- 首接口失败统一错误面板（40301 越权直达 / 网络异常等） -->
        <div
          v-else-if="loadErrorCode !== null"
          class="flex flex-col items-center rounded-card border border-line bg-sidebar py-16"
        >
          <div class="text-body text-ink-secondary">{{ apikeyErrorText(loadErrorCode) }}</div>
          <button
            type="button"
            class="mt-4 rounded-control border border-line bg-white px-5 py-2 text-[13px] text-ink-secondary transition-colors hover:border-primary hover:text-primary"
            @click="fetchList"
          >
            {{ t.common.retry }}
          </button>
        </div>

        <template v-else>
          <!-- 空态 -->
          <div v-if="items.length === 0" class="py-20 text-center text-body text-ink-faint">
            {{ t.list.empty }}
          </div>

          <!-- 密钥表格 -->
          <div v-else class="overflow-x-auto rounded-card border border-line">
            <table class="tbl w-full border-collapse text-[13px]">
              <thead>
                <tr class="bg-sidebar text-left text-[12px] text-ink-secondary">
                  <th class="px-4 py-2.5 font-medium">{{ t.list.col_name }}</th>
                  <th class="w-32 px-4 py-2.5 font-medium">{{ t.list.col_prefix }}</th>
                  <th class="px-4 py-2.5 font-medium">{{ t.list.col_scope }}</th>
                  <th class="w-36 px-4 py-2.5 font-medium">{{ t.list.col_expire }}</th>
                  <th class="w-20 px-4 py-2.5 font-medium">{{ t.list.col_status }}</th>
                  <th class="w-36 px-4 py-2.5 font-medium">{{ t.list.col_last_used }}</th>
                  <th class="text-right w-20 px-4 py-2.5 font-medium">{{ t.list.col_call_count }}</th>
                  <th class="w-36 px-4 py-2.5 font-medium">{{ t.list.col_created }}</th>
                  <th class="w-24 px-4 py-2.5 font-medium">{{ t.list.col_actions }}</th>
                </tr>
              </thead>
              <tbody>
                <template v-for="item in items" :key="item.id">
                  <tr class="border-t border-line">
                    <td class="px-4 py-2.5">
                      <span class="font-medium text-ink">{{ item.name }}</span>
                    </td>
                    <td class="px-4 py-2.5 font-mono text-[12px] text-ink-secondary">{{ item.key_prefix }}…</td>
                    <td class="max-w-[200px] truncate px-4 py-2.5 font-mono text-[11px] text-ink-secondary" :title="scopeText(item.scope)">
                      {{ scopeText(item.scope) }}
                    </td>
                    <td class="px-4 py-2.5 text-[12px] text-ink-secondary">
                      {{ item.expire_at ? fmtDateTime(item.expire_at) : t.common.no_expire }}
                    </td>
                    <td class="px-4 py-2.5">
                      <span
                        class="inline-block rounded-full px-2 py-0.5 text-[11px]"
                        :class="item.status === 'active' ? 'bg-[#ecfdf3] text-[#027a48]' : 'bg-sidebar text-ink-faint'"
                      >
                        {{ item.status === 'active' ? t.list.status_active : t.list.status_revoked }}
                      </span>
                    </td>
                    <td class="px-4 py-2.5 text-[12px] text-ink-secondary">
                      {{ item.last_used_at ? fmtDateTime(item.last_used_at) : t.common.never }}
                    </td>
                    <td class="text-right px-4 py-2.5 text-[12px] text-ink-secondary">{{ item.call_count }}</td>
                    <td class="px-4 py-2.5 text-[12px] text-ink-secondary">{{ fmtDateTime(item.created_at) }}</td>
                    <td class="px-4 py-2.5">
                      <button
                        v-if="item.status === 'active'"
                        type="button"
                        class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-[#c0342b]"
                        @click="askRevoke(item)"
                      >
                        {{ t.list.op_revoke }}
                      </button>
                    </td>
                  </tr>
                  <!-- 吊销二次确认 -->
                  <tr v-if="confirmingId === item.id" class="border-t border-line">
                    <td colspan="9" class="px-4 py-2">
                      <div class="flex items-center gap-3 rounded-control border border-[#f5c2c7] bg-[#fef2f2] px-3 py-2">
                        <span class="flex-1 text-[12px] text-[#c0342b]">{{ t.list.revoke_confirm_text }}</span>
                        <button
                          type="button"
                          class="rounded-control bg-[#c0342b] px-3 py-1 text-[12px] font-medium text-white hover:bg-[#c0342b] disabled:opacity-60"
                          :disabled="revoking"
                          @click="confirmRevoke(item)"
                        >
                          {{ t.list.revoke_confirm_yes }}
                        </button>
                        <button
                          type="button"
                          class="rounded-control border border-line bg-white px-3 py-1 text-[12px] text-ink-secondary hover:bg-sidebar"
                          :disabled="revoking"
                          @click="confirmingId = null"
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
      </div>
    </div>

    <!-- 签发抽屉 -->
    <ApiKeyIssueDrawer v-if="drawerOpen" @close="drawerOpen = false" @issued="onIssued" />

    <!-- 明文一次性展示面板（D10-19：仅签发响应存活，关闭即销毁，列表零回显） -->
    <template v-if="issuedSecret">
      <div class="fixed inset-0 z-[60] bg-black/40" @click="closeSecret"></div>
      <div class="fixed left-1/2 top-1/2 z-[70] w-[520px] -translate-x-1/2 -translate-y-1/2 rounded-card bg-white p-6 shadow-pop">
        <div class="text-title text-ink">{{ t.secret.title }}</div>
        <div class="mt-2 text-[12px] text-[#b25e09]">{{ t.secret.warning }}</div>
        <div class="mt-4 flex items-center gap-2 rounded-control border border-line bg-sidebar px-3 py-2">
          <code class="flex-1 break-all font-mono text-[12px] text-ink">{{ issuedSecret.api_key }}</code>
          <button
            type="button"
            class="shrink-0 rounded-control border border-line bg-white px-3 py-1 text-[12px] text-ink-secondary transition-colors hover:border-primary hover:text-primary"
            @click="copySecret"
          >
            {{ copied ? t.secret.copied : t.secret.copy }}
          </button>
        </div>
        <div class="mt-5 flex justify-end">
          <button
            type="button"
            class="rounded-control bg-primary px-4 py-2 text-[13px] font-medium text-white transition-colors hover:bg-primary-hover"
            @click="closeSecret"
          >
            {{ t.secret.close }}
          </button>
        </div>
      </div>
    </template>
  </div>
</template>
