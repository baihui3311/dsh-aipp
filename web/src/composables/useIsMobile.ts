/**
 * 窄屏判定共享单例（2026-09-20 移动端 B/S 批次抽出）：
 * matchMedia('(max-width: 767px)')，模块级单例监听 change；
 * 消费方（MainView 移动抽屉等）按 isMobile.value 分支渲染。
 */
import { reactive } from 'vue'

const state = reactive({ value: false })

const mql =
  typeof window.matchMedia === 'function' ? window.matchMedia('(max-width: 767px)') : null

if (mql) {
  state.value = mql.matches
  // 旧 Safari 无 addEventListener：有则用之，否则退回 addListener
  if (typeof mql.addEventListener === 'function') {
    mql.addEventListener('change', (e) => {
      state.value = e.matches
    })
  } else {
    mql.addListener((e) => {
      state.value = e.matches
    })
  }
}

export function useIsMobile(): { isMobile: { value: boolean } } {
  return { isMobile: state }
}
