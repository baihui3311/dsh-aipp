<script setup lang="ts">
/**
 * 专家新建/编辑抽屉（迭代 10 T22，契约 §7.10；版式同 McpFormDrawer）。
 * - 编辑态 code 只读（创建后锁定，PUT 传异值 40001）
 * - persona 三段/技能多选/知识库选择/模型参数五元组（R10-16）
 * - 编辑态细节字段（persona/system_prompt/model_params）：父页有缓存 detail 则回填，
 *   无则空显=不修改（PUT 缺省语义；契约列表无 detail 端点，与后端 PUT 可选字段口径一致）
 * - 40901 重码 / 40001 服务端校验按 code 内联红字；其余错误码 toast
 */
import { reactive, ref, watch } from 'vue'
import { ApiError, BIZ } from '../../api/http'
import { createExpert, updateExpert } from '../../api/expert'
import { useToast } from '../../composables/useToast'
import type { ExpertItem, ExpertStatus, ExpertUpdateIn, KbBase, SkillItem } from '../../types'
import { expertTexts, expertToastText } from './expertShared'

/** 视图局部行：后端 skills 元素为 {id,code,name} 对象（types/index.ts T17 封盘，按运行时效形状收窄） */
export interface ExpertSkillRef {
  id: number
  code: string
  name: string
}
export type ExpertRowView = Omit<ExpertItem, 'skills'> & { skills: ExpertSkillRef[] }

/** POST/PUT detail 回显缓存形状（契约 §7.10 detail 出参） */
export interface ExpertDetailCache {
  persona: { role: string; tone: string; boundary: string }
  system_prompt: string
  model_params: Record<string, unknown> | null
}

/** 本地提交载荷：code 同值幂等与 status 为后端 PUT 支持字段（types/index.ts T17 封盘未含，本地扩展） */
type ExpertUpdatePayload = ExpertUpdateIn & { code?: string; status?: ExpertStatus }

const props = defineProps<{
  /** 编辑态回填行（null=新建） */
  expert: ExpertRowView | null
  /** 编辑态 detail 缓存（无则细节字段空显=不修改） */
  detail: ExpertDetailCache | null
  /** 技能候选（已启用） */
  skillOptions: SkillItem[]
  /** 知识库候选 */
  kbOptions: KbBase[]
  /** 模型名候选（通道 model_name 去重） */
  modelOptions: string[]
}>()

const emit = defineEmits<{
  close: []
  saved: [detail: ExpertDetailCache & { id: number }]
}>()

const toast = useToast()
const t = expertTexts

const CODE_PATTERN = /^[a-z0-9][a-z0-9-]{1,49}$/

interface FormState {
  code: string
  name: string
  role: string
  tone: string
  boundary: string
  systemPrompt: string
  skillIds: number[]
  kbBaseId: number | null
  modelName: string
  modelParamsText: string
  status: ExpertStatus
}

const form = reactive<FormState>({
  code: '',
  name: '',
  role: '',
  tone: '',
  boundary: '',
  systemPrompt: '',
  skillIds: [],
  kbBaseId: null,
  modelName: '',
  modelParamsText: '',
  status: 'active',
})
const fieldError = ref('')
const saving = ref(false)
const isEdit = ref(false)

// 抽屉打开时初始化表单（编辑态：列表字段回填；detail 缓存有则回填，无则空显=不修改）
watch(
  () => [props.expert, props.detail] as const,
  ([expert, detail]) => {
    isEdit.value = expert !== null
    form.code = expert?.code ?? ''
    form.name = expert?.name ?? ''
    form.skillIds = expert ? expert.skills.map((s) => s.id) : []
    form.kbBaseId = expert?.kb_base_id ?? null
    form.modelName = expert?.model_name ?? ''
    form.status = expert?.status ?? 'active'
    form.role = detail?.persona.role ?? ''
    form.tone = detail?.persona.tone ?? ''
    form.boundary = detail?.persona.boundary ?? ''
    form.systemPrompt = detail?.system_prompt ?? ''
    form.modelParamsText = detail?.model_params ? JSON.stringify(detail.model_params, null, 2) : ''
    fieldError.value = ''
  },
  { immediate: true },
)

function toggleSkill(id: number): void {
  const idx = form.skillIds.indexOf(id)
  if (idx >= 0) {
    form.skillIds.splice(idx, 1)
  } else {
    form.skillIds.push(id)
  }
}

/** 前端预校验（首条错误文案或 null） */
function validate(): string | null {
  if (!isEdit.value) {
    if (form.code.trim() === '') return t.drawer.v_code_required
    if (!CODE_PATTERN.test(form.code.trim())) return t.drawer.v_code_pattern
  }
  if (form.name.trim() === '') return t.drawer.v_name_required
  if (!isEdit.value || form.role.trim() !== '' || form.tone.trim() !== '' || form.boundary.trim() !== '') {
    // 新建必填；编辑态任一非空则三段必填（空显=不修改）
    if (form.role.trim() === '' || form.tone.trim() === '' || form.boundary.trim() === '') {
      return t.drawer.v_persona_required
    }
  }
  if (!isEdit.value && form.systemPrompt.trim() === '') return t.drawer.v_system_prompt_required
  if (form.modelParamsText.trim() !== '') {
    try {
      const parsed: unknown = JSON.parse(form.modelParamsText)
      if (typeof parsed !== 'object' || parsed === null || Array.isArray(parsed)) {
        return t.drawer.v_model_params_json
      }
    } catch {
      return t.drawer.v_model_params_json
    }
  }
  return null
}

