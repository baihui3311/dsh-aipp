/**
 * 轻量全局 toast（迭代 1 用于「对话能力将于迭代 2 开通」等提示）。
 * 模块级单例状态 + App.vue 顶部居中渲染。
 * 注：本文件为 4.2 文件清单外最小增补（toast 为 T04 验收必需交互，报告已说明）。
 */
import { reactive } from 'vue'

export type ToastKind = 'info' | 'success' | 'error'

export interface ToastItem {
  id: number
  kind: ToastKind
  text: string
}

interface ToastState {
  items: ToastItem[]
}

const state = reactive<ToastState>({ items: [] })
let seq = 0
const DURATION_MS = 2600

function push(text: string, kind: ToastKind): void {
  seq += 1
  const id = seq
  state.items.push({ id, kind, text })
  window.setTimeout(() => {
    const idx = state.items.findIndex((t) => t.id === id)
    if (idx >= 0) state.items.splice(idx, 1)
  }, DURATION_MS)
}

export function useToast(): {
  items: ToastItem[]
  show: (text: string, kind?: ToastKind) => void
} {
  return {
    items: state.items,
    show(text: string, kind: ToastKind = 'info'): void {
      push(text, kind)
    },
  }
}
