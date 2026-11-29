<script setup lang="ts">
/**
 * 专家中心页（迭代 10，R10-16 P1；契约 §7.10，挂 expert:manage）。
 * 2026-10-16 能力目录改版（设计稿 §9-1「人设卡要能读」）：表格页升级为目录外壳标准页——
 * 卡片墙（默认，描述槽即 persona.role）+ 表格（可切，列一不减）+ 搜索/状态页签/知识库筛选/排序/分页。
 * 原能力一项不减：套件安装（按钮 + 拖拽遮罩 + 格式提示）、编辑抽屉与校验、删除两段式确认、40301 错误面板。
 * 操作分层：卡上只留「编辑」+ 启停开关 + ··· 删除；启停用 PUT 的 status 字段（改版前只能在抽屉里改）。
 * 文案全部来自 components/expert/texts.json（JSON 豁免硬编码扫描，同 mcp 口径）。
 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ApiError } from '../api/http'
import { listModelChannels } from '../api/channel'
import { deleteExpert, installExpertSuite, listExperts, updateExpert } from '../api/expert'
import { listKbBases } from '../api/kb'
import { listSkills } from '../api/skill'
import CatalogCard, { type CatalogTag } from '../components/catalog/CatalogCard.vue'
import CatalogShell from '../components/catalog/CatalogShell.vue'
import { CAT_ICON, CAT_ICON_CLASS, catalogTexts } from '../components/catalog/catalogShared'
import { byNameAsc, useCatalog } from '../composables/useCatalog'
import ExpertFormDrawer, {
  type ExpertDetailCache,
  type ExpertRowView,
} from '../components/expert/ExpertFormDrawer.vue'
import { expertErrorText, expertTexts, expertToastText } from '../components/expert/expertShared'
import { useToast } from '../composables/useToast'
import { fmtDateTime } from '../utils/format'
import type { ExpertStatus, ExpertUpdateIn, KbBase, SkillItem } from '../types'

const toast = useToast()
const router = useRouter()
const t = expertTexts
const c = t.catalog

const items = ref<ExpertRowView[]>([])
const loaded = ref(false)
const loading = ref(false)
const loadErrorCode = ref<number | null>(null)

/** 编辑抽屉候选数据（技能/知识库/模型名） */
const skillOptions = ref<SkillItem[]>([])
const kbOptions = ref<KbBase[]>([])
const modelOptions = ref<string[]>([])

/** 抽屉态（null + open=新建；expert + open=编辑） */
const drawerExpert = ref<ExpertRowView | null>(null)
const drawerOpen = ref(false)

/** 删除二次确认进行中的专家 id */
const confirmingId = ref<number | null>(null)
const deleting = ref(false)
/** 启停进行中的专家 id */
const togglingId = ref<number | null>(null)

/** 套件安装（隐藏 file input；安装=专家 upsert + 联动技能 approved+enabled 一步装齐） */
const suiteInput = ref<HTMLInputElement | null>(null)
const installing = ref(false)

/** 拖拽安装（2026-09-17 改版，千问办公参考）：zip 拖入本页任意位置直接安装 */
const dragActive = ref(false)
let dragDepth = 0

function pickSuite(): void {
  suiteInput.value?.click()
}

/** 共享安装入口：文件校验 + 上传（按钮选择与拖拽 drop 都走这里） */
async function installFile(file: File): Promise<void> {
  if (!file.name.toLowerCase().endsWith('.zip')) {
    toast.show(t.list.install_invalid_type, 'error')
    return
  }
  installing.value = true
  try {
    const out = await installExpertSuite(file)
    const tpl = out.op === 'create' ? t.list.install_success_create : t.list.install_success_update
    toast.show(tpl.replace('{name}', out.expert.name).replace('{count}', String(out.skills_installed.length)), 'success')
    void fetchList()
  } catch (e) {
    toast.show(expertToastText(e), 'error')
  } finally {
    installing.value = false
  }
}

async function onSuitePicked(ev: Event): Promise<void> {
  const input = ev.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file || installing.value) return
  await installFile(file)
}

function onDragEnter(ev: DragEvent): void {
  const types = ev.dataTransfer?.types
  if (!types || ![...types].includes('Files')) return
  dragDepth += 1
  dragActive.value = true
}

