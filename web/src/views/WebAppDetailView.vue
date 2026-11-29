<script setup lang="ts">
/**
 * 网页小程序整页详情（2026-10-16 能力目录改版，设计稿 §6-2 `/dev/webapps/:id`）。
 * 只读查看器 + 元信息栏：现网该对象只有「列表卡 + 全屏页」，没有中间态可读详情。
 * 页签 = 看板（发布快照预览）/ 数据 N（数据文件 + 快照内嵌表格）/ 源码（只读）/ 访问与版本。
 * 写动作只有「重命名」（与列表同一条 PUT /webapps/{id} 通道，就地内联，不弹原生框）；
 * 快照正文不提供编辑——发布即快照，改内容必须回对话重新发布（§6-2 只读口径）。
 * 数据源全部是现有接口：GET /webapps/{id}（html + 文件摘要）、/latest（版本水位）、
 * /files/{name}（数据文件全文，父页拉取后替换 <!--M10:DATA--> 占位，与全屏页同口径）。
 * 文案来自 components/webapp/texts.json。
 */
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ApiError } from '../api/http'
import { getWebapp, getWebappFile, getWebappLatest, updateWebapp } from '../api/webapp'
import CatalogDetail from '../components/catalog/CatalogDetail.vue'
import type { CatalogTag } from '../components/catalog/CatalogCard.vue'
import { useToast } from '../composables/useToast'
import { extractTables } from '../components/chat/artifactTables'
import { fmtDateTime } from '../utils/format'
import texts from '../components/webapp/texts.json'
import type { WebAppDetail, WebAppLatest } from '../types'

const route = useRoute()
const router = useRouter()
const toast = useToast()
const t = texts
const d = t.detail
const c = t.catalog
const pg = t.page

/** 一次最多内联的数据文件数（全屏页无上限；详情页只是预览，超大文件集时截断并如实标注） */
const MAX_INJECT_FILES = 8
const BOARD_W = 1920
const BOARD_H = 1080

const detail = ref<WebAppDetail | null>(null)
const latest = ref<WebAppLatest | null>(null)
const loading = ref(true)
const errorText = ref('')
const tab = ref('board')
/** 卸载标记：预览载荷可达数 MB，异步回来时不能再写回已销毁的组件 */
let disposed = false

const dataTables = computed(() => extractTables(detail.value?.html ?? ''))
const tableRowCount = computed(() => dataTables.value.reduce((n, x) => n + x.rows.length, 0))
const fileCount = computed(() => detail.value?.files?.length ?? 0)

const tabs = computed(() => [
  { key: 'board', label: d.tab_board },
  // 页签计数与卡片「数据表 N」同源（数据文件数），两处数字必须一致
  { key: 'data', label: fill(d.tab_data, { n: String(fileCount.value) }) },
  { key: 'source', label: d.tab_source },
  { key: 'access', label: d.tab_access },
])

function fill(tpl: string, kv: Record<string, string>): string {
  return Object.entries(kv).reduce((acc, [k, v]) => acc.replace(`{${k}}`, v), tpl)
}

function errorTextOf(code: number): string {
  if (code === 40401) return d.not_found
  if (code === 40301) return t.full.forbidden
  const map = t.errors as Record<string, string>
  return map[String(code)] ?? map.fallback
}

/** 数据文件全文 → 内联 script 块（与 WebAppFullView 同一份 render_data_file 消费口径） */
async function injectDataFiles(webapp: WebAppDetail): Promise<WebAppDetail> {
  const files = (webapp.files ?? []).slice(0, MAX_INJECT_FILES)
  if (files.length === 0) return webapp
  const id = webapp.id
  const scripts = await Promise.all(
    files.map(async (f) => {
      const file = await getWebappFile(id, f.name)
      // 闭合标签用 '<\/' 冗余转义（求值不变），避免字面量提前闭合本 SFC 的脚本块
      return `<script>\n${file.content}<\/script>`
    }),
  )
  const block = scripts.join('\n')
  const html = webapp.html.includes('<!--M10:DATA-->')
    ? webapp.html.replace('<!--M10:DATA-->', block)
    : /<\/head>/i.test(webapp.html)
      ? webapp.html.replace(/<\/head>/i, `${block}\n</head>`)
      : `${block}\n${webapp.html}`
  return { ...webapp, html }
}

