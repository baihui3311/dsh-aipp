<script setup lang="ts">
/**
 * 用户「数据范围」Tab 面板（迭代 10 T18，PRD §7.1b / 契约 §7.3，挂 scope:manage）：
 * 按 DS 分行展示绑定摘要（如「erp-main：仓库×3」）+ 行内编辑/解绑 + 新增绑定行
 * （DS 选择 → 类型 stock/dept → 范围值多选，候选经 scope-options 接口按型加载）。
 * 覆盖式绑定（同 ds+type 唯一）；解绑即恢复不过滤（D10-4）。40001 值集非法明细直显服务端 message。
 */
import { computed, onMounted, ref } from 'vue'
import { ApiError } from '../../api/http'
import { listDatasources } from '../../api/datasources'
import {
  bindUserDataScope,
  listScopeOptions,
  listUserDataScopes,
  unbindUserDataScope,
} from '../../api/scope'
import { useToast } from '../../composables/useToast'
import type {
  AdminUserOut,
  DataScopeBinding,
  DatasourceItem,
  ScopeOption,
  ScopeType,
  ScopeValue,
} from '../../types'
import { orgErrorText, orgTexts, orgToastText } from './orgShared'

const t = orgTexts.scope
const tc = orgTexts.common
const toast = useToast()

const props = defineProps<{
  user: AdminUserOut
}>()

const bindings = ref<DataScopeBinding[]>([])
const loading = ref(false)
const errorCode = ref<number | null>(null)
const datasources = ref<DatasourceItem[]>([])
const dsFailed = ref(false)
/** 展示用值→标签映射（key=`${type}:${value}`；dept 标签经 scope-options?type=dept 拉取） */
const labelMap = ref<Record<string, string>>({})

interface EditState {
  key: number | 'new'
  datasource_id: number | null
  scope_type: ScopeType
  values: ScopeValue[]
}

const editing = ref<EditState | null>(null)
const options = ref<ScopeOption[]>([])
const optionsLoading = ref(false)
const saving = ref(false)
const unbindConfirmId = ref<number | null>(null)

function typeLabel(type: ScopeType): string {
  return type === 'stock' ? t.type_stock : t.type_dept
}

function valueLabel(type: ScopeType, v: ScopeValue): string {
  return labelMap.value[`${type}:${String(v)}`] ?? String(v)
}

function summaryOf(b: DataScopeBinding): string {
  return `${b.datasource_code}${t.summary_sep}${typeLabel(b.scope_type)}${t.summary_count_prefix}${b.scope_values.length}`
}

async function loadBindings(): Promise<void> {
  loading.value = true
  errorCode.value = null
  try {
    bindings.value = await listUserDataScopes(props.user.id)
    // dept 型绑定的标签映射（候选与 DS 无关，任取一个已加载 DS 拉一次）
    const needDept = bindings.value.some((b) => b.scope_type === 'dept')
    const anyDs = datasources.value[0]
    if (needDept && anyDs) {
      try {
        const out = await listScopeOptions(anyDs.id, 'dept')
        const map = { ...labelMap.value }
        for (const o of out.values) map[`dept:${String(o.value)}`] = o.label
        labelMap.value = map
      } catch {
        // 标签拉取失败不阻塞：回退展示原始值
      }
    }
  } catch (e) {
    errorCode.value = e instanceof ApiError ? e.code : -1
  } finally {
    loading.value = false
  }
}

async function loadOptions(): Promise<void> {
  const e = editing.value
  if (e === null || e.datasource_id === null) {
    options.value = []
    return
  }
  optionsLoading.value = true
  try {
    const out = await listScopeOptions(e.datasource_id, e.scope_type)
    options.value = out.values
    const map = { ...labelMap.value }
    for (const o of out.values) map[`${e.scope_type}:${String(o.value)}`] = o.label
    labelMap.value = map
  } catch (err) {
    options.value = []
    toast.show(orgToastText(err), 'error')
  } finally {
    optionsLoading.value = false
  }
}

function openNew(): void {
  editing.value = { key: 'new', datasource_id: null, scope_type: 'stock', values: [] }
  options.value = []
}

function openEdit(b: DataScopeBinding): void {
  editing.value = {
    key: b.id,
    datasource_id: b.datasource_id,
    scope_type: b.scope_type,
    values: [...b.scope_values],
  }
  void loadOptions()
}

function onDsOrTypeChange(): void {
  if (editing.value === null) return
  editing.value.values = []
  void loadOptions()
}

