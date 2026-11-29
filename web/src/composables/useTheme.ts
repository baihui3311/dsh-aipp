/**
 * 主题切换（2026-09-17 换标+双主题批次；2026-10-14 第 1 期加 ChatGPT 配色；
 * 第 9 期加深色（设计稿 P10））：
 * ChatGPT 中性（chatgpt，默认）/ 经典近黑（classic）/ 云蓝亮调（logo-blue）/
 * 深色（dark）/ 跟随系统（system，按 prefers-color-scheme 解析为 dark 或 chatgpt）。
 * 持久化 localStorage 'm10.theme'（m10.sidebar 同惯例）；html[data-theme] 驱动
 * tailwind.config.js 的 CSS 变量色板与 main.css 的 LOGO 显隐。index.html 内联
 * 预设 data-theme，首屏无闪白。
 * 配色轴与版式轴正交：版式密度见 useSkin（html[data-skin]），两者可任意组合
 * （深色 × 宽松版式 = 设计稿 P10 那一帧）。
 */
import { computed, ref } from 'vue'

/** 落到 html[data-theme] 的实际配色（classic 用「无属性」表达） */
export type ThemeId = 'classic' | 'logo-blue' | 'chatgpt' | 'dark'
/** 用户可选值：四种显式配色 + 跟随系统 */
export type ThemePref = ThemeId | 'system'

const STORAGE_KEY = 'm10.theme'
/** 浅色兜底：跟随系统且系统为浅色时用这套 */
const LIGHT_FALLBACK: ThemeId = 'chatgpt'

const DARK_QUERY = '(prefers-color-scheme: dark)'

function isPref(v: string | null): v is ThemePref {
  return (
    v === 'classic' || v === 'logo-blue' || v === 'chatgpt' || v === 'dark' || v === 'system'
  )
}

function resolve(pref: ThemePref): ThemeId {
  if (pref !== 'system') return pref
  return window.matchMedia(DARK_QUERY).matches ? 'dark' : LIGHT_FALLBACK
}

function readPref(): ThemePref {
  const saved = localStorage.getItem(STORAGE_KEY)
  return isPref(saved) ? saved : LIGHT_FALLBACK
}

const current = ref<ThemePref>(readPref())
const resolved = computed<ThemeId>(() => resolve(current.value))

function apply(theme: ThemeId): void {
  // classic 沿用「无 data-theme 属性」语义（:root 即近黑令牌，历史选择器零改动）
  if (theme === 'classic') delete document.documentElement.dataset.theme
  else document.documentElement.dataset.theme = theme
}

apply(resolved.value)

// 跟随系统：系统深浅色变化时实时重解析（显式配色不受影响）
window.matchMedia(DARK_QUERY).addEventListener('change', () => {
  if (current.value === 'system') apply(resolve('system'))
})

export function useTheme() {
  function setTheme(pref: ThemePref): void {
    current.value = pref
    localStorage.setItem(STORAGE_KEY, pref)
    apply(resolve(pref))
  }
  return { pref: current, theme: resolved, setTheme }
}
