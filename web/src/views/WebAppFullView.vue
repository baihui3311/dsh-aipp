<script setup lang="ts">
/**
 * 网页小程序全屏页（迭代 11，顶级路由 /webapp/:id，无侧栏外壳——
 * 管理页「打开」与报告卡发布后直达）。详情闸=agent:chat 登录即可看。
 * - iframe srcdoc 渲染发布时 html 快照（sandbox="allow-scripts allow-popups allow-forms allow-modals"
 *   无 allow-same-origin=独立源：大屏脚本动效可跑，且无法触达主应用 DOM/存储——
 *   与报告卡「新窗口打开」同信任级，隔离性反而更强）
 * - 数据文件内联注入（018）：srcdoc 壳内 fetch 无法携带 token，数据文件由父页面
 *   全文拉取后内联进 srcdoc（<!--M10:DATA--> 占位替换，无则插 </head> 前）；
 *   文件内容为 JSONP 赋值形态 JS，'</' 已在后端改写 '<\/'，内联不破坏外层标签
 * - 30s 轮询 /latest：updated_at 或任一文件时间戳变化 → 重取详情与文件重组 srcdoc
 *   （采集任务定时渲染 data.js 后全屏页在线自动刷新；轮询失败静默，下周期再试）
 * - 顶栏：返回 + 标题 + 来源智能体；错误态按 40401/40301 分支
 * 文案来自 components/webapp/texts.json（UI 框架层常量，JSON 豁免硬编码扫描）。
 */
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ApiError } from '../api/http'
import { getWebapp, getWebappFile, getWebappLatest } from '../api/webapp'
import WinControls from '../components/common/WinControls.vue'
import { extractTables } from '../components/chat/artifactTables'
import texts from '../components/webapp/texts.json'
import { useCatalogStore } from '../stores/catalog'
import type { WebAppDetail, WebAppLatest } from '../types'

const POLL_INTERVAL_MS = 30000

const route = useRoute()
const router = useRouter()
const catalog = useCatalogStore()
const t = texts

const detail = ref<WebAppDetail | null>(null)
const latest = ref<WebAppLatest | null>(null)
const loading = ref(true)
const errorCode = ref<number | null>(null)
let pollTimer: number | null = null

/**
 * 顶栏三态（第 11 期，设计稿 P21 与 P05 画布头同口径）：看板 / 数据 / 源码。
 * 「数据」取快照 HTML 里内嵌的 `<table>`——看板类快照的表格多由内嵌 JS 画，静态
 * HTML 里没有 `<table>`，此时不出现该页签（与画布同一判据，不给空表）。
 */
const tab = ref<'board' | 'data' | 'source'>('board')
const dataTables = computed(() => extractTables(detail.value?.html ?? ''))
const dataRowCount = computed(() => dataTables.value.reduce((n, x) => n + x.rows.length, 0))
const sourceText = computed(() => detail.value?.html ?? '')
/** 版本徽标：网页小程序没有版本号，只有发布快照时间（30s 轮询会原地换新快照） */
const snapshotAt = computed(() => {
  const iso = detail.value?.updated_at
  if (!iso) return ''
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return ''
  const pad = (n: number): string => String(n).padStart(2, '0')
  return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
})

function switchTab(next: 'board' | 'data' | 'source'): void {
  tab.value = next
}

function errorText(code: number): string {
  if (code === 40401) return t.full.not_found
  if (code === 40301) return t.full.forbidden
  return t.full.fallback
}

