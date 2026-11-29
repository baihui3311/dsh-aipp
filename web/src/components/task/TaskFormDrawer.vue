<script setup lang="ts">
/**
 * 调度任务新建/编辑抽屉（PRD 5.4；契约 §7.4；018 起双类型）。
 * - 任务类型分段（对话任务 / 网页数据采集；创建后不可改，编辑态锁定）：
 *   · chat：选择应用（catalog 可见 published 条目）/ 执行提示词
 *     （≤4000 字 + {{today}}/{{yesterday}}/{{now}} 变量说明随行提示，P1 R6-12）
 *   · collect：目标小程序（本人发布）/ 数据源+视图级联（datasource:read 候选，仅
 *     active 视图；视图选填——不选则仅刷新小程序版本水位不推数据）/ 数据文件名
 *     （小写 .js 白名单，留空 data.js）
 * - 调度三模式分段控件（每 N 小时 1~168 / 每天 HH:mm / 每周几 HH:mm）两类型共用
 * - 下次执行时间预览：客户端即时计算（computeNextRun 为服务端纯函数镜像，真值以服务端回写为准）
 * - 按钮：保存并启用 / 保存草稿（停用态）；40001 内联明细（超上限/视图未启用/权限未开通等）
 * 文案全部来自 texts.json（UI 框架层常量）。
 */
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { ApiError, BIZ } from '../../api/http'
import { createTask, updateTask } from '../../api/task'
import { getDatasourceOptions } from '../../api/datasources'
import { getWebappOptions } from '../../api/webapp'
import { useCatalogStore } from '../../stores/catalog'
import { useToast } from '../../composables/useToast'
import { computeNextRun, isScheduleComplete, taskErrorText } from './taskShared'
import { fmtDateTime } from '../../utils/format'
import texts from './texts.json'
import type {
  DatasourceOption,
  ScheduleType,
  TaskItem,
  TaskSchedule,
  TaskUpsertIn,
  WebAppOption,
} from '../../types'

const props = defineProps<{
  mode: 'create' | 'edit'
  task: TaskItem | null
}>()
const emit = defineEmits<{ close: []; saved: [] }>()

const catalog = useCatalogStore()
const toast = useToast()
const t = texts

interface FormState {
  kind: 'chat' | 'collect'
  name: string
  app_entry_id: number | null
  input_text: string
  webapp_id: number | null
  ds_id: number | null
  view_id: number | null
  collect_file: string
  schedule_type: ScheduleType
  hours: number
  time: string
  weekday: number
}

const form = reactive<FormState>({
  kind: 'chat',
  name: '',
  app_entry_id: null,
  input_text: '',
  webapp_id: null,
  ds_id: null,
  view_id: null,
  collect_file: '',
  schedule_type: 'daily',
  hours: 4,
  time: '08:00',
  weekday: 1,
})

const fieldError = ref('')
const saving = ref(false)
const webappOptions = ref<WebAppOption[]>([])
const dsOptions = ref<DatasourceOption[]>([])

const isEdit = computed(() => props.mode === 'edit')

/** 应用下拉选项（catalog 可见 published 条目：显示名+分类；PRD 5.4） */
const appOptions = computed(() =>
  catalog.categories.flatMap((c) =>
    c.entries.map((e) => ({
      entry_id: e.entry_id,
      label: `${e.name}（${c.name}）`,
    })),
  ),
)

/** 当前数据源下的视图候选（options 仅 active 视图） */
const viewOptions = computed(
  () => dsOptions.value.find((d) => d.id === form.ds_id)?.views ?? [],
)

// 抽屉打开时初始化表单（编辑态回填全量字段）
watch(
  () => props.task,
  (task) => {
    form.kind = task?.kind ?? 'chat'
    form.name = task?.name ?? ''
    form.app_entry_id = task?.app_entry_id ?? null
    form.input_text = task?.input_text ?? ''
    form.webapp_id = task?.webapp_id ?? null
    form.ds_id = null
    form.view_id = task?.view_id ?? null
    form.collect_file = task?.collect_file ?? ''
    form.schedule_type = task?.schedule_type ?? 'daily'
    form.hours = task?.schedule_json.hours ?? 4
    form.time = task?.schedule_json.time ?? '08:00'
    form.weekday = task?.schedule_json.weekday ?? 1
    fieldError.value = ''
  },
  { immediate: true },
)

onMounted(() => {
  void loadOptions()
})

