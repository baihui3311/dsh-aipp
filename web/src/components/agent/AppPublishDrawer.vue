<script setup lang="ts">
/**
 * 发布为应用向导抽屉（PRD 5.2；契约 §7.3，挂 agent:manage）。
 * - 表单：智能体（锁定）/上架分类（7 类下拉）/应用显示名（空=同智能体名）/图标（默认分类图标 + emoji 快捷 6 个）/
 *   欢迎语覆盖/预置提示词（动态增删行 ≤4 条、每条 ≤50 字）/数据查询工具（启用推荐 | 停用纯对话应用）/
 *   可见范围（全员 | 指定角色多选）/排序
 * - 按钮：保存草稿（draft）/ 发布（保存+上架，toast「应用已上架，用户刷新目录即可见」）
 * - 该智能体既有应用条目管理：状态徽标 + 编辑（回填表单全量替换）/ 上架 / 下线（二次确认，目录即时消失）
 * - 40001 内联明细（预置超限/非法 role_id/智能体未发布等）；40303/其余错误码 toast
 * 文案全部来自 texts.json（UI 框架层常量）。
 */
import { computed, onMounted, reactive, ref } from 'vue'
import { ApiError, BIZ } from '../../api/http'
import { createApp, listAppCategories, listApps, offlineApp, publishApp, updateApp } from '../../api/agent'
import { listRoles } from '../../api/user'
import { useToast } from '../../composables/useToast'
import texts from './texts.json'
import type { AgentItem, AppCategoryOption, AppItem, AppUpsertIn, RoleOut } from '../../types'

const props = defineProps<{ agent: AgentItem }>()
const emit = defineEmits<{ close: []; saved: [] }>()

const toast = useToast()
const t = texts

// ---------- 下拉选项数据 ----------
const categories = ref<AppCategoryOption[]>([])
const roles = ref<RoleOut[]>([])
const rolesLoading = ref(false)
const rolesError = ref(false)
const entries = ref<AppItem[]>([])

// ---------- 表单态 ----------
interface FormState {
  category_id: number | null
  display_name: string
  icon_choice: string // '' = 默认（分类图标）；否则 emoji 字符
  welcome_prompt: string
  presets: string[]
  tools_enabled: boolean
  chat_input_enabled: boolean
  visibility_mode: 'all' | 'roles'
  role_ids: number[]
  sort: number
}

const form = reactive<FormState>({
  category_id: null,
  display_name: '',
  icon_choice: '',
  welcome_prompt: '',
  presets: [],
  tools_enabled: true,
  chat_input_enabled: true,
  visibility_mode: 'all',
  role_ids: [],
  sort: 1,
})

const fieldError = ref('')
const saving = ref(false)
/** 编辑中的既有条目（null=新建态） */
const editingEntry = ref<AppItem | null>(null)
/** 下线二次确认进行中的条目 id */
const confirmingOfflineId = ref<number | null>(null)
const actingEntryId = ref<number | null>(null)

const emojiOptions = computed(() => t.publish.emoji_options as string[])
/** 通用类-通用智能体条目不提供对话框开关（2026-09-21 拍板：恒显示，表单不渲染该字段） */
const isGeneralAgent = computed(() => props.agent.code === 'general-agent')
const drawerTitle = computed(() => (editingEntry.value ? t.publish.edit_entry_title : t.publish.title))
const agentStatusText = computed(() => {
  const map: Record<string, string> = {
    published: t.page.status_published,
    draft: t.page.status_draft,
    offline: t.page.status_offline,
  }
  return map[props.agent.status] ?? props.agent.status
})

function resetForm(): void {
  editingEntry.value = null
  form.category_id = categories.value[0]?.id ?? null
  form.display_name = ''
  form.icon_choice = ''
  form.welcome_prompt = ''
  form.presets = []
  form.tools_enabled = true
  form.chat_input_enabled = true
  form.visibility_mode = 'all'
  form.role_ids = []
  form.sort = 1
  fieldError.value = ''
}

// ---------- 预置提示词动态行（≤4 条，每条 ≤50 字） ----------
function addPreset(): void {
  if (form.presets.length >= 4) return
  form.presets.push('')
}

function removePreset(idx: number): void {
  form.presets.splice(idx, 1)
}

function toggleRole(id: number): void {
  const idx = form.role_ids.indexOf(id)
  if (idx >= 0) form.role_ids.splice(idx, 1)
  else form.role_ids.push(id)
}

// ---------- 数据加载 ----------
async function loadEntries(): Promise<void> {
  const data = await listApps({ agent_code: props.agent.code, size: 50 })
  entries.value = data.items
}

