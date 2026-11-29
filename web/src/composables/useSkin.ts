/**
 * 版式轴（2026-10-14 第 1 期）：chatgpt（宽松版式，2026-10-15 起默认）/ office（紧凑版式）。
 * 与配色轴 useTheme 正交——只管结构与密度（圆角、字阶、栏宽、气泡、顶栏高、滚动条），
 * 由 html[data-skin] 驱动 main.css 的 `html[data-skin='chatgpt'] …` 覆盖块。
 * 持久化 localStorage 'm10.skin'；index.html 内联预设，首屏无跳版。
 */
import { ref } from 'vue'

export type SkinId = 'office' | 'chatgpt'

const STORAGE_KEY = 'm10.skin'

function initial(): SkinId {
  return localStorage.getItem(STORAGE_KEY) === 'office' ? 'office' : 'chatgpt'
}

const current = ref<SkinId>(initial())

function apply(skin: SkinId): void {
  if (skin === 'chatgpt') document.documentElement.dataset.skin = 'chatgpt'
  else delete document.documentElement.dataset.skin
}

apply(current.value)

export function useSkin() {
  function setSkin(skin: SkinId): void {
    current.value = skin
    localStorage.setItem(STORAGE_KEY, skin)
    apply(skin)
  }
  return { skin: current, setSkin }
}
