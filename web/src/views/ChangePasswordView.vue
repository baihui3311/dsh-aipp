<script setup lang="ts">
/**
 * 强制改密页（PRD 5.6，R2-10）：
 * - 顶级路由 /change-password，无侧栏无跳出；must_change_pwd=true 登录后路由守卫唯一可达页
 * - 表单：旧密码/新密码/确认新密码；策略提示复用迭代 1（≥8 位、大小写+数字）；错误内联提示
 * - 成功 → toast「密码已更新，请重新登录」→ 清本地双 token → 跳登录页
 *   （服务端 token_version+1，旧 access/refresh 全部 40102；前端不再带旧 token 发请求，R6）
 * 错误按 code 分支：40101 旧密码不正确 / 40001 新密码不合策略。
 * 页面文案为 UI 框架层常量（A2 扫描白名单豁免项，非目录元数据）。
 */
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'
import { changePassword } from '../api/auth'
import { ApiError, BIZ } from '../api/http'
import { useAuthStore } from '../stores/auth'
import { useCatalogStore } from '../stores/catalog'
import { useChatStore } from '../stores/chat'
import { useDatasourceStore } from '../stores/datasource'
import { useToast } from '../composables/useToast'
import BrandLogo from '../components/brand/BrandLogo.vue'

const auth = useAuthStore()
const catalog = useCatalogStore()
const chat = useChatStore()
const datasource = useDatasourceStore()
const router = useRouter()
const toast = useToast()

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

/** 策略行内提示（新密码已输入且不合规时显示） */
const policyHint = computed(() => newPwd.value.length > 0 && !policyOk.value)
const confirmHint = computed(() => confirmPwd.value.length > 0 && confirmPwd.value !== newPwd.value)

function applyError(e: unknown): void {
  if (e instanceof ApiError) {
    switch (e.code) {
      case BIZ.BAD_CREDENTIALS:
        errorText.value = '旧密码不正确'
        break
      case BIZ.BAD_REQUEST:
        errorText.value = '新密码不符合策略：至少 8 位且需包含大小写字母和数字'
        break
      default:
        errorText.value = e.message || '修改失败，请稍后重试'
    }
  } else {
    errorText.value = '修改失败，请稍后重试'
  }
}

async function onSubmit(): Promise<void> {
  if (!canSubmit.value) return
  submitting.value = true
  errorText.value = ''
  try {
    await changePassword(oldPwd.value, newPwd.value)
    toast.show('密码已更新，请重新登录', 'success')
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
  <div class="flex min-h-screen items-center justify-center bg-muted px-4">
    <div class="w-full max-w-[400px]">
      <!-- 品牌区 -->
      <div class="mb-6 flex flex-col items-center">
        <BrandLogo :size="52" class="mb-3" />
        <div class="text-[22px] font-bold tracking-[1px] text-ink">M10 Agent</div>
        <div class="mt-1 text-[13px] text-ink-faint">首次登录请修改初始密码</div>
      </div>

      <!-- 改密卡片 -->
      <div class="rounded-2xl border border-line bg-white p-7 shadow-card">
        <div class="mb-5 text-title text-ink">修改密码</div>

        <label class="mb-1.5 block text-[13px] font-medium text-ink-secondary" for="old-pwd">旧密码</label>
        <input
          id="old-pwd"
          v-model="oldPwd"
          type="password"
          autocomplete="current-password"
          placeholder="请输入旧密码"
          class="mb-4 w-full rounded-control border border-line bg-white px-3 py-2.5 text-body text-ink outline-none transition placeholder:text-ghost focus:border-primary focus:ring-2 focus:ring-primary/20"
        />

        <label class="mb-1.5 block text-[13px] font-medium text-ink-secondary" for="new-pwd">新密码</label>
        <input
          id="new-pwd"
          v-model="newPwd"
          type="password"
          autocomplete="new-password"
          placeholder="至少 8 位，含大小写字母与数字"
          class="mb-1 w-full rounded-control border border-line bg-white px-3 py-2.5 text-body text-ink outline-none transition placeholder:text-ghost focus:border-primary focus:ring-2 focus:ring-primary/20"
        />
        <div class="mb-3 text-[12px]" :class="policyHint ? 'text-[#c0342b]' : 'text-ink-faint'">
          至少 8 位，需包含大写字母、小写字母与数字
        </div>

        <label class="mb-1.5 block text-[13px] font-medium text-ink-secondary" for="confirm-pwd">确认新密码</label>
        <input
          id="confirm-pwd"
          v-model="confirmPwd"
          type="password"
          autocomplete="new-password"
          placeholder="请再次输入新密码"
          class="mb-1 w-full rounded-control border border-line bg-white px-3 py-2.5 text-body text-ink outline-none transition placeholder:text-ghost focus:border-primary focus:ring-2 focus:ring-primary/20"
          @keydown.enter="onSubmit"
        />
        <div v-if="confirmHint" class="mb-3 text-[12px] text-[#c0342b]">两次输入的新密码不一致</div>
        <div v-else class="mb-3" />

        <!-- 错误提示（按业务码分支渲染） -->
        <div v-if="errorText" class="mb-4 rounded-control border border-[#f5c2c7] bg-[#fef2f2] px-3 py-2.5">
          <div class="text-[13px] font-medium text-[#c0342b]">{{ errorText }}</div>
        </div>

        <button
          type="button"
          class="flex w-full items-center justify-center rounded-control py-2.5 text-body font-semibold text-white transition-all duration-200"
          :class="canSubmit ? 'bg-primary hover:bg-primary-hover' : 'cursor-not-allowed bg-ghost'"
          :disabled="!canSubmit"
          @click="onSubmit"
        >
          {{ submitting ? '提交中…' : '确认修改' }}
        </button>
      </div>

      <!-- 说明（改密后需重新登录） -->
      <div class="mt-5 text-center text-[11px] text-ghost">
        修改成功后需使用新密码重新登录
      </div>
    </div>
  </div>
</template>
