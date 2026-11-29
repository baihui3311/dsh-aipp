<script setup lang="ts">
/**
 * SQL 模板注册/编辑抽屉（迭代 4 PRD 5.3；契约 7.5）。
 * - 基本信息：code（^[a-z0-9-]{2,64}$，保存后不可改）/ 中文名 / 用途说明（≤200 字，作为工具描述下发智能体）
 * - SQL 文本：多行编辑（等宽字体），占位符 @参数名；保存时服务端注册五道关校验，失败 40001 内联明细
 * - 参数声明表：逐行 参数名 / 类型（string/int/decimal/date/datetime）/ 必填 / 校验表达式（可选）/ 示例值
 * - 测试按钮：仅编辑态可用（先保存后测试，同迭代 3 抽屉测试先例）；按声明动态生成参数表单，
 *   走同一管线护栏（≤100 行/15s/限流），结果预览表格 + 截断黄条；参数校验失败 40001 内联
 * 文案全部来自 texts.json（UI 框架层常量，JSON 豁免硬编码扫描同 mock 数据口径）。
 */
import { computed, reactive, ref, watch } from 'vue'
import { ApiError, BIZ } from '../../api/http'
import { dsErrorText, useDatasourceStore } from '../../stores/datasource'
import { useToast } from '../../composables/useToast'
import texts from './texts.json'
import type { DsPreviewRow, TemplateParamDecl, TemplateParamType, TemplateTestOut } from '../../types'

const store = useDatasourceStore()
const toast = useToast()
const t = texts

interface ParamRow {
  name: string
  type: TemplateParamType
  required: boolean
  pattern: string
  example: string
}

interface FormState {
  code: string
  name: string
  description: string
  sql_text: string
  params: ParamRow[]
}

const form = reactive<FormState>({ code: '', name: '', description: '', sql_text: '', params: [] })
const fieldError = ref('')
const saving = ref(false)

/** 测试态 */
const testValues = ref<Record<string, string>>({})
const testRunning = ref(false)
const testError = ref('')
const testResult = ref<TemplateTestOut | null>(null)

const isEdit = computed(() => store.tplDrawerMode === 'edit')

const CODE_RE = /^[a-z0-9-]{2,64}$/
const PARAM_NAME_RE = /^[A-Za-z_]\w{0,63}$/
const PARAM_TYPES: readonly TemplateParamType[] = ['string', 'int', 'decimal', 'date', 'datetime']

/** ISO 8601 日期时间识别（测试结果 datetime 转本地时区，与预览/表格卡同口径） */
const ISO_DT_RE = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?(\.\d+)?(Z|[+-]\d{2}:?\d{2})?$/

// 抽屉打开时初始化表单（编辑态回填；code 保存后禁改）
watch(
  () => store.tplDrawerOpen,
  (open) => {
    if (!open) return
    const e = store.tplEditing
    form.code = e?.code ?? ''
    form.name = e?.name ?? ''
    form.description = e?.description ?? ''
    form.sql_text = e?.sql_text ?? ''
    form.params = (e?.params ?? []).map((p) => ({
      name: p.name,
      type: p.type,
      required: p.required,
      pattern: p.pattern ?? '',
      example: p.example ?? '',
    }))
    fieldError.value = ''
    testValues.value = {}
    testError.value = ''
    testResult.value = null
  },
  { immediate: true },
)

function typeLabel(type: TemplateParamType): string {
  const map: Record<TemplateParamType, string> = {
    string: t.templates.type_string,
    int: t.templates.type_int,
    decimal: t.templates.type_decimal,
    date: t.templates.type_date,
    datetime: t.templates.type_datetime,
  }
  return map[type]
}

function addParam(): void {
  form.params.push({ name: '', type: 'string', required: true, pattern: '', example: '' })
}

function removeParam(idx: number): void {
  form.params.splice(idx, 1)
}

/** 保存前前端必填校验，返回首条错误文案或 null */
function validate(): string | null {
  if (!isEdit.value) {
    if (form.code.trim().length === 0) return t.templates.v_code_required
    if (!CODE_RE.test(form.code.trim())) return t.templates.v_code_pattern
  }
  if (form.name.trim().length === 0) return t.templates.v_name_required
  if (form.description.length > 200) return t.templates.v_description_max
  if (form.sql_text.trim().length === 0) return t.templates.v_sql_required
  const names = new Set<string>()
  for (const p of form.params) {
    const name = p.name.trim()
    if (!PARAM_NAME_RE.test(name)) return t.templates.v_param_name_pattern
    if (names.has(name)) return t.templates.v_param_name_dup
    names.add(name)
  }
  return null
}