function onDragLeave(): void {
  dragDepth = Math.max(0, dragDepth - 1)
  if (dragDepth === 0) dragActive.value = false
}

function onDrop(ev: DragEvent): void {
  dragDepth = 0
  dragActive.value = false
  const file = ev.dataTransfer?.files?.[0]
  if (!file || installing.value) return
  void installFile(file)
}

async function fetchList(): Promise<void> {
  loading.value = true
  try {
    // 后端 skills 元素为 {id,code,name} 对象（types/index.ts T17 封盘，按运行时形状收窄）
    // 改版后 keyword 走前端过滤（设计稿 §1：同一份数据两种渲染器），服务端不再带检索条件
    items.value = (await listExperts()) as unknown as ExpertRowView[]
    loaded.value = true
    loadErrorCode.value = null
  } catch (e) {
    loadErrorCode.value = e instanceof ApiError ? e.code : -1
  } finally {
    loading.value = false
  }
}

/** 候选数据加载（失败不阻塞列表，抽屉内候选为空即可） */
async function fetchOptions(): Promise<void> {
  try {
    const skillPage = await listSkills({ status: 'enabled', page: 1, size: 100 })
    skillOptions.value = skillPage.items
  } catch {
    skillOptions.value = []
  }
  try {
    const kbPage = await listKbBases('', 1, 100)
    kbOptions.value = kbPage.items
  } catch {
    kbOptions.value = []
  }
  try {
    const channels = await listModelChannels()
    modelOptions.value = [...new Set(channels.map((x) => x.model_name))]
  } catch {
    modelOptions.value = []
  }
}

function openCreate(): void {
  drawerExpert.value = null
  drawerOpen.value = true
}

function openEdit(expert: ExpertRowView): void {
  confirmingId.value = null
  drawerExpert.value = expert
  drawerOpen.value = true
}

function drawerDetail(): ExpertDetailCache | null {
  const e = drawerExpert.value
  if (!e || !e.persona) return null
  return { persona: e.persona, system_prompt: e.system_prompt ?? '', model_params: e.model_params ?? null }
}

function onSaved(): void {
  // 列表已带 persona/system_prompt/时间戳，保存后重拉即得最新真值，无需前端暂存
  void fetchList()
}

function askDelete(expert: ExpertRowView): void {
  confirmingId.value = expert.id
}

async function confirmDelete(expert: ExpertRowView): Promise<void> {
  if (deleting.value) return
  deleting.value = true
  try {
    await deleteExpert(expert.id)
    confirmingId.value = null
    toast.show(t.list.delete_success, 'success')
    void fetchList()
  } catch (e) {
    toast.show(expertToastText(e), 'error')
  } finally {
    deleting.value = false
  }
}

/** 启停：PUT 支持 status 字段（同抽屉内状态选择），此处即时切换，失败回滚由重新拉列表兜底 */
async function onToggle(expert: ExpertRowView): Promise<void> {
  if (togglingId.value !== null) return
  togglingId.value = expert.id
  const next: ExpertStatus = expert.status === 'active' ? 'disabled' : 'active'
  const payload: ExpertStatusPayload = { status: next }
  try {
    await updateExpert(expert.id, payload)
    void fetchList()
  } catch (e) {
    toast.show(expertToastText(e), 'error')
  } finally {
    togglingId.value = null
  }
}

/** 本地提交载荷：status 为后端 PUT 支持字段（types/index.ts T17 封盘未含，与 ExpertFormDrawer 同口径） */
type ExpertStatusPayload = ExpertUpdateIn & { status?: ExpertStatus }

function kbName(id: number | null): string {
  if (id === null) return t.common.none
  return kbOptions.value.find((k) => k.id === id)?.name ?? String(id)
}

function statusText(status: ExpertStatus): string {
  return status === 'active' ? t.list.status_active : t.list.status_disabled
}
function statusTone(status: ExpertStatus): CatalogTag['tone'] {
  return status === 'active' ? 'ok' : 'muted'
}

// ---------- 目录外壳状态 ----------
function triggersOf(codes: string[]): number {
  let n = 0
  for (const code of codes) n += skillOptions.value.find((s) => s.code === code)?.triggers.length ?? 0
  return n
}

