/**
 * 多语言 store（042）：locale 状态 + bundle 缓存 + t() 查找。
 * - locale 持久化 localStorage（m10.locale），登录后可通过 /users/me/preferences
 *   固化 ui.locale 偏好（024 机制；此处仅前端态，偏好落库由设置页触发）
 * - t(ns, key, fallback)：bundle 命中 → 返回译文；未命中 → fallback ?? key
 *   （业务回退由调用方传原文，例如菜单 t('menu', code, menu.name)）
 * - 切换语言即时拉取对应 bundle 并触发全站响应式更新
 */
import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import { fetchI18nBundle } from '../api/i18n'

export type Locale = 'zh-CN' | 'en-US'

const LOCALE_KEY = 'm10.locale'

function initialLocale(): Locale {
  const saved = localStorage.getItem(LOCALE_KEY)
  return saved === 'en-US' ? 'en-US' : 'zh-CN'
}

export const useLocaleStore = defineStore('locale', () => {
  const locale = ref<Locale>(initialLocale())
  const bundles = ref<Record<string, Record<string, Record<string, string>>>>({})
  const loading = ref(false)

  const isEn = computed(() => locale.value === 'en-US')

  async function ensureBundle(loc: Locale = locale.value): Promise<void> {
    if (bundles.value[loc] !== undefined) return
    loading.value = true
    try {
      bundles.value[loc] = await fetchI18nBundle(loc)
    } catch {
      bundles.value[loc] = {} // 失败静默：t() 全部走 fallback（中文原文），不阻塞 UI
    } finally {
      loading.value = false
    }
  }

  async function setLocale(next: Locale): Promise<void> {
    locale.value = next
    localStorage.setItem(LOCALE_KEY, next)
    document.documentElement.lang = next
    await ensureBundle(next)
  }

  function toggle(): void {
    void setLocale(isEn.value ? 'zh-CN' : 'en-US')
  }

  /** 查找：bundle(ns)[key] 命中返回；否则 fallback ?? key */
  function t(ns: string, key: string, fallback?: string): string {
    const b = bundles.value[locale.value]
    const hit = b?.[ns]?.[key]
    return hit ?? fallback ?? key
  }

  /** 初始化（main.ts 调用）：启动即拉当前语言 bundle（免鉴权端点，登录页可用） */
  async function init(): Promise<void> {
    document.documentElement.lang = locale.value
    await ensureBundle(locale.value)
  }

  return { locale, isEn, loading, ensureBundle, setLocale, toggle, t, init }
})