function buildParams(): TemplateParamDecl[] {
  return form.params.map((p) => ({
    name: p.name.trim(),
    type: p.type,
    required: p.required,
    pattern: p.pattern.trim() === '' ? null : p.pattern.trim(),
    example: p.example.trim() === '' ? null : p.example.trim(),
  }))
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
    if (isEdit.value && store.tplEditing) {
      await store.saveTplEdit(store.tplEditing.id, {
        name: form.name.trim(),
        description: form.description.trim(),
        sql_text: form.sql_text,
        params: buildParams(),
      })
      toast.show(t.templates.save_success_updated, 'success')
    } else {
      await store.saveTplCreate({
        code: form.code.trim(),
        name: form.name.trim(),
        description: form.description.trim(),
        sql_text: form.sql_text,
        params: buildParams(),
      })
      toast.show(t.templates.save_success_created, 'success')
    }
    store.closeTplDrawer()
  } catch (e) {
    // 40001 内联明细（注册五道关服务端口径：未注册视图/未声明参数/语法错误等）；其余按 code 分支 toast
    if (e instanceof ApiError && e.code === BIZ.BAD_REQUEST) {
      fieldError.value = e.message
    } else {
      toast.show(dsErrorText(e instanceof ApiError ? e.code : -1), 'error')
    }
  } finally {
    saving.value = false
  }
}

// ---------- 测试执行（仅编辑态；动态参数表单按声明生成） ----------

/** 测试参数输入值 → 接口载荷（int/decimal 可解析则转 number，否则原样上送由服务端 40001 强校验） */
function buildTestParams(): Record<string, unknown> {
  const params: Record<string, unknown> = {}
  for (const decl of store.tplEditing?.params ?? []) {
    const raw = (testValues.value[decl.name] ?? '').trim()
    if (raw === '') {
      if (decl.required) params[decl.name] = raw // 必填缺失上送空串，服务端 40001 明细演示
      continue
    }
    if (decl.type === 'int' || decl.type === 'decimal') {
      const n = Number(raw)
      params[decl.name] = Number.isFinite(n) && raw !== '' ? n : raw
    } else {
      params[decl.name] = raw
    }
  }
  return params
}

async function runTest(): Promise<void> {
  if (!store.tplEditing || testRunning.value) return
  testRunning.value = true
  testError.value = ''
  testResult.value = null
  try {
    testResult.value = await store.testTemplate(store.tplEditing.id, buildTestParams())
  } catch (e) {
    // 40001 参数类型/必填明细内联；42901 限流/50401 熔断按 code 分支文案内联（PRD 5.5 枚举）
    testError.value =
      e instanceof ApiError && e.code === BIZ.BAD_REQUEST
        ? e.message
        : dsErrorText(e instanceof ApiError ? e.code : -1)
  } finally {
    testRunning.value = false
  }
}

function cellText(v: string | number | boolean | null): string {
  if (v === null) return ''
  if (typeof v === 'string' && ISO_DT_RE.test(v)) {
    const ts = new Date(v).getTime()
    if (!Number.isNaN(ts)) return new Date(ts).toLocaleString()
  }
  return String(v)
}

function onClose(): void {
  if (saving.value) return
  store.closeTplDrawer()
}
</script>