/** 数据文件全文 → 内联 script 块（render_data_file 三方契约的父页面消费侧） */
async function injectDataFiles(webapp: WebAppDetail, id: number): Promise<WebAppDetail> {
  const files = webapp.files ?? []
  if (files.length === 0) return webapp
  const scripts = await Promise.all(
    files.map(async (f) => {
      const file = await getWebappFile(id, f.name)
      // 闭合标签用 '<\/' 冗余转义（求值不变），避免字面量提前闭合 SFC 脚本块
      return `<script>\n${file.content}<\/script>`
    }),
  )
  const block = scripts.join('\n')
  if (webapp.html.includes('<!--M10:DATA-->')) {
    webapp.html = webapp.html.replace('<!--M10:DATA-->', block)
  } else if (/<\/head>/i.test(webapp.html)) {
    webapp.html = webapp.html.replace(/<\/head>/i, `${block}\n</head>`)
  } else {
    webapp.html = `${block}\n${webapp.html}`
  }
  return webapp
}

async function loadWebapp(id: number): Promise<void> {
  const [webapp, latestPayload] = await Promise.all([
    getWebapp(id).then((w) => injectDataFiles(w, id)),
    getWebappLatest(id),
  ])
  detail.value = webapp
  latest.value = latestPayload
}

/** 版本签名：updated_at + 文件时间戳映射（任一变化即视为新版本） */
function latestSignature(l: WebAppLatest): string {
  return [l.updated_at, ...Object.entries(l.files).map(([k, v]) => `${k}:${v}`)].join('|')
}

async function checkLatest(): Promise<void> {
  if (detail.value === null || latest.value === null || document.hidden) return
  try {
    const id = Number(route.params.id)
    const payload = await getWebappLatest(id)
    if (latestSignature(payload) !== latestSignature(latest.value)) {
      await loadWebapp(id)
    }
  } catch {
    // 轮询失败静默（网络抖动/下一周期恢复）；首载失败已由 errorCode 分支呈现
  }
}

async function fetchDetail(): Promise<void> {
  loading.value = true
  errorCode.value = null
  try {
    const id = Number(route.params.id)
    await loadWebapp(id)
  } catch (e) {
    errorCode.value = e instanceof ApiError ? e.code : -1
    detail.value = null
    latest.value = null
  } finally {
    loading.value = false
  }
}

function startPolling(): void {
  pollTimer = window.setInterval(() => {
    void checkLatest()
  }, POLL_INTERVAL_MS)
}

function goBack(): void {
  // 2.1.65：在新窗口（window.open 打开）里 history 只有一条，router.back() 无处可回，
  // 表现为「左上返回失效」——无历史时直接落到应用内落点（开发面板→小程序列表，业务用户→对话首页）。
  if (window.history.length > 1) {
    void router.back()
    return
  }
  void router.push(catalog.hasDevPanel ? '/dev/webapps' : '/chat')
}



onMounted(() => {
  void fetchDetail().finally(() => {
    if (errorCode.value === null) startPolling()
  })
})

onBeforeUnmount(() => {
  if (pollTimer !== null) {
    window.clearInterval(pollTimer)
    pollTimer = null
  }
})
</script>