function toggleValue(v: ScopeValue): void {
  const e = editing.value
  if (e === null) return
  const idx = e.values.findIndex((x) => x === v)
  if (idx >= 0) {
    e.values.splice(idx, 1)
  } else {
    e.values.push(v)
  }
}

function hasValue(v: ScopeValue): boolean {
  return editing.value !== null && editing.value.values.some((x) => x === v)
}

async function save(): Promise<void> {
  const e = editing.value
  if (e === null || saving.value) return
  if (e.datasource_id === null) {
    toast.show(t.ds_required, 'error')
    return
  }
  if (e.values.length === 0) {
    toast.show(t.values_required, 'error')
    return
  }
  saving.value = true
  try {
    await bindUserDataScope(props.user.id, {
      datasource_id: e.datasource_id,
      scope_type: e.scope_type,
      scope_values: [...e.values],
    })
    toast.show(t.bind_success, 'success')
    editing.value = null
    await loadBindings()
  } catch (err) {
    toast.show(orgToastText(err), 'error')
  } finally {
    saving.value = false
  }
}

async function confirmUnbind(): Promise<void> {
  const b = bindings.value.find((x) => x.id === unbindConfirmId.value)
  unbindConfirmId.value = null
  if (!b || saving.value) return
  saving.value = true
  try {
    await unbindUserDataScope(props.user.id, b.id)
    toast.show(t.unbind_success, 'success')
    await loadBindings()
  } catch (err) {
    toast.show(orgToastText(err), 'error')
  } finally {
    saving.value = false
  }
}

const showList = computed(() => errorCode.value === null)

onMounted(() => {
  listDatasources()
    .then((d) => {
      datasources.value = d.items
    })
    .catch(() => {
      dsFailed.value = true
    })
    .finally(() => {
      void loadBindings()
    })
})
</script>