async function loadOptions(): Promise<void> {
  try {
    const [webapps, dss] = await Promise.all([getWebappOptions(), getDatasourceOptions()])
    webappOptions.value = webapps.items
    dsOptions.value = dss.items
    // 编辑态：按 view_id 反查归属数据源；数据源模式（无视图）直接回填 datasource_id
    if (props.task?.view_id != null) {
      const owner = dsOptions.value.find((d) => d.views.some((v) => v.id === props.task?.view_id))
      form.ds_id = owner?.id ?? null
    } else if (props.task?.datasource_id != null) {
      form.ds_id = props.task.datasource_id
    }
  } catch {
    // 候选加载失败不阻塞抽屉：提交时校验会拦空值，内联提示可重开
    fieldError.value = t.drawer.options_load_failed
  }
}

// 数据源切换 → 视图重置（级联；编辑回显时新 ds 仍包含当前视图则保留）
watch(
  () => form.ds_id,
  () => {
    if (
      form.view_id !== null &&
      dsOptions.value.some(
        (d) => d.id === form.ds_id && d.views.some((v) => v.id === form.view_id),
      )
    ) {
      return
    }
    form.view_id = null
  },
)

/** 当前调度参数（三模式分段控件 → schedule_json 结构） */
const currentSchedule = computed<TaskSchedule>(() => {
  if (form.schedule_type === 'interval_hours') return { hours: form.hours }
  if (form.schedule_type === 'daily') return { time: form.time }
  return { time: form.time, weekday: form.weekday }
})

/** 下次执行时间预览（客户端即时计算，D6-14 镜像） */
const nextPreview = computed(() => {
  const next = computeNextRun(form.schedule_type, currentSchedule.value)
  return next === null ? null : fmtDateTime(next.toISOString())
})

const scheduleValid = computed(() => isScheduleComplete(form.schedule_type, currentSchedule.value))

// 数据文件名白名单（与后端 COLLECT_FILE_PATTERN 同形；留空默认 data.js）
const COLLECT_FILE_RE = /^[a-z0-9][a-z0-9._-]{0,89}\.js$/

function validate(): string | null {
  if (form.name.trim().length === 0) return t.drawer.v_name_required
  if (form.kind === 'chat') {
    if (form.app_entry_id === null) return t.drawer.v_app_required
    if (form.input_text.trim().length === 0) return t.drawer.v_input_required
    if (form.input_text.length > 4000) return t.drawer.v_input_max
  } else {
    if (form.webapp_id === null) return t.drawer.v_webapp_required
    const file = form.collect_file.trim().toLowerCase()
    if (file !== '' && !COLLECT_FILE_RE.test(file)) return t.drawer.v_file_invalid
  }
  if (form.schedule_type === 'interval_hours' && !scheduleValid.value) return t.drawer.v_hours_range
  if (form.schedule_type !== 'interval_hours' && !scheduleValid.value) return t.drawer.v_time_required
  return null
}

