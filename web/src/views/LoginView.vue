<script setup lang="ts">
/**
 * 登录页（与主界面同一 Apple 浅色视觉体系）。
 * 调真实 POST /api/v1/auth/login（并行期经 mock 适配层，http.ts 一键切换）。
 * 错误按业务码分支（共享约定 1）：40101 凭证错误（附剩余次数）/ 40103 锁定（附解锁秒数）/
 * 42901 限流 / 40302 停用。
 */
import { computed, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { register } from '../api/auth'
import { ApiError, BIZ } from '../api/http'
import { useAuthStore } from '../stores/auth'
import { useCatalogStore } from '../stores/catalog'
import { useChatStore } from '../stores/chat'
import { useDatasourceStore } from '../stores/datasource'
import { useLocaleStore } from '../stores/locale'
import { useSkin } from '../composables/useSkin'
import { useToast } from '../composables/useToast'
import BrandLogo from '../components/brand/BrandLogo.vue'

const auth = useAuthStore()
const catalog = useCatalogStore()
const chat = useChatStore()
const datasource = useDatasourceStore()
const localeStore = useLocaleStore()
const { skin } = useSkin()
const router = useRouter()
const route = useRoute()
const toast = useToast()

const mode = ref<'login' | 'register'>('login')
const username = ref('')
const password = ref('')
const regName = ref('')
const regPassword = ref('')
const regPassword2 = ref('')
const registerDone = ref(false)
const submitting = ref(false)
const errorText = ref('')
const errorDetail = ref('')

const canSubmit = computed(() =>
  mode.value === 'login'
    ? username.value.trim().length > 0 && password.value.length > 0
    : username.value.trim().length > 0 && regName.value.trim().length > 0
      && regPassword.value.length > 0 && regPassword2.value.length > 0 && !registerDone.value,
)

/** 卡外大标题/说明只在 ChatGPT 版式出现（办公版式仍用卡内标题 + 品牌副标），
 *  两版式共用同一份文案位，所以按 mode 取键而不是摆两套 DOM */
const isChatgpt = computed(() => skin.value === 'chatgpt')
const headlineText = computed(() =>
  mode.value === 'login' ? localeStore.t('login', 'headline') : localeStore.t('login', 'register_title'),
)
const subText = computed(() => {
  if (!isChatgpt.value) return localeStore.t('login', 'brand_sub')
  return mode.value === 'login'
    ? localeStore.t('login', 'tagline')
    : localeStore.t('login', 'register_desc')
})

/** 登录态与注册态共用一个密码输入框（两态不同时出现），按 mode 落到对应的 ref */
const pwd = computed({
  get: () => (mode.value === 'login' ? password.value : regPassword.value),
  set: (v: string) => {
    if (mode.value === 'login') password.value = v
    else regPassword.value = v
  },
})

/** 从错误载荷读取附加数字字段（契约：40101 附剩余尝试次数、40103 附解锁剩余秒数） */
function readNumberField(data: unknown, key: string): number | null {
  if (typeof data === 'object' && data !== null && key in data) {
    const v = (data as Record<string, unknown>)[key]
    if (typeof v === 'number' && Number.isFinite(v)) return v
  }
  return null
}

function applyError(e: unknown): void {
  if (e instanceof ApiError) {
    switch (e.code) {
      case BIZ.BAD_CREDENTIALS: {
        errorText.value = localeStore.t('login', 'err_bad_credentials')
        const remain = readNumberField(e.data, 'remaining_attempts')
        errorDetail.value =
          remain !== null
            ? `${localeStore.t('login', 'err_bad_credentials_remain')}：${remain} ${localeStore.t('login', 'err_bad_credentials_lock_hint')}`
            : ''
        break
      }
      case BIZ.ACCOUNT_LOCKED: {
        errorText.value = localeStore.t('login', 'err_locked')
        const sec = readNumberField(e.data, 'unlock_after_sec')
        errorDetail.value =
          sec !== null
            ? `${localeStore.t('login', 'err_locked_retry_minutes')}（${localeStore.t('login', 'err_locked_retry_seconds')}：${sec}s）`
            : localeStore.t('login', 'err_locked_retry_later')
        break
      }
      case BIZ.RATE_LIMITED:
        errorText.value = localeStore.t('login', 'err_rate_limited')
        errorDetail.value = localeStore.t('login', 'err_rate_limited_detail')
        break
      case BIZ.ACCOUNT_DISABLED:
        errorText.value = localeStore.t('login', 'err_disabled')
        errorDetail.value = localeStore.t('login', 'err_disabled_detail')
        break
      case BIZ.ACCOUNT_PENDING:
        errorText.value = localeStore.t('login', 'err_pending')
        errorDetail.value = localeStore.t('login', 'err_pending_detail')
        break
      default:
        errorText.value = e.message || localeStore.t('login', 'err_default')
        errorDetail.value = ''
    }
  } else {
    errorText.value = localeStore.t('login', 'err_default')
    errorDetail.value = ''
  }
}

async function onSubmit(): Promise<void> {
  if (!canSubmit.value || submitting.value) return
  submitting.value = true
  errorText.value = ''
  errorDetail.value = ''
  if (mode.value === 'register') {
    if (regPassword.value !== regPassword2.value) {
      errorText.value = localeStore.t('login', 'err_pwd_mismatch')
      errorDetail.value = ''
      submitting.value = false
      return
    }
    try {
      await register(username.value.trim(), regName.value.trim(), regPassword.value)
      registerDone.value = true
      toast.show(localeStore.t('login', 'register_success'), 'success')
    } catch (e) {
      applyError(e)
    } finally {
      submitting.value = false
    }
    return
  }
  try {
    await auth.login(username.value.trim(), password.value)
    // 防串号：新会话建立前清空上一用户的目录与对话缓存
    catalog.reset()
    chat.reset()
    datasource.reset()
    const redirect = typeof route.query.redirect === 'string' ? route.query.redirect : '/'
    await router.replace(redirect)
    toast.show(localeStore.t('login', 'toast_success'), 'success')
  } catch (e) {
    applyError(e)
    password.value = ''
  } finally {
    submitting.value = false
  }
}

function switchMode(next: 'login' | 'register'): void {
  mode.value = next
  registerDone.value = false
  errorText.value = ''
  errorDetail.value = ''
  password.value = ''
  regPassword.value = ''
  regPassword2.value = ''
}
</script>

<template>
  <div class="login-frame">
    <!-- 左栏标语（20261016 方案 B）：纯展示，窄屏由 CSS 隐藏回到单列居中。
         t() 第三参传中文原文，前端先于后端升级时也不会露出键名 -->
    <div class="login-hero">
      <i class="login-hero__bar"></i>
      <p class="login-hero__l">{{ localeStore.t('login', 'slogan_left', '多源数据自动汇聚') }}</p>
      <p class="login-hero__r">{{ localeStore.t('login', 'slogan_right', '让企业管理有数、有制、有报表') }}</p>
    </div>
    <div class="login-col">
      <!-- 品牌区：办公版式=大标 + 22px 名 + 副标；ChatGPT 版式=一行 wordmark（34px 图标 + 19px 名） -->
      <div class="login-brand">
        <BrandLogo :size="isChatgpt ? 34 : 52" />
        <div class="login-wordmark">M10 Agent</div>
      </div>
      <!-- 第 17 期：登录态去掉「企业数据智能体工作台」大标题（用户要求）；注册态保留表单标题 -->
      <div v-if="mode !== 'login'" class="login-headline">{{ headlineText }}</div>
      <div class="login-sub">{{ subText }}</div>

      <!-- 登录/注册卡片 -->
      <div class="login-card">
        <div class="login-title">{{ mode === 'login' ? localeStore.t('login', 'title') : localeStore.t('login', 'register_title') }}</div>

        <!-- 注册成功提示态 -->
        <template v-if="mode === 'register' && registerDone">
          <div class="login-fields">
            <div class="login-ok">
              <div class="text-[13px] font-medium text-[#12805c]">{{ localeStore.t('login', 'register_success') }}</div>
            </div>
          </div>
          <div class="login-actions">
            <button
              type="button"
              class="login-submit bg-primary hover:bg-primary-hover"
              @click="switchMode('login')"
            >{{ localeStore.t('login', 'register_to_login') }}</button>
          </div>
        </template>

        <template v-else>
          <div class="login-fields">
            <label class="login-label" for="login-username">{{ localeStore.t('login', 'field_account') }}</label>
            <input
              id="login-username"
              v-model="username"
              type="text"
              autocomplete="username"
              :placeholder="localeStore.t('login', 'placeholder_account')"
              class="login-input"
              @keydown.enter="onSubmit"
            />

            <template v-if="mode === 'register'">
              <label class="login-label" for="reg-name">{{ localeStore.t('login', 'field_name') }}</label>
              <input
                id="reg-name"
                v-model="regName"
                type="text"
                autocomplete="name"
                :placeholder="localeStore.t('login', 'field_name')"
                class="login-input"
                @keydown.enter="onSubmit"
              />
            </template>

            <label class="login-label" :for="mode === 'login' ? 'login-password' : 'reg-password'">{{ localeStore.t('login', 'field_password') }}</label>
            <input
              :id="mode === 'login' ? 'login-password' : 'reg-password'"
              v-model="pwd"
              type="password"
              :autocomplete="mode === 'login' ? 'current-password' : 'new-password'"
              :placeholder="localeStore.t('login', 'placeholder_password')"
              class="login-input"
              @keydown.enter="onSubmit"
            />

            <template v-if="mode === 'register'">
              <label class="login-label" for="reg-password2">{{ localeStore.t('login', 'field_confirm_password') }}</label>
              <input
                id="reg-password2"
                v-model="regPassword2"
                type="password"
                autocomplete="new-password"
                :placeholder="localeStore.t('login', 'field_confirm_password')"
                class="login-input"
                @keydown.enter="onSubmit"
              />
            </template>
          </div>

          <div class="login-actions">
            <!-- 错误提示（按业务码分支渲染；ChatGPT 版式退化为字段下方一行小字） -->
            <div v-if="errorText" class="login-error">
              <div class="login-error__t">{{ errorText }}</div>
              <div v-if="errorDetail" class="login-error__d">{{ errorDetail }}</div>
            </div>

            <button
              type="button"
              class="login-submit"
              :class="canSubmit && !submitting ? 'bg-primary hover:bg-primary-hover' : 'cursor-not-allowed bg-ghost'"
              :disabled="!canSubmit || submitting"
              @click="onSubmit"
            >
              {{ submitting
                ? (mode === 'login' ? localeStore.t('login', 'submitting') : localeStore.t('login', 'register_submitting'))
                : (mode === 'login' ? localeStore.t('login', 'submit') : localeStore.t('login', 'register_submit')) }}
            </button>
          </div>
        </template>

        <!-- 卡底一行：切换入口 + 中/EN（042 登录页多语言，locale 持久化） -->
        <div class="login-foot">
          <div v-if="mode === 'login' || !registerDone" class="login-foot__ask">
            <span v-if="mode === 'login'" class="login-foot__prefix">{{ localeStore.t('login', 'register_ask') }}</span>
            <button
              type="button"
              class="login-foot__link"
              @click="switchMode(mode === 'login' ? 'register' : 'login')"
            >{{ mode === 'login' ? localeStore.t('login', 'register_link') : localeStore.t('login', 'register_to_login') }}</button>
          </div>
          <div class="login-locale">
            <button
              type="button"
              class="login-locale__btn"
              :class="!localeStore.isEn ? 'is-on' : ''"
              @click="localeStore.setLocale('zh-CN')"
            >中</button>
            <button
              type="button"
              class="login-locale__btn"
              :class="localeStore.isEn ? 'is-on' : ''"
              @click="localeStore.setLocale('en-US')"
            >EN</button>
          </div>
        </div>
      </div>

      <div class="login-note">{{ localeStore.t('login', 'foot_note') }}</div>
    </div>
  </div>
</template>