<template>
  <div class="flex flex-col gap-3">
    <div class="flex items-center gap-3">
      <div>
        <div class="text-[13px] font-medium text-ink">{{ t.title }}</div>
        <div class="text-[12px] text-ink-faint">{{ t.subtitle }}</div>
      </div>
      <div class="flex-1"></div>
      <button
        v-if="showList && editing === null"
        type="button"
        class="rounded-control bg-primary px-3 py-1.5 text-[12px] font-medium text-white transition-colors hover:bg-primary-hover"
        @click="openNew"
      >
        {{ t.add_binding }}
      </button>
    </div>

    <!-- 首接口失败统一错误面板（40301 无 scope:manage 直调） -->
    <div v-if="errorCode !== null" class="rounded-card border border-line bg-sidebar px-4 py-8 text-center">
      <div class="text-body text-ink-secondary">{{ orgErrorText(errorCode) }}</div>
      <div class="mt-1 text-[12px] text-ink-faint">{{ t.forbidden_hint }}</div>
      <button
        type="button"
        class="mt-3 rounded-control border border-line bg-white px-4 py-1.5 text-[12px] text-ink-secondary hover:border-primary hover:text-primary"
        @click="loadBindings"
      >
        {{ tc.retry }}
      </button>
    </div>

    <template v-else>
      <div v-if="loading" class="py-8 text-center text-body text-ink-faint">{{ tc.loading }}</div>

      <template v-else>
        <div v-if="bindings.length === 0 && editing === null" class="py-8 text-center text-body text-ink-faint">
          {{ t.empty }}
        </div>

        <!-- 绑定行（摘要 + 行内操作） -->
        <div
          v-for="b in bindings"
          :key="b.id"
          class="rounded-card border border-line px-4 py-3"
          :class="editing !== null && editing.key === b.id ? 'border-primary' : ''"
        >
          <div class="flex items-center gap-3">
            <div class="min-w-0 flex-1">
              <div class="text-[13px] font-medium text-ink">{{ summaryOf(b) }}</div>
              <div class="mt-0.5 truncate text-[12px] text-ink-secondary">
                {{ b.scope_values.map((v) => valueLabel(b.scope_type, v)).join('、') }}
              </div>
              <div class="mt-0.5 text-[11px] text-ink-faint">{{ t.updated_prefix }}{{ b.updated_at }}</div>
            </div>
            <button
              v-if="editing === null"
              type="button"
              class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary"
              @click="openEdit(b)"
            >
              {{ t.edit }}
            </button>
            <button
              v-if="editing === null"
              type="button"
              class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-[#c0342b]"
              @click="unbindConfirmId = b.id"
            >
              {{ t.unbind }}
            </button>
          </div>
        </div>

        <!-- 编辑/新增表单行 -->
        <div v-if="editing !== null" class="rounded-card border border-primary bg-sidebar/40 px-4 py-3">
          <div class="flex flex-wrap items-end gap-3">
            <div>
              <label class="mb-1 block text-[12px] text-ink-secondary">{{ t.ds_label }}</label>
              <select
                v-model="editing.datasource_id"
                class="rounded-control border border-line bg-white px-2 py-1.5 text-[13px] text-ink outline-none focus:border-primary disabled:opacity-60"
                :disabled="editing.key !== 'new'"
                @change="onDsOrTypeChange"
              >
                <option :value="null" disabled>{{ t.ds_placeholder }}</option>
                <option v-for="ds in datasources" :key="ds.id" :value="ds.id">{{ ds.name }}（{{ ds.code }}）</option>
              </select>
              <div v-if="dsFailed" class="mt-1 text-[11px] text-[#c0342b]">{{ t.ds_load_failed }}</div>
            </div>
            <div>
              <label class="mb-1 block text-[12px] text-ink-secondary">{{ t.type_label }}</label>
              <select
                v-model="editing.scope_type"
                class="rounded-control border border-line bg-white px-2 py-1.5 text-[13px] text-ink outline-none focus:border-primary disabled:opacity-60"
                :disabled="editing.key !== 'new'"
                @change="onDsOrTypeChange"
              >
                <option value="stock">{{ t.type_stock }}</option>
                <option value="dept">{{ t.type_dept }}</option>
              </select>
            </div>
          </div>
          <div class="mt-3">
            <label class="mb-1 block text-[12px] text-ink-secondary">
              {{ editing.scope_type === 'stock' ? t.values_label_stock : t.values_label_dept }}
            </label>
            <div v-if="optionsLoading" class="text-[12px] text-ink-faint">{{ t.values_loading }}</div>
            <div v-else-if="editing.datasource_id !== null && options.length === 0" class="text-[12px] text-ink-faint">
              {{ t.values_empty }}
            </div>
            <div v-else class="flex max-h-40 flex-wrap gap-2 overflow-y-auto">
              <label
                v-for="o in options"
                :key="String(o.value)"
                class="flex cursor-pointer items-center gap-1 rounded-control border px-2 py-1 text-[12px]"
                :class="hasValue(o.value) ? 'border-primary bg-white text-primary' : 'border-line bg-white text-ink-secondary'"
              >
                <input type="checkbox" class="accent-primary" :checked="hasValue(o.value)" @change="toggleValue(o.value)" />
                {{ o.label }}
              </label>
            </div>
          </div>
          <div class="mt-4 flex justify-end gap-2">
            <button
              type="button"
              class="rounded-control border border-line bg-white px-4 py-1.5 text-[13px] text-ink-secondary hover:bg-sidebar"
              @click="editing = null"
            >
              {{ tc.cancel }}
            </button>
            <button
              type="button"
              class="rounded-control bg-primary px-4 py-1.5 text-[13px] font-medium text-white hover:bg-primary-hover disabled:opacity-50"
              :disabled="saving"
              @click="save"
            >
              {{ saving ? tc.saving : tc.save }}
            </button>
          </div>
        </div>

        <!-- 解绑二次确认 -->
        <div
          v-if="unbindConfirmId !== null"
          class="flex items-center gap-3 rounded-control border border-[#f5c2c7] bg-[#fef2f2] px-3 py-2"
        >
          <span class="flex-1 text-[12px] text-[#c0342b]">
            {{ t.unbind_confirm_prefix }}{{ bindings.find((x) => x.id === unbindConfirmId)?.datasource_code }}{{ t.unbind_confirm_suffix }}
          </span>
          <button
            type="button"
            class="rounded-control bg-[#c0342b] px-3 py-1 text-[12px] font-medium text-white hover:bg-[#c0342b] disabled:opacity-60"
            :disabled="saving"
            @click="confirmUnbind"
          >
            {{ tc.confirm }}
          </button>
          <button
            type="button"
            class="rounded-control border border-line bg-white px-3 py-1 text-[12px] text-ink-secondary hover:bg-sidebar"
            @click="unbindConfirmId = null"
          >
            {{ tc.cancel }}
          </button>
        </div>
      </template>
    </template>
  </div>
</template>