onMounted(() => {
  listAppCategories()
    .then((d) => {
      categories.value = d.items
      resetForm()
      // 预填：智能体自带分类（若有）
      const own = d.items.find((c) => c.code === props.agent.category_code)
      if (own) form.category_id = own.id
    })
    .catch(() => {})
  rolesLoading.value = true
  listRoles()
    .then((d) => {
      roles.value = d.items
    })
    .catch(() => {
      rolesError.value = true
    })
    .finally(() => {
      rolesLoading.value = false
    })
  loadEntries().catch(() => {})
})

// ---------- 既有条目操作 ----------
function startEdit(entry: AppItem): void {
  confirmingOfflineId.value = null
  editingEntry.value = entry
  form.category_id = entry.category_id
  form.display_name = entry.display_name ?? ''
  form.icon_choice = entry.icon_svg ?? ''
  form.welcome_prompt = entry.welcome_prompt ?? ''
  form.presets = [...entry.preset_prompts]
  form.tools_enabled = entry.tools_enabled
  form.chat_input_enabled = entry.chat_input_enabled !== false
  form.visibility_mode = entry.visibility.mode
  form.role_ids = [...entry.visibility.role_ids]
  form.sort = entry.sort
  fieldError.value = ''
}

async function onPublishEntry(entry: AppItem): Promise<void> {
  if (actingEntryId.value !== null) return
  actingEntryId.value = entry.id
  try {
    await publishApp(entry.id)
    toast.show(t.publish.entry_publish_success, 'success')
    await loadEntries()
    emit('saved')
  } catch (e) {
    showError(e)
  } finally {
    actingEntryId.value = null
  }
}

async function confirmOffline(entry: AppItem): Promise<void> {
  if (actingEntryId.value !== null) return
  actingEntryId.value = entry.id
  try {
    await offlineApp(entry.id)
    confirmingOfflineId.value = null
    toast.show(t.publish.entry_offline_success, 'success')
    await loadEntries()
    emit('saved')
  } catch (e) {
    showError(e)
  } finally {
    actingEntryId.value = null
  }
}

// ---------- 校验与提交 ----------
function validate(): string | null {
  if (form.category_id === null) return t.publish.v_category_required
  const presets = form.presets.map((p) => p.trim()).filter((p) => p !== '')
  if (form.presets.some((p) => p.trim() === '') && form.presets.length > 0) {
    // 空白行提示删除（避免提交后被服务端 40001）
    return t.publish.v_preset_empty
  }
  if (presets.length > 4) return t.publish.v_preset_max_count
  if (presets.some((p) => p.length > 50)) return t.publish.v_preset_max_len
  if (form.visibility_mode === 'roles' && form.role_ids.length === 0) return t.publish.v_roles_required
  return null
}

function buildPayload(): AppUpsertIn {
  return {
    agent_code: props.agent.code,
    category_id: form.category_id as number,
    display_name: form.display_name.trim() === '' ? null : form.display_name.trim(),
    icon_svg: form.icon_choice === '' ? null : form.icon_choice,
    welcome_prompt: form.welcome_prompt.trim() === '' ? null : form.welcome_prompt.trim(),
    preset_prompts: form.presets.map((p) => p.trim()).filter((p) => p !== ''),
    tools_enabled: form.tools_enabled,
    // 通用智能体条目不走条目闸（恒显示），提交固定 true
    chat_input_enabled: isGeneralAgent.value ? true : form.chat_input_enabled,
    visibility:
      form.visibility_mode === 'all'
        ? { mode: 'all', role_ids: [] }
        : { mode: 'roles', role_ids: [...form.role_ids] },
    sort: form.sort,
  }
}

/** 提交：draftOnly=true 保存草稿；false=保存后立即上架 */
async function submit(draftOnly: boolean): Promise<void> {
  const err = validate()
  if (err !== null) {
    fieldError.value = err
    return
  }
  saving.value = true
  fieldError.value = ''
  try {
    let entryId: number
    if (editingEntry.value) {
      await updateApp(editingEntry.value.id, buildPayload())
      entryId = editingEntry.value.id
    } else {
      const created = await createApp(buildPayload())
      entryId = created.id
    }
    if (draftOnly) {
      toast.show(editingEntry.value ? t.publish.update_success : t.publish.create_success, 'success')
    } else {
      await publishApp(entryId)
      toast.show(t.publish.publish_success, 'success')
    }
    await loadEntries()
    emit('saved')
    resetForm()
  } catch (e) {
    if (e instanceof ApiError && e.code === BIZ.BAD_REQUEST) {
      fieldError.value = e.message
    } else {
      showError(e)
    }
  } finally {
    saving.value = false
  }
}