const { keyword, tab, filter, sort, view, page, size, paged, total, tabCounts, sortDefs, tabs, filtered } =
  useCatalog<ExpertRowView>(items, {
    text: (e) => {
      return [
        e.name,
        e.code,
        e.model_name ?? '',
        e.skills.map((s) => `${s.code} ${s.name}`).join(' '),
        e.persona?.role ?? '',
        e.persona?.tone ?? '',
        e.persona?.boundary ?? '',
      ].join(' ')
    },
    tabs: [
      { key: '', label: c.tab_all },
      { key: 'active', label: c.tab_active },
      { key: 'disabled', label: c.tab_disabled },
    ],
    tabOf: (e) => e.status,
    // '' 在 useCatalog 里恒等于「不过滤」，故绑定态用 bound/none 两个哨兵
    filterOf: (e) => (e.kb_base_id === null ? 'none' : 'bound'),
    sorts: [
      { key: 'updated', label: c.sort_updated_desc, cmp: (a, b) => (timeOf(b) ?? '').localeCompare(timeOf(a) ?? '') },
      { key: 'name', label: c.sort_name_asc, cmp: byNameAsc((e) => e.name) },
      { key: 'skills', label: c.sort_skill_desc, cmp: (a, b) => b.skills.length - a.skills.length },
    ],
    defaultSort: 'updated',
    storageKey: 'experts',
  })

function timeOf(e: ExpertRowView): string | null {
  return e.updated_at ?? null
}

const filterOptions = computed(() => [
  { value: '', label: c.filter_kb_all },
  { value: 'bound', label: c.filter_kb_bound },
  { value: 'none', label: c.filter_kb_none },
])

const meta = computed(() => {
  const active = items.value.filter((e) => e.status === 'active').length
  return c.meta_count.replace('{active}', String(active)).replace('{total}', String(items.value.length))
})

function descOf(e: ExpertRowView): string {
  const role = e.persona?.role
  return role ? c.desc_persona.replace('{role}', role) : c.desc_fallback
}

function cardTags(e: ExpertRowView): CatalogTag[] {
  const out: CatalogTag[] = [{ text: c.tag_skills.replace('{n}', String(e.skills.length)), tone: 'skill', key: e.code }]
  out.push({ text: e.kb_base_id === null ? c.tag_kb_none : c.tag_kb.replace('{n}', '1') })
  out.push({ text: e.model_name ?? c.tag_model_default, mono: !e.model_name })
  const triggers = triggersOf(e.skills.map((s) => s.code))
  if (triggers > 0) out.push({ text: c.tag_triggers.replace('{n}', String(triggers)) })
  return out
}

function cardMeta(e: ExpertRowView): string[] {
  const time = timeOf(e)
  const day = time ? fmtDateTime(time).slice(0, 10) : ''
  return [
    c.meta_skills.replace('{n}', String(e.skills.length)),
    day ? c.meta_updated.replace('{date}', day) : c.meta_updated_unknown,
  ]
}

function switchTitle(e: ExpertRowView): string {
  if (togglingId.value !== null) return c.switch_busy_title
  return e.status === 'active' ? c.switch_on_title : c.switch_off_title
}

function openDetail(e: ExpertRowView): void {
  void router.push(`/dev/experts/${e.id}`)
}

function onCardAction(key: string, e: ExpertRowView): void {
  if (key === 'edit') openEdit(e)
}

function onCardMenu(key: string, e: ExpertRowView): void {
  if (key === 'delete') askDelete(e)
}

function onTag(key: string): void {
  keyword.value = key
}

onMounted(() => {
  // 加载失败由 loadErrorCode 驱动错误面板（含 40301 越权直达），无需 toast
  void fetchList()
  void fetchOptions()
})
</script>