async function fetchOne(): Promise<void> {
  loading.value = true
  errorText.value = ''
  const id = Number(route.params.id)
  try {
    const [webapp, watermark] = await Promise.all([getWebapp(id), getWebappLatest(id)])
    if (disposed) return
    detail.value = await injectDataFiles(webapp)
    latest.value = watermark
  } catch (e) {
    if (disposed) return
    detail.value = null
    latest.value = null
    errorText.value = errorTextOf(e instanceof ApiError ? e.code : -1)
  } finally {
    if (!disposed) loading.value = false
  }
}

// ---------- hero 元信息与操作 ----------
const statusTags = computed<CatalogTag[]>(() =>
  detail.value ? [{ text: d.status_published, tone: 'ok' }] : [],
)

const heroSub = computed(() => {
  const item = detail.value
  if (!item) return ''
  const parts = [
    item.source_agent_code ? fill(d.hero_sub_agent, { agent: item.source_agent_code }) : d.hero_sub_none,
  ]
  if (item.source_artifact_id !== null) parts.push(fill(d.hero_sub_artifact, { artifact: String(item.source_artifact_id) }))
  parts.push(fill(d.hero_sub_snapshot, { time: fmtDateTime(item.updated_at) }))
  parts.push(fill(d.hero_sub_tables, { n: String(fileCount.value) }))
  parts.push(d.hero_sub_refresh)
  return parts.join(d.hero_sub_join)
})

/** hero 缩略图倍率：46×46 图标位铺满 1920×1080 画布（cover，与列表卡同一套 srcdoc 缩放机制） */
const heroScale = computed(() => Math.max(46 / BOARD_W, 46 / BOARD_H))

const linkPath = computed(() => (detail.value ? `/webapp/${detail.value.id}` : ''))
const linkUrl = computed(() =>
  detail.value ? new URL(router.resolve(`/webapp/${detail.value.id}`).href, window.location.href).href : '',
)

function openNewWindow(): void {
  if (!detail.value) return
  window.open(router.resolve(`/webapp/${detail.value.id}`).href, '_blank')
}

function legacyCopy(text: string, done: () => void): void {
  try {
    const ta = document.createElement('textarea')
    ta.value = text
    ta.style.position = 'fixed'
    ta.style.opacity = '0'
    document.body.appendChild(ta)
    ta.select()
    document.execCommand('copy')
    document.body.removeChild(ta)
    done()
  } catch {
    toast.show(d.copy_failed, 'error')
  }
}

function copyLink(): void {
  const url = linkUrl.value
  if (url === '') return
  const done = (): void => toast.show(d.copy_success, 'success')
  if (navigator.clipboard?.writeText) {
    navigator.clipboard.writeText(url).then(done).catch(() => legacyCopy(url, done))
  } else {
    legacyCopy(url, done)
  }
}

/** 重命名（只改标题，链接与快照不动）：详情不提供其它写操作 */
const renaming = ref(false)
const renameDraft = ref('')
const renameActing = ref(false)

function startRename(): void {
  renameDraft.value = detail.value?.title ?? ''
  renaming.value = true
}

async function saveRename(): Promise<void> {
  const item = detail.value
  if (item === null || renameActing.value) return
  const title = renameDraft.value.trim()
  if (title === '' || title === item.title) {
    renaming.value = false
    return
  }
  renameActing.value = true
  try {
    await updateWebapp(item.id, { title })
    item.title = title
    renaming.value = false
    toast.show(pg.rename_success, 'success')
  } catch (e) {
    toast.show(errorTextOf(e instanceof ApiError ? e.code : -1), 'error')
  } finally {
    renameActing.value = false
  }
}

/** 发给智能体分析（024 口径，与全屏页同一颗会话种子） */
function askAgent(): void {
  const item = detail.value
  if (item === null) return
  const agent = item.source_agent_code || 'general-agent'
  const state = encodeURIComponent(JSON.stringify({ webapp_id: item.id, source: 'dashboard' }))
  void router.push(`/chat?agent=${encodeURIComponent(agent)}&state=${state}`)
}

function back(): void {
  void router.push('/dev/webapps')
}

onMounted(() => {
  void fetchOne()
})
onBeforeUnmount(() => {
  // 离开即丢预览载荷：看板 html 可达数 MB，异步回来时也不再写回（否则跟着路由栈挂着）
  disposed = true
  detail.value = null
  latest.value = null
})
</script>

