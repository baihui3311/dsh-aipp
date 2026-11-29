<script setup lang="ts">
/**
 * 技能整页详情（2026-10-16 能力目录改版，设计稿 §5-2 `/dev/skills/:code`）。
 * 路由用 code 不用 id：技能是「同 code 多版本行」模型，读者手里只有 @code。
 * 数据源：GET /skills?keyword=code 命中行取最大 id（后端 id 倒序 → 首个精确命中即最新行），
 * 再 GET /skills/{id} 取正文与扫描报告/绑定/授权——两个端点都是现成的，不新增接口。
 * 只读：正文与触发词都来自 SKILL.md frontmatter，本页无编辑控件；「编辑」= 唤起上传新版本抽屉
 * （技能模块没有独立编辑表单，改一处即整包重传，走现有解析→扫描→落库流）。
 * 「在对话中 @ 使用」沿用目录 store 的输入框回填通道（fillInput，同 stores/catalog.ts 技能预填格式）。
 * 文案全部来自 components/skill/texts.json。
 */
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ApiError } from '../api/http'
import { getSkillDetail, listSkills } from '../api/skill'
import CatalogDetail from '../components/catalog/CatalogDetail.vue'
import type { CatalogTag } from '../components/catalog/CatalogCard.vue'
import { CAT_ICON, CAT_ICON_CLASS } from '../components/catalog/catalogShared'
import { skillErrorText, skillTexts } from '../components/skill/skillShared'
import SkillScanReport from '../components/skill/SkillScanReport.vue'
import SkillUploadCard from '../components/skill/SkillUploadCard.vue'
import { useCatalogStore } from '../stores/catalog'
import { fmtDateTime } from '../utils/format'
import { renderMarkdown } from '../utils/markdown'
import type { SkillDetail, SkillSource } from '../types'

/**
 * 详情行的本地视图模型：后端 get_skill_detail 除 SkillDetail 已声明字段外还回传 reviewed_at
 * （审核留痕），types/index.ts 尚未同步（本任务禁改该文件），故页面侧交集消费，缺字段即出「尚未审核」。
 */
type SkillDetailRow = SkillDetail & {
  reviewed_at?: string | null
}

/** 后端 GET /skills 的 size 上限（契约 §7.4 le=100）；解析 code→id 的兜底页数上限 */
const LIST_SIZE = 100
const LIST_MAX_PAGES = 20

const route = useRoute()
const router = useRouter()
const catalog = useCatalogStore()
const t = skillTexts
const d = t.detail

const detail = ref<SkillDetailRow | null>(null)
const loading = ref(true)
const errorText = ref('')
const tab = ref('overview')
/** 「编辑」抽屉（内嵌现有上传流卡，非新建编辑链路） */
const editOpen = ref(false)

const tabs = [
  { key: 'overview', label: d.tab_overview },
  { key: 'md', label: d.tab_md },
  { key: 'triggers', label: d.tab_triggers },
  { key: 'bindings', label: d.tab_bindings },
  { key: 'review', label: d.tab_review },
]

/** code → 最新版本行 id（服务端 keyword 为 LIKE，故仍要精确比对 code；id 倒序取首个命中） */
async function resolveLatestId(code: string): Promise<number | null> {
  for (let p = 1; p <= LIST_MAX_PAGES; p += 1) {
    const res = await listSkills({ keyword: code, page: p, size: LIST_SIZE })
    const hit = (res.items as SkillDetailRow[]).find((r) => r.code === code)
    if (hit !== undefined) return hit.id
    if (res.items.length === 0 || p * LIST_SIZE >= res.total) return null
  }
  return null
}

async function fetchOne(): Promise<void> {
  loading.value = true
  errorText.value = ''
  try {
    const code = String(route.params.code ?? '')
    const id = code === '' ? null : await resolveLatestId(code)
    if (id === null) {
      detail.value = null
      errorText.value = d.not_found
      return
    }
    detail.value = (await getSkillDetail(id)) as SkillDetailRow
  } catch (e) {
    detail.value = null
    errorText.value = e instanceof ApiError ? skillErrorText(e.code) : t.detail.load_failed
  } finally {
    loading.value = false
  }
}