function buildPersona(): { role: string; tone: string; boundary: string } | undefined {
  if (form.role.trim() === '' && form.tone.trim() === '' && form.boundary.trim() === '') {
    return undefined // 空显=不修改（编辑态）；新建态已被 validate 拦截
  }
  return { role: form.role.trim(), tone: form.tone.trim(), boundary: form.boundary.trim() }
}

function buildModelParams(): Record<string, unknown> | undefined {
  if (form.modelParamsText.trim() === '') return undefined
  return JSON.parse(form.modelParamsText) as Record<string, unknown>
}

async function submit(): Promise<void> {
  const err = validate()
  if (err !== null) {
    fieldError.value = err
    return
  }
  saving.value = true
  fieldError.value = ''
  try {
    if (isEdit.value && props.expert) {
      const payload: ExpertUpdatePayload = {
        name: form.name.trim(),
        code: props.expert.code, // 同值提交=无操作字段（幂等容忍，镜像 backend）
        skill_ids: [...form.skillIds],
        kb_base_id: form.kbBaseId,
        model_name: form.modelName.trim() === '' ? null : form.modelName.trim(),
        status: form.status,
      }
      const persona = buildPersona()
      if (persona) payload.persona = persona
      if (form.systemPrompt.trim() !== '') payload.system_prompt = form.systemPrompt
      const params = buildModelParams()
      if (params) payload.model_params = params
      const saved = (await updateExpert(props.expert.id, payload)) as unknown as ExpertDetailCache & {
        id: number
      }
      toast.show(t.drawer.update_success, 'success')
      emit('saved', saved)
    } else {
      const saved = (await createExpert({
        code: form.code.trim(),
        name: form.name.trim(),
        persona: buildPersona() ?? { role: '', tone: '', boundary: '' },
        system_prompt: form.systemPrompt,
        skill_ids: [...form.skillIds],
        kb_base_id: form.kbBaseId,
        model_name: form.modelName.trim() === '' ? null : form.modelName.trim(),
        model_params: buildModelParams() ?? null,
      })) as unknown as ExpertDetailCache & { id: number }
      toast.show(t.drawer.create_success, 'success')
      emit('saved', saved)
    }
    emit('close')
  } catch (e) {
    // 40901 重码 / 40001 服务端校验：内联红字（按 code 分支）；其余错误码 toast
    if (e instanceof ApiError && (e.code === BIZ.CONFLICT_UNIQUE || e.code === BIZ.BAD_REQUEST)) {
      fieldError.value = e.code === BIZ.CONFLICT_UNIQUE ? expertTexts.errors['40901'] : e.message
    } else {
      toast.show(expertToastText(e), 'error')
    }
  } finally {
    saving.value = false
  }
}

function onClose(): void {
  if (saving.value) return
  emit('close')
}
</script>