<template>
  <CatalogDetail
    :title="detail?.title ?? '—'"
    :subtitle="heroSub"
    :status-tags="statusTags"
    :tabs="tabs"
    :back-label="d.back"
    :loading="loading"
    :loading-text="t.full.loading"
    :error-text="errorText"
    v-model:tab="tab"
    @back="back"
    @retry="fetchOne"
  >
    <!-- hero 图标位 = 真实看板缩略图（46×46 铺满，与列表卡同一套定宽缩放） -->
    <template #icon>
      <span class="block h-full w-full overflow-hidden rounded-card bg-white">
        <iframe
          v-if="detail"
          :srcdoc="detail.html"
          sandbox="allow-scripts"
          scrolling="no"
          tabindex="-1"
          aria-hidden="true"
          class="pointer-events-none select-none border-0"
          :style="{ width: `${1920}px`, height: `${1080}px`, transform: `scale(${heroScale})`, transformOrigin: '0 0' }"
        ></iframe>
      </span>
    </template>

    <template #actions>
      <button
        type="button"
        class="rounded-control bg-ink px-3 py-1.5 text-[12.5px] font-medium text-white transition-opacity hover:opacity-90 disabled:opacity-50"
        :disabled="detail === null"
        @click="openNewWindow"
      >
        {{ d.op_open_new }}
      </button>
      <button
        type="button"
        class="rounded-control border border-line bg-white px-3 py-1.5 text-[12.5px] text-ink-secondary transition-colors hover:border-primary hover:text-primary disabled:opacity-50"
        :disabled="detail === null"
        @click="copyLink"
      >
        {{ d.op_copy }}
      </button>
      <button
        type="button"
        class="rounded-control border border-line bg-white px-3 py-1.5 text-[12.5px] text-ink-secondary transition-colors hover:border-primary hover:text-primary disabled:opacity-50"
        :disabled="detail === null || renaming"
        @click="startRename"
      >
        {{ d.op_rename }}
      </button>
      <button
        type="button"
        class="rounded-control border border-line bg-white px-3 py-1.5 text-[12.5px] text-ink-secondary transition-colors hover:border-primary hover:text-primary disabled:opacity-50"
        :disabled="detail === null"
        @click="askAgent"
      >
        {{ d.op_ask_agent }}
      </button>
    </template>

    <template #content>
      <template v-if="detail">
        <!-- 重命名内联条（危险动作与写动作一律不弹原生框；快照正文不可编辑） -->
        <div v-if="renaming" class="cat-confirm mb-3">
          <input
            v-model="renameDraft"
            type="text"
            maxlength="200"
            :placeholder="d.rename_ph"
            class="min-w-[180px] flex-1 rounded-control border border-line bg-white px-2 py-1 text-[12.5px] text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
            @keydown.enter="saveRename"
            @keydown.esc="renaming = false"
          />
          <span class="text-[11.5px] text-[#b25e09]">{{ d.rename_hint }}</span>
          <button
            type="button"
            class="rounded-control bg-primary px-3 py-1 text-[12px] font-medium text-white disabled:opacity-60"
            :disabled="renameActing"
            @click="saveRename"
          >
            {{ pg.rename_save }}
          </button>
          <button
            type="button"
            class="rounded-control border border-line bg-white px-3 py-1 text-[12px] text-ink-secondary hover:bg-sidebar"
            @click="renaming = false"
          >
            {{ pg.rename_cancel }}
          </button>
        </div>

        <!-- ① 看板：发布快照预览（iframe srcdoc，与全屏页同一信任级沙箱） -->
        <div v-if="tab === 'board'" class="cat-sec">
          <div class="cat-sec__h">
            {{ d.sec_preview }}<span>{{ d.sec_preview_hint }}</span>
          </div>
          <div class="cat-sec__b">
            <p class="mb-2 text-[11.5px] text-ink-faint">{{ d.sec_preview_note }}</p>
            <iframe
              :srcdoc="detail.html"
              sandbox="allow-scripts allow-popups allow-forms allow-modals"
              :title="detail.title"
              class="h-[520px] w-full rounded-control border border-line bg-white"
            ></iframe>
          </div>
        </div>

        <!-- ② 数据：数据文件（卡片「数据表 N」的同一口径）+ 快照内嵌表格 -->
        <template v-if="tab === 'data'">
          <div class="cat-sec">
            <div class="cat-sec__h">
              {{ d.sec_files }}<span>{{ fill(d.sec_files_hint, { n: String(fileCount) }) }}</span>
            </div>
            <div class="cat-sec__b">
              <p v-if="fileCount === 0" class="text-ink-faint">{{ d.sec_files_empty }}</p>
              <table v-else class="w-full border-collapse text-[12.5px]">
                <tbody>
                  <tr v-for="f in detail.files" :key="f.name" class="border-b border-line last:border-0">
                    <td class="py-1.5 pr-3 font-mono text-ink">{{ f.name }}</td>
                    <td class="w-24 py-1.5 pr-3 text-ink-secondary">{{ f.kind }}</td>
                    <td class="w-44 py-1.5 text-right text-ink-faint">{{ fmtDateTime(f.updated_at) }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>
          <div class="cat-sec">
            <div class="cat-sec__h">
              {{ d.sec_tables }}<span>{{ fill(d.sec_tables_hint, { n: String(dataTables.length), rows: String(tableRowCount) }) }}</span>
            </div>
            <div class="cat-sec__b">
              <p v-if="dataTables.length === 0" class="text-ink-faint">{{ d.sec_tables_empty }}</p>
              <div v-else class="flex flex-col gap-4">
                <div v-for="(tb, ti) in dataTables" :key="ti" class="overflow-hidden rounded-control border border-line">
                  <table class="w-full border-collapse text-[12.5px]">
                    <thead>
                      <tr class="bg-sidebar text-left text-[11.5px] text-ink-secondary">
                        <th v-for="col in tb.columns" :key="col" class="border-b border-line px-3 py-2 font-medium">{{ col }}</th>
                      </tr>
                    </thead>
                    <tbody>
                      <tr v-for="(r, ri) in tb.rows.slice(0, 50)" :key="ri" class="border-b border-line last:border-0">
                        <td v-for="(cell, ci) in r" :key="ci" class="px-3 py-1.5 text-ink">{{ cell }}</td>
                      </tr>
                    </tbody>
                  </table>
                </div>
              </div>
            </div>
          </div>
        </template>

        <!-- ③ 源码（只读） -->
        <div v-if="tab === 'source'" class="cat-sec">
          <div class="cat-sec__h">
            {{ d.sec_source }}<span>{{ d.sec_source_hint }}</span>
          </div>
          <pre
            class="m-0 max-h-[620px] overflow-auto whitespace-pre-wrap break-all bg-sidebar px-4 py-3 font-mono text-[12px] leading-[1.6] text-ink-secondary"
          >{{ detail.html }}</pre>
        </div>

        <!-- ④ 访问与版本 -->
        <div v-if="tab === 'access'" class="cat-sec">
          <div class="cat-sec__h">{{ d.sec_access }}<span>{{ d.sec_access_note }}</span></div>
          <div class="cat-sec__b">
            <div class="cat-kv">
              <div>
                <div class="cat-kv__k">{{ d.kv_link }}</div>
                <div class="cat-kv__v font-mono">{{ linkPath }}</div>
              </div>
              <div>
                <div class="cat-kv__k">{{ d.kv_published }}</div>
                <div class="cat-kv__v">{{ fmtDateTime(detail.created_at) }}</div>
              </div>
              <div>
                <div class="cat-kv__k">{{ d.kv_updated }}</div>
                <div class="cat-kv__v">{{ fmtDateTime(detail.updated_at) }}</div>
              </div>
              <div>
                <div class="cat-kv__k">{{ d.sec_watermark }}</div>
                <div class="cat-kv__v font-mono text-[12px]">{{ latest?.updated_at ?? '—' }}</div>
              </div>
            </div>
          </div>
        </div>
      </template>
    </template>

    <template #aside>
      <div v-if="detail" class="cat-kv">
        <div>
          <div class="cat-kv__k">{{ d.kv_link }}</div>
          <div class="cat-kv__v font-mono">{{ linkPath }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_source }}</div>
          <div class="cat-kv__v">
            {{ detail.source_agent_code ?? d.hero_sub_none }}
            <template v-if="detail.source_artifact_id !== null">
              · {{ fill(c.sub_artifact, { artifact: String(detail.source_artifact_id) }) }}
            </template>
          </div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_published }}</div>
          <div class="cat-kv__v">{{ fmtDateTime(detail.created_at) }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_updated }}</div>
          <div class="cat-kv__v">{{ fmtDateTime(detail.updated_at) }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_visibility }}</div>
          <div class="cat-kv__v text-[12px]">{{ d.kv_visibility_value }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_data_files }}</div>
          <div class="cat-kv__v">{{ fileCount }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_inline_tables }}</div>
          <div class="cat-kv__v">{{ dataTables.length }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_visit }}</div>
          <div class="cat-kv__v text-[12px] text-ink-faint">{{ d.kv_visit_none }}</div>
        </div>
      </div>
    </template>
  </CatalogDetail>
</template>