<template>
  <!-- 遮罩 + 右侧抽屉 -->
  <div class="fixed inset-0 z-40 bg-black/30" @click="onClose"></div>
  <aside class="drawer drawer--wide">
    <!-- 头部 -->
    <div class="flex items-center justify-between border-b border-line px-5 py-4">
      <div class="text-title text-ink">
        {{ isEdit ? t.templates.drawer_title_edit : t.templates.drawer_title_create }}
      </div>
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
        <!-- 编码（保存后不可改） -->
        <label class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.templates.field_code }}</span>
          <input
            v-model="form.code"
            type="text"
            maxlength="64"
            :disabled="isEdit"
            class="rounded-control border border-line px-3 py-2 font-mono text-body text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20 disabled:bg-sidebar disabled:text-ink-faint"
          />
          <span class="text-[11px] text-ink-faint">{{ t.templates.code_hint }}</span>
        </label>

        <!-- 中文名 -->
        <label class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.templates.field_name }}</span>
          <input
            v-model="form.name"
            type="text"
            maxlength="128"
            :placeholder="t.templates.name_placeholder"
            class="rounded-control border border-line px-3 py-2 text-body text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
          />
        </label>

        <!-- 用途说明（作为工具描述下发智能体） -->
        <label class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.templates.field_description }}</span>
          <textarea
            v-model="form.description"
            rows="2"
            maxlength="200"
            :placeholder="t.templates.description_placeholder"
            class="resize-none rounded-control border border-line px-3 py-2 text-body text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
          ></textarea>
        </label>

        <!-- SQL 文本（等宽字体多行编辑） -->
        <label class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.templates.field_sql }}</span>
          <textarea
            v-model="form.sql_text"
            rows="5"
            spellcheck="false"
            :placeholder="t.templates.sql_placeholder"
            class="resize-y rounded-control border border-line px-3 py-2 font-mono text-[12.5px] leading-[1.6] text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
          ></textarea>
        </label>

        <!-- 参数声明表 -->
        <div class="flex flex-col gap-2">
          <div class="flex items-center">
            <span class="text-[12px] font-medium text-ink-secondary">{{ t.templates.field_params }}</span>
            <div class="flex-1"></div>
            <button
              type="button"
              class="rounded-control border border-line bg-white px-2.5 py-1 text-[12px] text-ink-secondary transition-colors hover:border-primary hover:text-primary"
              @click="addParam"
            >
              {{ t.templates.btn_add_param }}
            </button>
          </div>
          <div v-if="form.params.length === 0" class="rounded-control bg-sidebar px-3 py-2 text-[12px] text-ink-faint">
            {{ t.templates.params_empty }}
          </div>
          <div v-else class="overflow-x-auto rounded-control border border-line">
            <table class="w-full border-collapse text-[12px]">
              <thead>
                <tr class="bg-sidebar text-left text-ink-faint">
                  <th class="px-2 py-1.5 font-medium">{{ t.templates.param_col_name }}</th>
                  <th class="px-2 py-1.5 font-medium">{{ t.templates.param_col_type }}</th>
                  <th class="px-2 py-1.5 font-medium">{{ t.templates.param_col_required }}</th>
                  <th class="px-2 py-1.5 font-medium">{{ t.templates.param_col_pattern }}</th>
                  <th class="px-2 py-1.5 font-medium">{{ t.templates.param_col_example }}</th>
                  <th class="px-2 py-1.5 font-medium">{{ t.templates.param_col_actions }}</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="(p, idx) in form.params" :key="idx" class="border-t border-line">
                  <td class="px-2 py-1.5">
                    <input
                      v-model="p.name"
                      type="text"
                      maxlength="64"
                      class="w-28 rounded-control border border-line px-2 py-1 font-mono outline-none focus:border-primary"
                    />
                  </td>
                  <td class="px-2 py-1.5">
                    <select
                      v-model="p.type"
                      class="rounded-control border border-line bg-white px-1.5 py-1 outline-none focus:border-primary"
                    >
                      <option v-for="pt in PARAM_TYPES" :key="pt" :value="pt">{{ typeLabel(pt) }}</option>
                    </select>
                  </td>
                  <td class="px-2 py-1.5 text-center">
                    <input v-model="p.required" type="checkbox" class="accent-primary" />
                  </td>
                  <td class="px-2 py-1.5">
                    <input
                      v-model="p.pattern"
                      type="text"
                      maxlength="200"
                      :disabled="p.type !== 'string'"
                      class="w-32 rounded-control border border-line px-2 py-1 font-mono outline-none focus:border-primary disabled:bg-sidebar disabled:text-ink-faint"
                    />
                  </td>
                  <td class="px-2 py-1.5">
                    <input
                      v-model="p.example"
                      type="text"
                      maxlength="100"
                      class="w-24 rounded-control border border-line px-2 py-1 outline-none focus:border-primary"
                    />
                  </td>
                  <td class="px-2 py-1.5">
                    <button
                      type="button"
                      class="rounded-control px-1.5 py-1 text-ink-faint transition-colors hover:text-[#c0342b]"
                      :title="t.templates.param_remove_title"
                      @click="removeParam(idx)"
                    >
                      <svg viewBox="0 0 24 24" class="h-3.5 w-3.5" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M18 6 6 18M6 6l12 12" /></svg>
                    </button>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>

        <!-- 校验/服务端 40001 内联明细（注册五道关） -->
        <div v-if="fieldError" class="rounded-control border border-[#f5c2c7] bg-[#fef2f2] px-3 py-2 text-[12px] text-[#c0342b]">
          {{ fieldError }}
        </div>

        <!-- 测试执行（仅编辑态：先保存后测试，同迭代 3 抽屉测试先例） -->
        <div v-if="isEdit && store.tplEditing" class="flex flex-col gap-2 rounded-control bg-sidebar px-3 py-3">
          <div class="flex items-center gap-3">
            <button
              type="button"
              class="rounded-control border border-line bg-white px-3 py-1.5 text-[12px] text-ink-secondary transition-colors hover:border-primary hover:text-primary disabled:opacity-50"
              :disabled="testRunning"
              @click="runTest"
            >
              {{ testRunning ? t.templates.test_running : t.templates.btn_test }}
            </button>
            <span v-if="testResult" class="text-[12px] text-ink-faint">
              {{ t.templates.test_result_rows }}{{ testResult.row_count }}{{ t.templates.test_result_rows_unit
              }}{{ t.templates.test_result_latency }}{{ testResult.latency_ms }}{{ t.templates.test_latency_unit }}
            </span>
          </div>

          <!-- 动态参数表单（按声明生成，示例值为占位提示） -->
          <div v-if="store.tplEditing.params.length > 0" class="flex flex-col gap-1.5">
            <div class="text-[11px] text-ink-faint">{{ t.templates.test_params_title }}</div>
            <label
              v-for="decl in store.tplEditing.params"
              :key="decl.name"
              class="flex items-center gap-2 text-[12px]"
            >
              <span class="w-28 shrink-0 truncate font-mono text-ink-secondary" :title="typeLabel(decl.type)">
                {{ decl.name }}{{ decl.required ? ' *' : '' }}
              </span>
              <input
                v-model="testValues[decl.name]"
                type="text"
                :placeholder="decl.example ?? typeLabel(decl.type)"
                class="min-w-0 flex-1 rounded-control border border-line bg-white px-2 py-1 font-mono outline-none focus:border-primary"
              />
            </label>
          </div>

          <!-- 测试错误（40001 参数明细 / 42901 / 50401 按 code 分支） -->
          <div v-if="testError" class="rounded-control border border-[#f5c2c7] bg-[#fef2f2] px-3 py-2 text-[12px] text-[#c0342b]">
            {{ testError }}
          </div>

          <!-- 测试结果预览（≤100 行护栏 + 截断黄条） -->
          <template v-if="testResult">
            <div v-if="testResult.truncated" class="rounded-control border border-[#fde68a] bg-[#fffbeb] px-3 py-1.5 text-[12px] text-[#b25e09]">
              {{ t.templates.test_truncated_tip }}
            </div>
            <div v-if="testResult.rows.length === 0" class="py-4 text-center text-[12px] text-ink-faint">
              {{ t.templates.test_empty_rows }}
            </div>
            <div v-else class="max-h-[240px] overflow-auto rounded-control border border-line bg-white">
              <table class="w-full border-collapse text-[12px]">
                <thead class="sticky top-0 bg-white">
                  <tr class="border-b border-line text-left">
                    <th
                      v-for="col in testResult.columns"
                      :key="col.name"
                      class="whitespace-nowrap px-2 py-1.5 font-medium text-ink"
                      :title="col.data_type"
                    >
                      {{ col.name }}
                    </th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="(row, ri) in testResult.rows" :key="ri" class="border-b border-line/60">
                    <td
                      v-for="(cell, ci) in (row as DsPreviewRow)"
                      :key="ci"
                      class="max-w-[180px] truncate whitespace-nowrap px-2 py-1.5"
                      :class="cell === null ? 'text-ink-faint' : 'text-ink'"
                    >
                      {{ cell === null ? t.preview.null_text : cellText(cell) }}
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </template>
        </div>
        <div v-else class="text-[11px] text-ink-faint">{{ t.templates.test_hint_create }}</div>
      </div>
    </div>

    <!-- 底部操作 -->
    <div class="flex items-center justify-end gap-2 border-t border-line px-5 py-3">
      <button
        type="button"
        class="rounded-control border border-line bg-white px-4 py-2 text-[13px] text-ink-secondary transition-colors hover:bg-sidebar"
        @click="onClose"
      >
        {{ t.templates.btn_cancel }}
      </button>
      <button
        type="button"
        class="rounded-control bg-primary px-5 py-2 text-[13px] font-medium text-white transition-colors hover:bg-primary-hover disabled:opacity-60"
        :disabled="saving"
        @click="submit"
      >
        {{ saving ? t.templates.saving : t.templates.btn_save }}
      </button>
    </div>
  </aside>
</template>