<template>
  <div class="flex h-screen w-screen flex-col bg-white">
    <!-- 顶栏（2.1.67：改用 <header> 语义——全局 CSS 使其整条为拖拽区且按钮 no-drag，
         根治「按钮只有下半截可点」（此前无 header/main 时注入的全宽拖拽条盖住按钮上半截）；
         源码页签隐藏；返回移到右上角，与最小化/最大化并排） -->
    <header class="waf-head flex h-12 shrink-0 items-center gap-3 border-b border-line bg-sidebar pl-4 pr-0">
      <span class="min-w-0 truncate text-[14px] font-medium text-ink">{{ detail?.title ?? '' }}</span>
      <span v-if="detail?.source_agent_code" class="shrink-0 rounded-full bg-white px-2 py-0.5 text-[11px] text-ink-faint">
        {{ detail.source_agent_code }}
      </span>
      <span class="flex-1"></span>
      <!-- 版本徽标（P21：常驻）——快照时间，30s 轮询到新版即原地更新 -->
      <span
        v-if="snapshotAt"
        class="shrink-0 rounded-full border border-line bg-white px-2 py-0.5 text-[11px] text-ink-faint"
        :title="t.full.snapshot_hint"
      >{{ snapshotAt }}</span>
      <!-- 页签：看板 / 数据（2.1.67：源码页签按拍板隐藏） -->
      <div v-if="detail" class="flex shrink-0 items-center gap-1 rounded-full border border-line bg-white p-0.5">
        <button
          type="button"
          class="waf-tab"
          :class="tab === 'board' ? 'waf-tab-on' : ''"
          @click="switchTab('board')"
        >{{ t.full.tab_board }}</button>
        <button
          v-if="dataTables.length > 0"
          type="button"
          class="waf-tab"
          :class="tab === 'data' ? 'waf-tab-on' : ''"
          @click="switchTab('data')"
        >{{ t.full.tab_data }}</button>
      </div>
      <!-- 2.1.67 自绘窗控 + 返回（右上角三钮：最小化 / 最大化 / 返回；无关闭——退出走返回） -->
      <WinControls :close="false" class="ml-1 h-full" />
      <button
        type="button"
        class="flex h-full w-[84px] shrink-0 items-center justify-center gap-1.5 text-ink-secondary transition-colors hover:bg-black/10 hover:text-ink"
        :title="t.full.back"
        @click="goBack"
      >
        <svg viewBox="0 0 24 24" class="h-4 w-4 shrink-0" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round">
          <path d="M15 18l-6-6 6-6" />
        </svg>
        <span class="text-[13px]">{{ t.full.back }}</span>
      </button>
    </header>

    <!-- 加载 / 错误 / 全屏内容 -->
    <div v-if="loading" class="flex flex-1 items-center justify-center text-body text-ink-faint">
      {{ t.full.loading }}
    </div>
    <div v-else-if="errorCode !== null" class="flex flex-1 items-center justify-center text-body text-ink-secondary">
      {{ errorText(errorCode) }}
    </div>
    <div v-else-if="detail && tab === 'data'" class="canvas-data min-h-0 flex-1 overflow-auto px-6 py-5">
      <div class="mb-3 text-[12px] text-ink-faint">
        快照内嵌表格 · {{ dataTables.length }}{{ t.full.data_table_unit }}{{ dataRowCount }} 行（取自看板自身，非数据库原始行）
      </div>
      <div
        v-for="(tb, ti) in dataTables"
        :key="ti"
        class="mb-5 overflow-hidden rounded-card border border-line bg-white"
      >
        <table class="w-full border-collapse text-[12.5px]">
          <thead>
            <tr class="bg-sidebar text-left text-[11.5px] text-ink-secondary">
              <th v-for="c in tb.columns" :key="c" class="border-b border-line px-3 py-2 font-medium">{{ c }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="(r, ri) in tb.rows" :key="ri" class="border-b border-line last:border-0">
              <td
                v-for="(cell, ci) in r"
                :key="ci"
                class="px-3 py-2 text-ink"
                :class="/^-?[\d.,%]+\s*[^\d.,%\s]*$/.test(cell) ? 'text-right tabular-nums' : ''"
              >{{ cell }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
    <pre
      v-else-if="detail && tab === 'source'"
      class="m-0 min-h-0 flex-1 overflow-auto whitespace-pre-wrap break-all bg-sidebar px-6 py-5 font-mono text-[12px] leading-6 text-ink-secondary"
      :title="t.full.source_hint"
    >{{ sourceText }}</pre>
    <iframe
      v-else-if="detail"
      :srcdoc="detail.html"
      sandbox="allow-scripts allow-popups allow-forms allow-modals"
      title="网页小程序"
      class="min-h-0 w-full flex-1 border-0 bg-white"
    ></iframe>
  </div>
</template>

<style scoped>
/* 顶栏三态钮：无边框小胶囊，选中态走中性灰（ChatGPT 口径，不用彩色） */
.waf-tab {
  @apply rounded-full px-2.5 py-1 text-[12px] text-ink-secondary transition-colors hover:text-ink;
}
.waf-tab-on {
  @apply bg-muted font-medium text-ink;
}
</style>