function sourceText(source: SkillSource): string {
  const map = {
    upload: t.list.source_upload,
    dialog: t.list.source_dialog,
    market: t.list.source_market,
    suite: t.list.source_suite,
  }
  return map[source]
}

const statusTags = computed<CatalogTag[]>(() => {
  const s = detail.value
  if (!s) return []
  const review: CatalogTag =
    s.review_status === 'approved'
      ? { text: t.list.review_approved, tone: 'ok' }
      : s.review_status === 'pending'
        ? { text: t.list.review_pending, tone: 'warn' }
        : { text: t.list.review_rejected, tone: 'err' }
  const live: CatalogTag =
    s.status === 'enabled'
      ? { text: t.list.status_enabled, tone: 'ok' }
      : { text: t.list.status_disabled, tone: 'muted' }
  return [review, live]
})

/** hero 一行元信息：显示名（仅与 code 不同才出现）· 版本 · 来源 · 触发词数 · 最新维护 */
const subtitle = computed(() => {
  const s = detail.value
  if (!s) return ''
  const parts = [s.name === s.code ? '' : s.name, d.hero_version.replace('{version}', s.version), sourceText(s.source)]
  if (s.triggers.length > 0) parts.push(d.hero_triggers.replace('{n}', String(s.triggers.length)))
  if (s.updated_at) parts.push(d.hero_updated.replace('{time}', fmtDateTime(s.updated_at)))
  return parts.filter((p) => p !== '').join(' · ')
})

const skillMdHtml = computed(() => (detail.value ? renderMarkdown(detail.value.skill_md) : ''))

const descText = computed(() => {
  const v = typeof detail.value?.description === 'string' ? detail.value.description.trim() : ''
  return v === '' ? t.catalog.desc_missing : v
})

const createdUpdated = computed(() => {
  const s = detail.value
  if (!s) return ''
  const a = s.created_at ? fmtDateTime(s.created_at) : t.common.none
  const b = s.updated_at ? fmtDateTime(s.updated_at) : t.common.none
  return `${a} / ${b}`
})

const reviewedAtText = computed(() => {
  const v = detail.value?.reviewed_at
  return v ? fmtDateTime(v) : d.never_reviewed
})

/**
 * 「在对话中 @ 使用」：写进对话框的格式与 stores/catalog.ts 的技能预填完全一致
 * （@code（显示名）：描述，同名省略括号），回填后跳 /chat 由 InputCard 消费 fillSeq。
 */
function useInChat(): void {
  const s = detail.value
  if (!s) return
  const label = s.name && s.name !== s.code ? `（${s.name}）` : ''
  catalog.fillInput(`@${s.code}${label}${s.description ? `：${s.description}` : ''}`)
  void router.push('/chat')
}

function onReuploaded(): void {
  editOpen.value = false
  void fetchOne()
}

function back(): void {
  void router.push('/dev/skills')
}

onMounted(fetchOne)
</script>

