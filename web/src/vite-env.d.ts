/// <reference types="vite/client" />

// Vue SFC 模块声明（编辑器类型推断用；vue-tsc 原生识别 .vue）
declare module '*.vue' {
  import type { DefineComponent } from 'vue'
  const component: DefineComponent<Record<string, never>, Record<string, never>, unknown>
  export default component
}

// T04：mock / real 接口适配开关（.env.development / .env.production，localStorage「m10_api_mode」可覆盖）
interface ImportMetaEnv {
  readonly VITE_API_MODE?: 'mock' | 'real'
}

interface ImportMeta {
  readonly env: ImportMetaEnv
}