function showError(e: unknown): void {
  const map = t.errors as Record<string, string>
  toast.show(map[String(e instanceof ApiError ? e.code : -1)] ?? t.errors.fallback, 'error')
}

function entryStatusText(status: string): string {
  const map: Record<string, string> = {
    draft: t.publish.entry_status_draft,
    published: t.publish.entry_status_published,
    offline: t.publish.entry_status_offline,
  }
  return map[status] ?? status
}

function entryStatusClass(status: string): string {
  switch (status) {
    case 'published':
      return 'bg-[#ecfdf3] text-[#12805c]'
    case 'offline':
      return 'bg-muted text-ink-faint'
    default:
      return 'bg-[#fffbeb] text-[#b25e09]'
  }
}

function onClose(): void {
  if (saving.value) return
  emit('close')
}
</script>

<template>
  <!-- 遮罩 + 右侧抽屉 -->
  <div class="fixed inset-0 z-40 bg-black/30" @click="onClose"></div>
  <aside class="drawer">
    <!-- 头部 -->
    <div class="flex items-center justify-between border-b border-line px-5 py-4">
      <div class="text-title text-ink">{{ drawerTitle }}</div>
      <button
        type="button"
        class="flex h-8 w-8 items-center justify-center rounded-full text-ink-faint transition-colors hover:bg-sidebar hover:text-ink"
        @click="onClose"
      >
        <svg viewBox="0 0 24 24" class="h-4 w-4" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M18 6 6 18M6 6l12 12" /></svg>
      </button>
    </div>

    <div class="min-h-0 flex-1 overflow-y-auto px-5 py-4">
      <div class="flex flex-col gap-4">
        <!-- 智能体（锁定） -->
        <div class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.publish.field_agent }}</span>
          <div class="flex items-center gap-2 rounded-control border border-line bg-sidebar px-3 py-2 text-body text-ink">
            <span class="flex-1 truncate">{{ agent.name }}</span>
            <span class="text-[11px] text-ink-faint">{{ agentStatusText }}</span>
            <span class="text-[11px] text-ink-faint">{{ t.publish.agent_locked_suffix }}</span>
          </div>
        </div>

        <!-- 上架分类 -->
        <label class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.publish.field_category }}</span>
          <select
            v-model="form.category_id"
            class="rounded-control border border-line bg-white px-3 py-2 text-body text-ink outline-none focus:border-primary"
          >
            <option v-for="c in categories" :key="c.id" :value="c.id">{{ c.name }}</option>
          </select>
        </label>

        <!-- 应用显示名 -->
        <label class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.publish.field_display_name }}</span>
          <input
            v-model="form.display_name"
            type="text"
            maxlength="100"
            :placeholder="t.publish.display_name_placeholder"
            class="rounded-control border border-line px-3 py-2 text-body text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
          />
        </label>

        <!-- 图标（默认分类图标 + emoji 快捷选择） -->
        <div class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.publish.field_icon }}</span>
          <div class="flex flex-wrap items-center gap-2">
            <button
              type="button"
              class="rounded-control border px-3 py-1.5 text-[12px] transition-colors"
              :class="
                form.icon_choice === ''
                  ? 'border-primary bg-primary-light text-primary'
                  : 'border-line text-ink-secondary hover:border-primary hover:text-primary'
              "
              @click="form.icon_choice = ''"
            >
              {{ t.publish.icon_default }}
            </button>
            <span class="text-[11px] text-ink-faint">{{ t.publish.icon_emoji_hint }}</span>
            <button
              v-for="emoji in emojiOptions"
              :key="emoji"
              type="button"
              class="flex h-8 w-8 items-center justify-center rounded-control border text-[16px] transition-colors"
              :class="
                form.icon_choice === emoji
                  ? 'border-primary bg-primary-light'
                  : 'border-line hover:border-primary'
              "
              @click="form.icon_choice = emoji"
            >
              {{ emoji }}
            </button>
          </div>
        </div>

        <!-- 欢迎语覆盖 -->
        <label class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.publish.field_welcome }}</span>
          <input
            v-model="form.welcome_prompt"
            type="text"
            maxlength="500"
            :placeholder="t.publish.welcome_placeholder"
            class="rounded-control border border-line px-3 py-2 text-body text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
          />
        </label>

        <!-- 预置提示词（动态增删行 ≤4） -->
        <div class="flex flex-col gap-1">
          <div class="flex items-center gap-2">
            <span class="text-[12px] font-medium text-ink-secondary">{{ t.publish.field_presets }}</span>
            <span class="text-[11px] text-ink-faint">{{ t.publish.presets_hint }}</span>
          </div>
          <div v-for="(_preset, idx) in form.presets" :key="idx" class="flex items-center gap-2">
            <input
              v-model="form.presets[idx]"
              type="text"
              maxlength="50"
              :placeholder="t.publish.preset_placeholder"
              class="min-w-0 flex-1 rounded-control border border-line px-3 py-1.5 text-[13px] text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
            />
            <button
              type="button"
              class="flex h-7 w-7 shrink-0 items-center justify-center rounded-full text-ink-faint hover:bg-sidebar hover:text-[#c0342b]"
              :title="t.publish.preset_remove_title"
              @click="removePreset(idx)"
            >
              <svg viewBox="0 0 24 24" class="h-3.5 w-3.5" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M18 6 6 18M6 6l12 12" /></svg>
            </button>
          </div>
          <button
            v-if="form.presets.length < 4"
            type="button"
            class="self-start rounded-control border border-dashed border-line px-3 py-1 text-[12px] text-ink-secondary hover:border-primary hover:text-primary"
            @click="addPreset"
          >
            {{ t.publish.btn_add_preset }}
          </button>
        </div>

        <!-- 数据查询工具 -->
        <div class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.publish.field_tools }}</span>
          <div class="flex items-center gap-4">
            <label class="flex cursor-pointer items-center gap-1.5 text-body text-ink">
              <input v-model="form.tools_enabled" type="radio" :value="true" class="accent-primary" />
              {{ t.publish.tools_on }}
            </label>
            <label class="flex cursor-pointer items-center gap-1.5 text-body text-ink">
              <input v-model="form.tools_enabled" type="radio" :value="false" class="accent-primary" />
              {{ t.publish.tools_off }}
            </label>
          </div>
        </div>

        <!-- 对话框显示（037；通用类-通用智能体条目恒显示，不提供该开关） -->
        <div v-if="!isGeneralAgent" class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.publish.field_chat_input }}</span>
          <div class="flex items-center gap-4">
            <label class="flex cursor-pointer items-center gap-1.5 text-body text-ink">
              <input v-model="form.chat_input_enabled" type="radio" :value="true" class="accent-primary" />
              {{ t.publish.chat_input_on }}
            </label>
            <label class="flex cursor-pointer items-center gap-1.5 text-body text-ink">
              <input v-model="form.chat_input_enabled" type="radio" :value="false" class="accent-primary" />
              {{ t.publish.chat_input_off }}
            </label>
          </div>
          <span class="text-[11px] text-ink-faint">{{ t.publish.chat_input_hint }}</span>
        </div>

        <!-- 可见范围（全员 | 指定角色多选） -->
        <div class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.publish.field_visibility }}</span>
          <div class="flex items-center gap-4">
            <label class="flex cursor-pointer items-center gap-1.5 text-body text-ink">
              <input v-model="form.visibility_mode" type="radio" value="all" class="accent-primary" />
              {{ t.publish.visibility_all }}
            </label>
            <label class="flex cursor-pointer items-center gap-1.5 text-body text-ink">
              <input v-model="form.visibility_mode" type="radio" value="roles" class="accent-primary" />
              {{ t.publish.visibility_roles }}
            </label>
          </div>
          <div v-if="form.visibility_mode === 'roles'" class="rounded-control border border-line p-2">
            <div v-if="rolesLoading" class="text-[12px] text-ink-faint">{{ t.publish.roles_loading }}</div>
            <div v-else-if="rolesError" class="text-[12px] text-[#b25e09]">{{ t.publish.roles_error }}</div>
            <div v-else-if="roles.length === 0" class="text-[12px] text-ink-faint">{{ t.publish.roles_empty }}</div>
            <label
              v-for="r in roles"
              v-else
              :key="r.id"
              class="flex cursor-pointer items-center gap-2 px-1 py-1 text-[13px] text-ink hover:bg-sidebar"
            >
              <input
                type="checkbox"
                class="accent-primary"
                :checked="form.role_ids.includes(r.id)"
                @change="toggleRole(r.id)"
              />
              {{ r.name }}（{{ r.code }}）
            </label>
          </div>
        </div>

        <!-- 排序 -->
        <div class="flex items-center gap-2">
          <label class="flex w-28 flex-col gap-1">
            <span class="text-[12px] font-medium text-ink-secondary">{{ t.publish.field_sort }}</span>
            <input
              v-model.number="form.sort"
              type="number"
              min="0"
              max="9999"
              class="rounded-control border border-line px-3 py-2 text-body text-ink outline-none focus:border-primary"
            />
          </label>
          <span class="pt-5 text-[11px] text-ink-faint">{{ t.publish.sort_hint }}</span>
        </div>

        <!-- 校验/服务端 40001 内联明细 -->
        <div v-if="fieldError" class="rounded-control border border-[#f5c2c7] bg-[#fef2f2] px-3 py-2 text-[12px] text-[#c0342b]">
          {{ fieldError }}
        </div>

        <!-- 该智能体既有应用条目（状态 + 编辑/上架/下线） -->
        <div class="border-t border-line pt-3">
          <div class="mb-2 text-[12px] font-medium text-ink-secondary">{{ t.publish.entries_title }}</div>
          <div v-if="entries.length === 0" class="text-[12px] text-ink-faint">{{ t.publish.entries_empty }}</div>
          <div
            v-for="entry in entries"
            :key="entry.id"
            class="mb-2 rounded-control border border-line px-3 py-2"
          >
            <div class="flex items-center gap-2">
              <span class="text-[14px]">{{ entry.icon_svg && !entry.icon_svg.startsWith('<') ? entry.icon_svg : '' }}</span>
              <span class="flex-1 truncate text-[13px] font-medium text-ink">
                {{ entry.display_name ?? agent.name }}
              </span>
              <span class="rounded-full px-2 py-0.5 text-[11px] font-medium" :class="entryStatusClass(entry.publish_status)">
                {{ entryStatusText(entry.publish_status) }}
              </span>
              <span class="text-[11px] text-ink-faint">{{ entry.category_name }}</span>
            </div>
            <div class="mt-1 flex items-center gap-1">
              <span class="flex-1 text-[11px] text-ink-faint">
                {{ entry.visibility.mode === 'all' ? t.publish.visibility_all_label : t.publish.visibility_roles_label }}
              </span>
              <button
                type="button"
                class="rounded-control px-2 py-0.5 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary"
                @click="startEdit(entry)"
              >
                {{ t.publish.btn_entry_edit }}
              </button>
              <button
                v-if="entry.publish_status !== 'published'"
                type="button"
                class="rounded-control px-2 py-0.5 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary disabled:opacity-50"
                :disabled="actingEntryId === entry.id"
                @click="onPublishEntry(entry)"
              >
                {{ t.publish.btn_entry_publish }}
              </button>
              <button
                v-if="entry.publish_status === 'published'"
                type="button"
                class="rounded-control px-2 py-0.5 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-[#c0342b] disabled:opacity-50"
                :disabled="actingEntryId === entry.id"
                @click="confirmingOfflineId = entry.id"
              >
                {{ t.publish.btn_entry_offline }}
              </button>
            </div>
            <!-- 条目下线二次确认 -->
            <div
              v-if="confirmingOfflineId === entry.id"
              class="mt-2 flex items-center gap-3 rounded-control border border-[#f5c2c7] bg-[#fef2f2] px-3 py-2"
            >
              <span class="flex-1 text-[12px] text-[#c0342b]">{{ t.publish.offline_confirm_text }}</span>
              <button
                type="button"
                class="rounded-control bg-[#c0342b] px-3 py-1 text-[12px] font-medium text-white hover:bg-[#c0342b] disabled:opacity-60"
                :disabled="actingEntryId === entry.id"
                @click="confirmOffline(entry)"
              >
                {{ t.publish.offline_confirm_yes }}
              </button>
              <button
                type="button"
                class="rounded-control border border-line bg-white px-3 py-1 text-[12px] text-ink-secondary hover:bg-sidebar"
                @click="confirmingOfflineId = null"
              >
                {{ t.publish.offline_confirm_no }}
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- 底部操作：保存草稿 / 发布 -->
    <div class="flex items-center justify-end gap-2 border-t border-line px-5 py-3">
      <button
        type="button"
        class="rounded-control border border-line bg-white px-4 py-2 text-[13px] text-ink-secondary transition-colors hover:bg-sidebar"
        @click="onClose"
      >
        {{ t.publish.btn_cancel }}
      </button>
      <button
        type="button"
        class="rounded-control border border-line bg-white px-4 py-2 text-[13px] text-ink-secondary transition-colors hover:border-primary hover:text-primary disabled:opacity-60"
        :disabled="saving"
        @click="submit(true)"
      >
        {{ saving ? t.publish.saving : t.publish.btn_save_draft }}
      </button>
      <button
        type="button"
        class="rounded-control bg-primary px-5 py-2 text-[13px] font-medium text-white transition-colors hover:bg-primary-hover disabled:opacity-60"
        :disabled="saving"
        @click="submit(false)"
      >
        {{ saving ? t.publish.saving : t.publish.btn_publish }}
      </button>
    </div>
  </aside>
</template>