<template>
  <CatalogDetail
    :title="detail?.code ?? '—'"
    :subtitle="subtitle"
    :status-tags="statusTags"
    :icon-path="CAT_ICON.skill"
    :icon-class="CAT_ICON_CLASS.skill"
    :tabs="tabs"
    :back-label="d.back"
    :loading="loading"
    :loading-text="t.common.loading"
    :error-text="errorText"
    v-model:tab="tab"
    @back="back"
    @retry="fetchOne"
  >
    <template #actions>
      <template v-if="detail">
        <button type="button" class="cat-btn cat-btn--dark" @click="editOpen = true">
          {{ d.op_edit }}
        </button>
        <button type="button" class="cat-btn" @click="useInChat">
          {{ d.op_use_in_chat }}
        </button>
      </template>
    </template>

    <template #content>
      <template v-if="detail">
        <div v-if="tab === 'overview'" class="cat-sec">
          <div class="cat-sec__h">
            {{ d.sec_desc }}<span>{{ d.sec_desc_hint }}</span>
          </div>
          <div class="cat-sec__b">{{ descText }}</div>
        </div>

        <div v-if="tab === 'overview'" class="cat-sec">
          <div class="cat-sec__h">
            {{ d.tab_bindings }}<span>{{ detail.bindings.length }}</span>
          </div>
          <div class="cat-sec__b">
            <div v-if="detail.bindings.length === 0" class="text-ink-faint">{{ d.bindings_empty }}</div>
            <table v-else class="tbl w-full border-collapse text-[13px]">
              <thead>
                <tr class="text-left text-[12px] text-ink-faint">
                  <th class="py-1 font-medium">{{ d.section_bindings }}</th>
                  <th class="py-1 font-medium">code</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="b in detail.bindings" :key="b.agent_id" class="border-t border-line">
                  <td class="py-1.5 font-medium text-ink">{{ b.agent_name }}</td>
                  <td class="py-1.5 font-mono text-[12px] text-ink-secondary">{{ b.agent_code }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>

        <!-- SKILL.md 正文：设计稿「不点编辑就能读完一个对象」的核心验收点 -->
        <div v-if="tab === 'md'" class="cat-sec">
          <div class="cat-sec__h">
            {{ d.sec_md }}<span>{{ d.sec_md_hint }}</span>
          </div>
          <div class="md-body px-4 py-3" v-html="skillMdHtml"></div>
        </div>

        <div v-if="tab === 'triggers'" class="cat-sec">
          <div class="cat-sec__h">
            {{ d.sec_triggers }}<span>{{ d.sec_triggers_hint.replace('{n}', String(detail.triggers.length)) }}</span>
          </div>
          <div class="cat-sec__b">
            <div v-if="detail.triggers.length === 0" class="text-ink-faint">{{ d.triggers_empty }}</div>
            <div v-else class="flex flex-wrap gap-1.5">
              <span v-for="tr in detail.triggers" :key="tr" class="cat-tag">{{ tr }}</span>
            </div>
          </div>
        </div>

        <div v-if="tab === 'bindings'" class="cat-sec">
          <div class="cat-sec__h">
            {{ d.tab_bindings }}<span>{{ detail.bindings.length }}</span>
          </div>
          <div class="cat-sec__b">
            <div v-if="detail.bindings.length === 0" class="text-ink-faint">{{ d.bindings_empty }}</div>
            <ul v-else class="flex flex-col gap-1.5">
              <li v-for="b in detail.bindings" :key="b.agent_id" class="flex items-center gap-2 text-[12.5px]">
                <span class="font-medium text-ink">{{ b.agent_name }}</span>
                <span class="font-mono text-[11.5px] text-ink-faint">{{ b.agent_code }}</span>
              </li>
            </ul>
          </div>
        </div>

        <div v-if="tab === 'bindings'" class="cat-sec">
          <div class="cat-sec__h">
            {{ d.section_grants }}<span>{{ detail.grants.length }}</span>
          </div>
          <div class="cat-sec__b">
            <div v-if="detail.grants.length === 0" class="text-ink-faint">{{ d.grants_empty }}</div>
            <div v-else class="flex flex-wrap gap-1.5">
              <span v-for="g in detail.grants" :key="g.role_id" class="cat-tag" :title="g.role_code">
                {{ g.role_name }}
              </span>
            </div>
          </div>
        </div>

        <div v-if="tab === 'review'" class="cat-sec">
          <div class="cat-sec__h">
            {{ d.sec_review }}<span>{{ d.sec_scan_hint }}</span>
          </div>
          <div class="cat-sec__b">
            <ul class="flex flex-col gap-1 text-[12.5px]">
              <li>{{ d.field_review }}：{{ statusTags[0]?.text }}</li>
              <li>{{ d.field_status }}：{{ statusTags[1]?.text }}</li>
              <li>{{ d.reviewed_at }}：{{ reviewedAtText }}</li>
              <li>{{ d.field_created }}：{{ fmtDateTime(detail.created_at) }}</li>
              <li>{{ d.kv_scripts }}：{{ detail.has_scripts ? d.yes : d.no }}</li>
            </ul>
          </div>
        </div>

        <!-- 扫描报告沿用现组件（自带卡片边框，不再套 cat-sec） -->
        <SkillScanReport v-if="tab === 'review'" :report="detail.scan_report" />
      </template>
    </template>

    <template #aside>
      <div v-if="detail" class="cat-kv">
        <div>
          <div class="cat-kv__k">{{ d.kv_code }}</div>
          <div class="cat-kv__v font-mono text-[12px]">{{ detail.code }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_name }}</div>
          <div class="cat-kv__v">{{ detail.name }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_version }} / {{ d.kv_source }}</div>
          <div class="cat-kv__v">v{{ detail.version }} · {{ sourceText(detail.source) }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_status }}</div>
          <div class="cat-kv__v">{{ statusTags.map((x) => x.text).join(' · ') }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_bound }}</div>
          <!-- 详情页的绑定数是 bindings 实测值，比列表聚合字段更可信 -->
          <div class="cat-kv__v">{{ detail.bindings.length }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_grants }}</div>
          <div class="cat-kv__v">{{ detail.grants.length }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_scripts }}</div>
          <div class="cat-kv__v">{{ detail.has_scripts ? d.yes : d.no }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.kv_created }}</div>
          <div class="cat-kv__v text-[12px]">{{ createdUpdated }}</div>
        </div>
      </div>
    </template>
  </CatalogDetail>

  <!-- 「编辑」= 现有上传流卡（同 code 版本递增），不改任何校验与扫描口径 -->
  <template v-if="editOpen">
    <div class="fixed inset-0 z-40 bg-black/20" @click="editOpen = false"></div>
    <aside class="drawer drawer--wide">
      <div class="flex items-center gap-2 border-b border-line px-5 py-3.5">
        <span class="text-title text-ink">{{ d.edit_drawer_title }}</span>
        <span class="flex-1"></span>
        <button
          type="button"
          class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary"
          @click="editOpen = false"
        >
          {{ t.common.close }}
        </button>
      </div>
      <div class="min-h-0 flex-1 overflow-y-auto px-5 py-4">
        <p class="mb-3 text-[12px] leading-relaxed text-ink-faint">{{ d.edit_hint }}</p>
        <SkillUploadCard @installed="onReuploaded" @close="editOpen = false" />
      </div>
    </aside>
  </template>