<template>
  <!-- 遮罩 + 右侧抽屉（同 McpFormDrawer 版式） -->
  <div class="fixed inset-0 z-40 bg-black/30" @click="onClose"></div>
  <aside class="drawer">
    <!-- 头部 -->
    <div class="flex items-center justify-between border-b border-line px-5 py-4">
      <div class="text-title text-ink">{{ isEdit ? t.drawer.title_edit : t.drawer.title_create }}</div>
      <button
        type="button"
        class="flex h-8 w-8 items-center justify-center rounded-full text-ink-faint transition-colors hover:bg-sidebar hover:text-ink"
        @click="onClose"
      >
        <svg viewBox="0 0 24 24" class="h-4 w-4" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M18 6 6 18M6 6l12 12" /></svg>
      </button>
    </div>

    <!-- 表单体 -->
    <div class="min-h-0 flex-1 overflow-y-auto px-5 py-4">
      <div class="flex flex-col gap-4">
        <!-- 编码（编辑态只读） -->
        <label class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.drawer.field_code }}</span>
          <input
            v-model="form.code"
            type="text"
            maxlength="50"
            :disabled="isEdit"
            class="rounded-control border border-line px-3 py-2 font-mono text-body text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20 disabled:bg-sidebar disabled:text-ink-faint"
          />
          <span class="text-[11px] text-ink-faint">{{ t.drawer.code_hint }}</span>
        </label>

        <label class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.drawer.field_name }}</span>
          <input
            v-model="form.name"
            type="text"
            maxlength="100"
            class="rounded-control border border-line px-3 py-2 text-body text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
          />
        </label>

        <!-- 人设卡三段 -->
        <div class="flex flex-col gap-2 rounded-control border border-line px-3 py-3">
          <div class="text-[12px] font-medium text-ink-secondary">{{ t.drawer.section_persona }}</div>
          <label class="flex flex-col gap-1">
            <span class="text-[11px] text-ink-faint">{{ t.drawer.field_role }}</span>
            <textarea
              v-model="form.role"
              rows="2"
              maxlength="2000"
              class="rounded-control border border-line px-3 py-2 text-body text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
            ></textarea>
          </label>
          <label class="flex flex-col gap-1">
            <span class="text-[11px] text-ink-faint">{{ t.drawer.field_tone }}</span>
            <textarea
              v-model="form.tone"
              rows="2"
              maxlength="2000"
              class="rounded-control border border-line px-3 py-2 text-body text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
            ></textarea>
          </label>
          <label class="flex flex-col gap-1">
            <span class="text-[11px] text-ink-faint">{{ t.drawer.field_boundary }}</span>
            <textarea
              v-model="form.boundary"
              rows="2"
              maxlength="2000"
              class="rounded-control border border-line px-3 py-2 text-body text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
            ></textarea>
          </label>
        </div>

        <label class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.drawer.field_system_prompt }}</span>
          <textarea
            v-model="form.systemPrompt"
            rows="3"
            class="rounded-control border border-line px-3 py-2 text-body text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
          ></textarea>
        </label>

        <!-- 技能多选 -->
        <div class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.drawer.field_skills }}</span>
          <div class="max-h-40 overflow-y-auto rounded-control border border-line px-3 py-2">
            <div v-if="skillOptions.length === 0" class="py-2 text-[12px] text-ink-faint">
              {{ t.drawer.skills_empty }}
            </div>
            <label
              v-for="skill in skillOptions"
              :key="skill.id"
              class="flex cursor-pointer items-center gap-2 py-1 text-[13px] text-ink"
            >
              <input
                type="checkbox"
                class="h-3.5 w-3.5 accent-primary"
                :checked="form.skillIds.includes(skill.id)"
                @change="toggleSkill(skill.id)"
              />
              <span>{{ skill.name }}</span>
              <span class="font-mono text-[11px] text-ink-faint">{{ skill.code }}</span>
            </label>
          </div>
          <span class="text-[11px] text-ink-faint">{{ t.drawer.skills_hint }}</span>
        </div>

        <!-- 知识库选择 -->
        <label class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.drawer.field_kb }}</span>
          <select
            v-model="form.kbBaseId"
            class="rounded-control border border-line px-3 py-2 text-body text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
          >
            <option :value="null">{{ t.drawer.kb_none }}</option>
            <option v-for="kb in kbOptions" :key="kb.id" :value="kb.id">{{ kb.name }}</option>
          </select>
        </label>

        <!-- 默认模型（通道 model_name 候选，允许自由输入） -->
        <label class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.drawer.field_model }}</span>
          <input
            v-model="form.modelName"
            type="text"
            maxlength="100"
            list="expert-model-options"
            class="rounded-control border border-line px-3 py-2 font-mono text-body text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
          />
          <datalist id="expert-model-options">
            <option v-for="m in modelOptions" :key="m" :value="m"></option>
          </datalist>
          <span class="text-[11px] text-ink-faint">{{ t.drawer.model_hint }}</span>
        </label>

        <!-- 模型参数 JSON -->
        <label class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.drawer.field_model_params }}</span>
          <textarea
            v-model="form.modelParamsText"
            rows="2"
            :placeholder="t.drawer.model_params_placeholder"
            class="rounded-control border border-line px-3 py-2 font-mono text-[12px] text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
          ></textarea>
        </label>

        <!-- 状态（仅编辑态） -->
        <label v-if="isEdit" class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.drawer.field_status }}</span>
          <select
            v-model="form.status"
            class="rounded-control border border-line px-3 py-2 text-body text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
          >
            <option value="active">{{ t.drawer.status_active }}</option>
            <option value="disabled">{{ t.drawer.status_disabled }}</option>
          </select>
        </label>

        <!-- 内联错误（首条；40901/40001 按 code 分支） -->
        <div v-if="fieldError" class="text-[12px] text-[#c0342b]">{{ fieldError }}</div>
      </div>
    </div>

    <!-- 底部操作 -->
    <div class="flex items-center justify-end gap-2 border-t border-line px-5 py-3">
      <button
        type="button"
        class="rounded-control border border-line bg-white px-4 py-2 text-[13px] text-ink-secondary transition-colors hover:bg-sidebar"
        :disabled="saving"
        @click="onClose"
      >
        {{ t.common.cancel }}
      </button>
      <button
        type="button"
        class="rounded-control bg-primary px-4 py-2 text-[13px] font-medium text-white transition-colors hover:bg-primary-hover disabled:opacity-60"
        :disabled="saving"
        @click="submit"
      >
        {{ saving ? t.common.saving : t.common.save }}
      </button>
    </div>
  </aside>
</template>
