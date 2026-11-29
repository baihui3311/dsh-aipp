/**
 * /health 共享探测（2026-09-17 顶栏版本号批次抽出）：
 * online（绿/红连接状态）+ version（后端 app_version，顶栏右上角与底栏共用）。
 * 模块级单例：首个消费者触发 30s 轮询，应用生命周期常驻（/health 无认证、限流豁免口径，
 * 30s 一次开销可忽略）；origin 同源直取，BS/CS 通用。
 */
import { reactive } from 'vue'

const origin = window.location.origin

/** 是否 CS 桌面客户端（Electron UA；用于顶栏右上角避让原生窗控 overlay） */
export const isDesktopClient = navigator.userAgent.includes('Electron')

const online = reactive({ value: true })
const version = reactive({ value: '' })
let started = false

async function probe(): Promise<void> {
  try {
    const r = await fetch(`${origin}/health`, { signal: AbortSignal.timeout(4000) })
    online.value = r.ok
    if (r.ok) {
      const data: unknown = await r.json()
      version.value =
        typeof data === 'object' && data !== null && 'version' in data && typeof (data as { version: unknown }).version === 'string'
          ? (data as { version: string }).version
          : ''
    }
  } catch {
    online.value = false
  }
}

/** 幂等启动共享轮询；返回响应式 online/version（reactive 包装，模板直接属性访问） */
export function useHealthStatus(): { online: { value: boolean }; version: { value: string } } {
  if (!started) {
    started = true
    void probe()
    window.setInterval(() => void probe(), 30000)
  }
  return { online, version }
}