</template>

<style scoped>
/* SKILL.md 正文样式（与只读抽屉 SkillDetailDrawer 同一套 :deep 规则——
   整页详情要能读正文，样式不能只活在抽屉里） */
.md-body {
  @apply break-words text-[13px] leading-relaxed;
}
.md-body :deep(p) {
  @apply my-2;
}
.md-body :deep(h1),
.md-body :deep(h2),
.md-body :deep(h3),
.md-body :deep(h4) {
  @apply mb-1.5 mt-3 font-semibold text-ink;
}
.md-body :deep(h1) {
  @apply text-[17px];
}
.md-body :deep(h2) {
  @apply text-[16px];
}
.md-body :deep(h3) {
  @apply text-[15px];
}
.md-body :deep(ul) {
  @apply my-2 list-disc pl-5;
}
.md-body :deep(ol) {
  @apply my-2 list-decimal pl-5;
}
.md-body :deep(li) {
  @apply my-0.5;
}
.md-body :deep(strong) {
  @apply font-semibold;
}
.md-body :deep(a) {
  @apply text-primary underline;
}
.md-body :deep(blockquote) {
  @apply my-2 border-l-[3px] border-line pl-3 text-ink-secondary;
}
.md-body :deep(code) {
  @apply rounded bg-primary-soft px-1 py-0.5 text-[12.5px];
}
.md-body :deep(pre) {
  @apply my-2 overflow-x-auto rounded-control bg-primary-soft p-3 text-[12px];
}
.md-body :deep(table) {
  @apply my-2 w-full border-collapse text-[13px];
}
.md-body :deep(th),
.md-body :deep(td) {
  @apply border border-line px-2.5 py-1.5 text-left;
}
.md-body :deep(th) {
  @apply bg-primary-soft font-semibold;
}
</style>