async function submit(enabled: boolean): Promise<void> {
  const err = validate()
  if (err !== null) {
    fieldError.value = err
    return
  }
  saving.value = true
  fieldError.value = ''
  try {
    const payload: TaskUpsertIn =
      form.kind === 'chat'
        ? {
            name: form.name.trim(),
            kind: 'chat',
            app_entry_id: form.app_entry_id as number,
            input_text: form.input_text.trim(),
            schedule_type: form.schedule_type,
            schedule_json: currentSchedule.value,
            enabled,
          }
        : {
            name: form.name.trim(),
            kind: 'collect',
            webapp_id: form.webapp_id as number,
            view_id: form.view_id,
            // 数据源模式（选数据源不选视图）按数据权限采集；选了视图则二选一互斥清空
            datasource_id: form.view_id === null ? (form.ds_id ?? null) : null,
            collect_file: form.collect_file.trim().toLowerCase() || null,
            schedule_type: form.schedule_type,
            schedule_json: currentSchedule.value,
            enabled,
          }
    if (isEdit.value && props.task) {
      await updateTask(props.task.id, payload)
      toast.show(t.drawer.save_success_updated, 'success')
    } else {
      await createTask(payload)
      toast.show(t.drawer.save_success_created, 'success')
    }
    emit('saved')
    emit('close')
  } catch (e) {
    // 40001 内联明细（超上限/应用已下线/视图未启用/文件名非法等服务端口径）；其余按 code 分支 toast
    if (e instanceof ApiError && e.code === BIZ.BAD_REQUEST) {
      fieldError.value = e.message
    } else {
      toast.show(taskErrorText(e instanceof ApiError ? e.code : -1), 'error')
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
  <!-- 遮罩 + 右侧抽屉 -->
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
        <!-- 任务类型（创建后不可改：编辑态锁定并提示） -->
        <div class="flex flex-col gap-2">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.drawer.field_kind }}</span>
          <div class="flex rounded-control border border-line p-0.5">
            <button
              type="button"
              class="flex-1 rounded-[6px] px-2 py-1.5 text-[12px] transition-colors disabled:cursor-not-allowed disabled:opacity-60"
              :class="form.kind === 'chat' ? 'bg-primary font-medium text-white' : 'text-ink-secondary hover:text-ink'"
              :disabled="isEdit"
              @click="form.kind = 'chat'"
            >
              {{ t.drawer.kind_chat }}
            </button>
            <button
              type="button"
              class="flex-1 rounded-[6px] px-2 py-1.5 text-[12px] transition-colors disabled:cursor-not-allowed disabled:opacity-60"
              :class="form.kind === 'collect' ? 'bg-primary font-medium text-white' : 'text-ink-secondary hover:text-ink'"
              :disabled="isEdit"
              @click="form.kind = 'collect'"
            >
              {{ t.drawer.kind_collect }}
            </button>
          </div>
          <span v-if="isEdit" class="text-[11px] text-ink-faint">{{ t.drawer.kind_immutable_hint }}</span>
          <span v-else-if="form.kind === 'collect'" class="text-[11px] text-ink-faint">{{ t.drawer.kind_collect_hint }}</span>
        </div>

        <!-- 任务名称 -->
        <label class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.drawer.field_name }}</span>
          <input
            v-model="form.name"
            type="text"
            maxlength="100"
            :placeholder="t.drawer.name_placeholder"
            class="rounded-control border border-line px-3 py-2 text-body text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
          />
        </label>

        <!-- 对话任务：选择应用（catalog 可见 published 条目） -->
        <label v-if="form.kind === 'chat'" class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.drawer.field_app }}</span>
          <select
            v-model="form.app_entry_id"
            class="rounded-control border border-line bg-white px-3 py-2 text-body text-ink outline-none focus:border-primary"
          >
            <option :value="null" disabled>{{ t.drawer.app_placeholder }}</option>
            <option v-for="opt in appOptions" :key="opt.entry_id" :value="opt.entry_id">{{ opt.label }}</option>
          </select>
          <span v-if="appOptions.length === 0" class="text-[11px] text-[#b25e09]">{{ t.drawer.app_empty }}</span>
        </label>

        <!-- 对话任务：执行提示词（≤4000 + 变量说明随行提示，P1） -->
        <label v-if="form.kind === 'chat'" class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.drawer.field_input }}</span>
          <textarea
            v-model="form.input_text"
            rows="4"
            maxlength="4000"
            :placeholder="t.drawer.input_placeholder"
            class="resize-y rounded-control border border-line px-3 py-2 text-body leading-[1.6] text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
          ></textarea>
          <span class="text-[11px] text-ink-faint">{{ t.drawer.input_hint }}</span>
        </label>

        <!-- 采集任务：目标小程序（本人发布，created_by 收窄） -->
        <label v-if="form.kind === 'collect'" class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.drawer.field_webapp }}</span>
          <select
            v-model="form.webapp_id"
            class="rounded-control border border-line bg-white px-3 py-2 text-body text-ink outline-none focus:border-primary"
          >
            <option :value="null" disabled>{{ t.drawer.webapp_placeholder }}</option>
            <option v-for="opt in webappOptions" :key="opt.id" :value="opt.id">{{ opt.title }}</option>
          </select>
          <span v-if="webappOptions.length === 0" class="text-[11px] text-[#b25e09]">{{ t.drawer.webapp_empty }}</span>
        </label>

        <!-- 采集任务：数据源 + 视图级联（datasource:read 候选，仅 active 视图） -->
        <template v-if="form.kind === 'collect'">
          <label class="flex flex-col gap-1">
            <span class="text-[12px] font-medium text-ink-secondary">{{ t.drawer.field_datasource }}</span>
            <select
              v-model="form.ds_id"
              class="rounded-control border border-line bg-white px-3 py-2 text-body text-ink outline-none focus:border-primary"
            >
              <option :value="null">{{ t.drawer.ds_placeholder }}</option>
              <option v-for="ds in dsOptions" :key="ds.id" :value="ds.id">{{ ds.name }}</option>
            </select>
          </label>
          <label class="flex flex-col gap-1">
            <span class="text-[12px] font-medium text-ink-secondary">{{ t.drawer.field_view }}</span>
            <select
              v-model="form.view_id"
              class="rounded-control border border-line bg-white px-3 py-2 text-body text-ink outline-none focus:border-primary"
            >
              <option :value="null">{{ t.drawer.view_placeholder }}</option>
              <option v-for="v in viewOptions" :key="v.id" :value="v.id">{{ v.name }}</option>
            </select>
            <span v-if="form.ds_id !== null && viewOptions.length === 0" class="text-[11px] text-[#b25e09]">{{ t.drawer.view_empty }}</span>
            <span v-else class="text-[11px] text-ink-faint">{{ t.drawer.view_optional_hint }}</span>
          </label>

          <!-- 采集任务：数据文件名（白名单，留空 data.js；仅定点采集模式生效） -->
          <label v-if="form.view_id !== null" class="flex flex-col gap-1">
            <span class="text-[12px] font-medium text-ink-secondary">{{ t.drawer.field_file }}</span>
            <input
              v-model="form.collect_file"
              type="text"
              maxlength="100"
              :placeholder="t.drawer.file_placeholder"
              class="rounded-control border border-line px-3 py-2 text-body text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
            />
            <span class="text-[11px] text-ink-faint">{{ t.drawer.file_hint }}</span>
          </label>
        </template>

        <!-- 调度方式（三模式分段控件，两类型共用） -->
        <div class="flex flex-col gap-2">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.drawer.field_schedule }}</span>
          <div class="flex rounded-control border border-line p-0.5">
            <button
              v-for="mode in (['interval_hours', 'daily', 'weekly'] as ScheduleType[])"
              :key="mode"
              type="button"
              class="flex-1 rounded-[6px] px-2 py-1.5 text-[12px] transition-colors"
              :class="form.schedule_type === mode ? 'bg-primary font-medium text-white' : 'text-ink-secondary hover:text-ink'"
              @click="form.schedule_type = mode"
            >
              {{ mode === 'interval_hours' ? t.drawer.mode_interval : mode === 'daily' ? t.drawer.mode_daily : t.drawer.mode_weekly }}
            </button>
          </div>

          <!-- 每 N 小时 -->
          <div v-if="form.schedule_type === 'interval_hours'" class="flex items-center gap-2">
            <input
              v-model.number="form.hours"
              type="number"
              min="1"
              max="168"
              class="w-24 rounded-control border border-line px-3 py-2 text-body text-ink outline-none focus:border-primary"
            />
            <span class="text-[13px] text-ink-secondary">{{ t.drawer.interval_unit }}</span>
          </div>

          <!-- 每天 HH:mm -->
          <div v-else-if="form.schedule_type === 'daily'" class="flex items-center gap-2">
            <span class="text-[13px] text-ink-secondary">{{ t.drawer.time_label }}</span>
            <input
              v-model="form.time"
              type="time"
              class="rounded-control border border-line px-3 py-2 text-body text-ink outline-none focus:border-primary"
            />
          </div>

          <!-- 每周几 HH:mm -->
          <div v-else class="flex items-center gap-2">
            <select
              v-model.number="form.weekday"
              class="rounded-control border border-line bg-white px-3 py-2 text-body text-ink outline-none focus:border-primary"
            >
              <option v-for="(wd, i) in (texts.schedule.weekdays as string[])" :key="i" :value="i + 1">{{ wd }}</option>
            </select>
            <input
              v-model="form.time"
              type="time"
              class="rounded-control border border-line px-3 py-2 text-body text-ink outline-none focus:border-primary"
            />
          </div>

          <!-- 下次执行时间预览（客户端即时计算） -->
          <div class="rounded-control bg-sidebar px-3 py-2 text-[12px] text-ink-secondary">
            <template v-if="nextPreview !== null">{{ t.drawer.next_preview_label }}{{ nextPreview }}</template>
            <template v-else>{{ t.drawer.next_preview_invalid }}</template>
          </div>
        </div>

        <!-- 校验/服务端 40001 内联明细 -->
        <div v-if="fieldError" class="rounded-control border border-[#f5c2c7] bg-[#fef2f2] px-3 py-2 text-[12px] text-[#c0342b]">
          {{ fieldError }}
        </div>
      </div>
    </div>

    <!-- 底部操作：保存并启用 / 保存草稿（停用态） -->
    <div class="flex items-center justify-end gap-2 border-t border-line px-5 py-3">
      <button
        type="button"
        class="rounded-control border border-line bg-white px-4 py-2 text-[13px] text-ink-secondary transition-colors hover:bg-sidebar"
        @click="onClose"
      >
        {{ t.drawer.btn_cancel }}
      </button>
      <button
        type="button"
        class="rounded-control border border-line bg-white px-4 py-2 text-[13px] text-ink-secondary transition-colors hover:border-primary hover:text-primary disabled:opacity-60"
        :disabled="saving"
        @click="submit(false)"
      >
        {{ saving ? t.drawer.saving : t.drawer.btn_save_draft }}
      </button>
      <button
        type="button"
        class="rounded-control bg-primary px-5 py-2 text-[13px] font-medium text-white transition-colors hover:bg-primary-hover disabled:opacity-60"
        :disabled="saving"
        @click="submit(true)"
      >
        {{ saving ? t.drawer.saving : t.drawer.btn_save_enabled }}
      </button>
    </div>
  </aside>
</template>