<template>
  <div
    class="relative flex flex-1 flex-col overflow-hidden"
    @dragenter.prevent="onDragEnter"
    @dragover.prevent
    @dragleave="onDragLeave"
    @drop.prevent="onDrop"
  >
    <!-- 拖拽安装遮罩（zip 拖入本页任意位置即装，2026-09-17 千问办公参考） -->
    <div
      v-if="dragActive"
      class="pointer-events-none absolute inset-0 z-50 flex items-center justify-center bg-primary-light/80"
    >
      <div class="rounded-card border-2 border-dashed border-primary bg-white px-10 py-8 text-body font-medium text-primary">
        {{ t.list.install_drop_active }}
      </div>
    </div>

    <CatalogShell
      :title="t.list.title"
      :desc="t.list.subtitle"
      :meta="loaded ? meta : undefined"
      :search-placeholder="c.search_placeholder"
      :tabs="tabs"
      :tab-counts="tabCounts"
      :filter-options="filterOptions"
      :filter-label="c.filter_kb_all"
      :sort-options="sortDefs.map((s) => ({ value: s.key, label: s.label }))"
      :loading="loading"
      :loading-text="t.common.loading"
      :error-text="loadErrorCode !== null ? expertErrorText(loadErrorCode) : ''"
      :retry-text="t.common.retry"
      :empty="loaded && filtered.length === 0"
      :empty-text="t.list.empty"
      :total="total"
      v-model:keyword="keyword"
      v-model:tab="tab"
      v-model:filter="filter"
      v-model:sort="sort"
      v-model:view="view"
      v-model:page="page"
      v-model:size="size"
      @retry="fetchList"
    >
      <template #actions>
        <input ref="suiteInput" type="file" accept=".zip" class="hidden" @change="onSuitePicked" />
        <button
          v-if="loadErrorCode === null"
          type="button"
          class="rounded-control border border-line bg-white px-4 py-2 text-[13px] text-ink-secondary transition-colors hover:border-primary hover:text-primary disabled:opacity-60"
          :disabled="installing"
          :title="t.list.install_hint"
          @click="pickSuite"
        >
          {{ installing ? t.list.installing : t.list.install_button }}
        </button>
        <button
          v-if="loadErrorCode === null"
          type="button"
          class="rounded-control bg-primary px-4 py-2 text-[13px] font-medium text-white transition-colors hover:bg-primary-hover"
          @click="openCreate"
        >
          {{ t.list.new_button }}
        </button>
      </template>

      <template #under-bar>
        <!-- 套件格式提示（含拖拽入口说明；改版前是同一条横幅） -->
        <div
          v-if="loadErrorCode === null"
          class="rounded-control bg-sidebar px-3 py-1.5 text-[11px] text-ink-faint"
        >
          {{ t.list.install_hint }}
        </div>
      </template>

      <template #cards>
        <CatalogCard
          v-for="e in paged"
          :key="e.id"
          :name="e.name"
          :sub="e.code"
          :desc="descOf(e)"
          :icon-path="CAT_ICON.expert"
          :icon-class="CAT_ICON_CLASS.expert"
          :tags="cardTags(e)"
          :meta="cardMeta(e)"
          :status="statusText(e.status)"
          :status-tone="statusTone(e.status)"
          :switch-on="e.status === 'active'"
          :switch-disabled="togglingId !== null || deleting"
          :switch-title="switchTitle(e)"
          :actions="[{ key: 'edit', label: c.op_edit }]"
          :menu="[{ key: 'delete', label: c.op_delete_menu, danger: true }]"
          :detail-label="catalogTexts.detail"
          @open="openDetail(e)"
          @toggle="onToggle(e)"
          @action="(k: string) => onCardAction(k, e)"
          @menu="(k: string) => onCardMenu(k, e)"
          @tag="onTag"
        >
          <template #foot>
            <!-- 删除两段式：确认条内联在卡片底部（.cat-confirm），文案与改版前一致 -->
            <div v-if="confirmingId === e.id" class="cat-confirm">
              <span class="flex-1">{{ t.list.delete_confirm_text }}</span>
              <button
                type="button"
                class="rounded-control bg-[#c0342b] px-3 py-1 text-[12px] font-medium text-white disabled:opacity-60"
                :disabled="deleting"
                @click.stop="confirmDelete(e)"
              >
                {{ t.list.delete_confirm_yes }}
              </button>
              <button
                type="button"
                class="rounded-control border border-line bg-white px-3 py-1 text-[12px] text-ink-secondary hover:bg-sidebar"
                :disabled="deleting"
                @click.stop="confirmingId = null"
              >
                {{ t.common.cancel }}
              </button>
            </div>
          </template>
        </CatalogCard>
      </template>

      <template #table>
        <table class="tbl w-full border-collapse text-[13px]">
          <thead>
            <tr class="bg-sidebar text-left text-[12px] text-ink-secondary">
              <th class="px-4 py-2.5 font-medium">{{ t.list.col_name }}</th>
              <th class="w-36 px-4 py-2.5 font-medium">{{ t.list.col_code }}</th>
              <th class="w-20 px-4 py-2.5 font-medium">{{ t.list.col_status }}</th>
              <th class="px-4 py-2.5 font-medium">{{ t.list.col_skills }}</th>
              <th class="w-32 px-4 py-2.5 font-medium">{{ t.list.col_kb }}</th>
              <th class="w-32 px-4 py-2.5 font-medium">{{ t.list.col_model }}</th>
              <th class="w-28 px-4 py-2.5 font-medium">{{ t.list.col_actions }}</th>
            </tr>
          </thead>
          <tbody>
            <template v-for="expert in paged" :key="expert.id">
              <tr class="border-t border-line">
                <td class="px-4 py-2.5">
                  <span class="font-medium text-ink">{{ expert.name }}</span>
                </td>
                <td class="px-4 py-2.5 font-mono text-[12px] text-ink-secondary">{{ expert.code }}</td>
                <td class="px-4 py-2.5">
                  <span
                    class="inline-block rounded-full px-2 py-0.5 text-[11px]"
                    :class="expert.status === 'active' ? 'bg-[#ecfdf3] text-[#027a48]' : 'bg-sidebar text-ink-faint'"
                  >
                    {{ expert.status === 'active' ? t.list.status_active : t.list.status_disabled }}
                  </span>
                </td>
                <td class="max-w-[180px] truncate px-4 py-2.5 text-[12px] text-ink-secondary">
                  {{ expert.skills.length > 0 ? expert.skills.map((s) => s.name).join('、') : t.list.skills_empty }}
                </td>
                <td class="px-4 py-2.5 text-[12px] text-ink-secondary">{{ kbName(expert.kb_base_id) }}</td>
                <td class="px-4 py-2.5 font-mono text-[11px] text-ink-secondary">
                  {{ expert.model_name ?? t.common.platform_default }}
                </td>
                <td class="px-4 py-2.5">
                  <div class="flex items-center gap-1">
                    <button
                      type="button"
                      class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary"
                      @click="openDetail(expert)"
                    >
                      {{ c.op_detail }}
                    </button>
                    <button
                      type="button"
                      class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary"
                      @click="openEdit(expert)"
                    >
                      {{ t.list.op_edit }}
                    </button>
                    <button
                      type="button"
                      class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-[#c0342b]"
                      @click="askDelete(expert)"
                    >
                      {{ t.list.op_delete }}
                    </button>
                  </div>
                </td>
              </tr>
              <!-- 删除二次确认（改版前同款语义，皮肤统一为 .cat-confirm） -->
              <tr v-if="confirmingId === expert.id" class="border-t border-line">
                <td colspan="7" class="px-4 py-2">
                  <div class="cat-confirm">
                    <span class="flex-1">{{ t.list.delete_confirm_text }}</span>
                    <button
                      type="button"
                      class="rounded-control bg-[#c0342b] px-3 py-1 text-[12px] font-medium text-white hover:bg-[#c0342b] disabled:opacity-60"
                      :disabled="deleting"
                      @click="confirmDelete(expert)"
                    >
                      {{ t.list.delete_confirm_yes }}
                    </button>
                    <button
                      type="button"
                      class="rounded-control border border-line bg-white px-3 py-1 text-[12px] text-ink-secondary hover:bg-sidebar"
                      :disabled="deleting"
                      @click="confirmingId = null"
                    >
                      {{ t.common.cancel }}
                    </button>
                  </div>
                </td>
              </tr>
            </template>
          </tbody>
        </table>
      </template>
    </CatalogShell>

    <!-- 新建/编辑抽屉（版式与校验未动） -->
    <ExpertFormDrawer
      v-if="drawerOpen"
      :expert="drawerExpert"
      :detail="drawerDetail()"
      :skill-options="skillOptions"
      :kb-options="kbOptions"
      :model-options="modelOptions"
      @close="drawerOpen = false"
      @saved="onSaved"
    />
  </div>
</template>
