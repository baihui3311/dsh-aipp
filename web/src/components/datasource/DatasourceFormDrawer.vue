<script setup lang="ts">
/**
 * DS 新建/编辑抽屉（PRD 5.2；契约 7.2；多类型批次 2026-09-23）。
 * - 分字段表单（D1：禁整串连接串）；编码 ^[a-z0-9-]{2,64}$ 保存后不可改；SQL 端口 1~65535
 * - 类型四选一：mssql / mysql / postgresql / api（原三个预留项全部启用）
 *   - SQL 类（mssql/mysql/postgresql）：host:port + 库 + SQL 认证（Windows 灰显预留 R3-14）
 *   - api：host=Base URL（http(s)://，端口/库名不使用），鉴权 none/bearer/basic；
 *     bearer 令牌/ basic 密码复用 password 字段承载（服务端 _validate_type_fields 同口径）
 * - 密码编辑态占位「已设置，留空保持不变，输入即重置」，任何时刻永不回显（D5）
 * - 抽屉内「测试连接」仅编辑态可用（先保存后测试，PRD 5.2）
 * - 40001 内联明细（服务端校验口径，如编码已存在）；其余错误码 toast
 * 文案全部来自 texts.json（UI 框架层常量，JSON 豁免硬编码扫描同 mock 数据口径）。
 */
import { computed, reactive, ref, watch } from 'vue'
import { ApiError, BIZ } from '../../api/http'
import { dsErrorText, dsReasonText, useDatasourceStore } from '../../stores/datasource'
import { useToast } from '../../composables/useToast'
import texts from './texts.json'
import type { DatasourceCreateIn, DatasourceUpdateIn, DsTestOut } from '../../types'

const store = useDatasourceStore()
const toast = useToast()
const t = texts

interface FormState {
  name: string
  code: string
  host: string
  /** 输入态用字符串，提交时转 number */
  port: string
  database: string
  type: string
  auth_type: string
  username: string
  password: string
  remark: string
}

const form = reactive<FormState>({
  name: '',
  code: '',
  host: '',
  port: '1433',
  database: '',
  type: 'mssql',
  auth_type: 'sql',
  username: '',
  password: '',
  remark: '',
})

const fieldError = ref('')
const saving = ref(false)
const testing = ref(false)
const testResult = ref<DsTestOut | null>(null)

const isEdit = computed(() => store.drawerMode === 'edit')
/** API 接入类型：host=Base URL，端口/库名不使用，鉴权 none/bearer/basic */
const isApi = computed(() => form.type === 'api')
/** SQL 数据库类型（mssql/mysql/postgresql 共用 host:port + 库 + 账密表单） */
const isSql = computed(() => !isApi.value)

const CODE_RE = /^[a-z0-9-]{2,64}$/
/** api Base URL：http(s):// 开头，无空白、无末尾斜杠（服务端 ^https?://[^\s/]+$ 同口径） */
const API_HOST_RE = /^https?:\/\/[^\s/]+$/

/** 类型切换时联动默认值（端口/鉴权/清空不适用字段） */
watch(
  () => form.type,
  (type) => {
    if (type === 'mssql') {
      if (form.port === '3306' || form.port === '5432' || form.port === '0') form.port = '1433'
      if (!['sql', 'windows'].includes(form.auth_type)) form.auth_type = 'sql'
    } else if (type === 'mysql') {
      if (form.port === '1433' || form.port === '5432' || form.port === '0') form.port = '3306'
      if (!['sql', 'windows'].includes(form.auth_type)) form.auth_type = 'sql'
    } else if (type === 'postgresql') {
      if (form.port === '1433' || form.port === '3306' || form.port === '0') form.port = '5432'
      if (!['sql', 'windows'].includes(form.auth_type)) form.auth_type = 'sql'
    } else if (type === 'api') {
      form.port = '0'
      form.database = ''
      if (!['none', 'bearer', 'basic'].includes(form.auth_type)) form.auth_type = 'none'
    }
  },
)

// 抽屉打开时初始化表单（编辑态回填非机密字段；密码永无回显，D5）
watch(
  () => store.drawerOpen,
  (open) => {
    if (!open) return
    const e = store.editing
    form.name = e?.name ?? ''
    form.code = e?.code ?? ''
    form.host = e?.host ?? ''
    form.port = String(e?.port ?? 1433)
    form.database = e?.database ?? ''
    form.type = e?.type ?? 'mssql'
    form.auth_type = e?.auth_type ?? (e?.type === 'api' ? 'none' : 'sql')
    form.username = e?.username ?? ''
    form.password = '' // 编辑态占位提示，留空=保持不变，输入即重置
    form.remark = e?.remark ?? ''
    fieldError.value = ''
    testResult.value = null
  },
  { immediate: true },
)

/** 保存前前端必填校验（按类型分档），返回首条错误文案或 null */
function validate(): string | null {
  if (form.name.trim().length === 0) return t.drawer.v_name_required
  if (!isEdit.value) {
    if (form.code.trim().length === 0) return t.drawer.v_code_required
    if (!CODE_RE.test(form.code.trim())) return t.drawer.v_code_pattern
  }
  if (isApi.value) {
    if (!API_HOST_RE.test(form.host.trim())) return t.drawer.v_host_url
    if (form.auth_type === 'bearer' && !isEdit.value && form.password.length === 0) {
      return t.drawer.v_token_required
    }
    if (form.auth_type === 'basic') {
      if (form.username.trim().length === 0) return t.drawer.v_username_required
      if (!isEdit.value && form.password.length === 0) return t.drawer.v_password_required
    }
  } else {
    if (form.host.trim().length === 0) return t.drawer.v_host_required
    const port = Number(form.port)
    if (!Number.isInteger(port) || port < 1 || port > 65535) return t.drawer.v_port_range
    if (form.database.trim().length === 0) return t.drawer.v_database_required
    if (form.username.trim().length === 0) return t.drawer.v_username_required
    if (!isEdit.value && (form.password.length < 1 || form.password.length > 128)) {
      return t.drawer.v_password_required
    }
  }
  if (form.remark.length > 200) return t.drawer.v_remark_max
  return null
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
    if (isEdit.value && store.editing) {
      const payload: DatasourceUpdateIn = {
        name: form.name.trim(),
        type: form.type,
        host: form.host.trim(),
        port: isApi.value ? 0 : Number(form.port),
        database: isApi.value ? '' : form.database.trim(),
        auth_type: form.auth_type,
        username: form.auth_type === 'bearer' || form.auth_type === 'none' ? '' : form.username.trim(),
        remark: form.remark.trim(),
      }
      // 密码留空=保持不变（不提交该字段），非空=整体重置（D5）
      if (form.password.length > 0) payload.password = form.password
      await store.saveEdit(store.editing.id, payload)
      toast.show(t.drawer.save_success_updated, 'success')
    } else {
      const payload: DatasourceCreateIn = {
        name: form.name.trim(),
        code: form.code.trim(),
        type: form.type,
        host: form.host.trim(),
        port: isApi.value ? 0 : Number(form.port),
        database: isApi.value ? '' : form.database.trim(),
        auth_type: form.auth_type,
        username: form.auth_type === 'bearer' || form.auth_type === 'none' ? '' : form.username.trim(),
        password: form.password,
        remark: form.remark.trim(),
      }
      await store.saveCreate(payload)
      toast.show(t.drawer.save_success_created, 'success')
    }
    store.closeDrawer()
  } catch (e) {
    // 40001 内联明细（编码冲突/字段校验等服务端口径）；其余错误码按 code 分支 toast
    if (e instanceof ApiError && e.code === BIZ.BAD_REQUEST) {
      fieldError.value = e.message
    } else {
      toast.show(dsErrorText(e instanceof ApiError ? e.code : -1), 'error')
    }
  } finally {
    saving.value = false
  }
}

/** 抽屉内测试连接（仅编辑态：先保存后测试，PRD 5.2） */
async function onTest(): Promise<void> {
  if (!store.editing || testing.value) return
  testing.value = true
  testResult.value = null
  const id = store.editing.id
  try {
    await store.testRow(id)
    testResult.value = store.lastResults[id] ?? null
  } catch (e) {
    toast.show(dsErrorText(e instanceof ApiError ? e.code : -1), 'error')
  } finally {
    testing.value = false
  }
}

function onClose(): void {
  if (saving.value) return
  store.closeDrawer()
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
        <!-- 名称 -->
        <label class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.drawer.field_name }}</span>
          <input
            v-model="form.name"
            type="text"
            maxlength="64"
            class="rounded-control border border-line px-3 py-2 text-body text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
          />
        </label>

        <!-- 编码（保存后不可改） -->
        <label class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.drawer.field_code }}</span>
          <input
            v-model="form.code"
            type="text"
            maxlength="64"
            :disabled="isEdit"
            class="rounded-control border border-line px-3 py-2 font-mono text-body text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20 disabled:bg-sidebar disabled:text-ink-faint"
          />
          <span class="text-[11px] text-ink-faint">{{ t.drawer.code_hint }}</span>
        </label>

        <!-- 类型（多类型批次：四类全部可选） -->
        <label class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.drawer.field_type }}</span>
          <select
            v-model="form.type"
            class="rounded-control border border-line bg-white px-3 py-2 text-body text-ink outline-none focus:border-primary"
          >
            <option value="mssql">{{ t.drawer.type_option_mssql }}</option>
            <option value="mysql">{{ t.drawer.type_option_mysql }}</option>
            <option value="postgresql">{{ t.drawer.type_option_postgresql }}</option>
            <option value="api">{{ t.drawer.type_option_api }}</option>
          </select>
        </label>

        <!-- 服务器 / 端口（api 类型：host=Base URL 整行，端口不使用） -->
        <label class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">
            {{ isApi ? t.drawer.field_host_api : t.drawer.field_host }}
          </span>
          <input
            v-model="form.host"
            type="text"
            maxlength="128"
            :placeholder="isApi ? t.drawer.host_placeholder_api : t.drawer.host_placeholder"
            class="rounded-control border border-line px-3 py-2 font-mono text-body text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
          />
          <span v-if="isApi" class="text-[11px] text-ink-faint">{{ t.drawer.host_hint_api }}</span>
        </label>
        <div v-if="isSql" class="flex gap-3">
          <label class="flex w-24 flex-col gap-1">
            <span class="text-[12px] font-medium text-ink-secondary">{{ t.drawer.field_port }}</span>
            <input
              v-model="form.port"
              type="text"
              inputmode="numeric"
              maxlength="5"
              class="rounded-control border border-line px-3 py-2 font-mono text-body text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
            />
          </label>
          <label class="flex min-w-0 flex-1 flex-col gap-1">
            <span class="text-[12px] font-medium text-ink-secondary">{{ t.drawer.field_database }}</span>
            <input
              v-model="form.database"
              type="text"
              maxlength="128"
              class="rounded-control border border-line px-3 py-2 font-mono text-body text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
            />
          </label>
        </div>

        <!-- 认证方式：SQL 类=SQL 认证 / Windows 灰显（R3-14）；api=免鉴权 / Bearer / Basic -->
        <div class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.drawer.field_auth_type }}</span>
          <div v-if="isSql" class="flex items-center gap-4">
            <label class="flex cursor-pointer items-center gap-1.5 text-body text-ink">
              <input v-model="form.auth_type" type="radio" value="sql" class="accent-primary" />
              {{ t.drawer.auth_sql }}
            </label>
            <label
              class="flex cursor-not-allowed items-center gap-1.5 text-body text-ink-faint"
              :title="t.drawer.windows_tip"
            >
              <input type="radio" disabled class="accent-primary" />
              {{ t.drawer.auth_windows }}
            </label>
          </div>
          <div v-else class="flex items-center gap-4">
            <label class="flex cursor-pointer items-center gap-1.5 text-body text-ink">
              <input v-model="form.auth_type" type="radio" value="none" class="accent-primary" />
              {{ t.drawer.auth_none }}
            </label>
            <label class="flex cursor-pointer items-center gap-1.5 text-body text-ink">
              <input v-model="form.auth_type" type="radio" value="bearer" class="accent-primary" />
              {{ t.drawer.auth_bearer }}
            </label>
            <label class="flex cursor-pointer items-center gap-1.5 text-body text-ink">
              <input v-model="form.auth_type" type="radio" value="basic" class="accent-primary" />
              {{ t.drawer.auth_basic }}
            </label>
          </div>
        </div>

        <!-- 账号（SQL 类必填；api 仅 basic 使用） -->
        <label v-if="isSql || form.auth_type === 'basic'" class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.drawer.field_username }}</span>
          <input
            v-model="form.username"
            type="text"
            maxlength="128"
            autocomplete="off"
            class="rounded-control border border-line px-3 py-2 font-mono text-body text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
          />
        </label>

        <!-- 密码/令牌（编辑态占位提示，永不回显，D5；api bearer=令牌、basic=密码） -->
        <label
          v-if="isSql || form.auth_type === 'bearer' || form.auth_type === 'basic'"
          class="flex flex-col gap-1"
        >
          <span class="text-[12px] font-medium text-ink-secondary">
            {{ isApi && form.auth_type === 'bearer' ? t.drawer.field_token : t.drawer.field_password }}
          </span>
          <input
            v-model="form.password"
            type="password"
            maxlength="128"
            autocomplete="new-password"
            :placeholder="
              isEdit
                ? t.drawer.password_placeholder_edit
                : isApi && form.auth_type === 'bearer'
                  ? t.drawer.password_placeholder_api
                  : t.drawer.password_placeholder_create
            "
            class="rounded-control border border-line px-3 py-2 text-body text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
          />
        </label>

        <!-- 备注 -->
        <label class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.drawer.field_remark }}</span>
          <textarea
            v-model="form.remark"
            rows="2"
            maxlength="200"
            :placeholder="t.drawer.remark_placeholder"
            class="resize-none rounded-control border border-line px-3 py-2 text-body text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
          ></textarea>
        </label>

        <!-- 校验/服务端 40001 内联明细 -->
        <div v-if="fieldError" class="rounded-control border border-[#f5c2c7] bg-[#fef2f2] px-3 py-2 text-[12px] text-[#c0342b]">
          {{ fieldError }}
        </div>

        <!-- 抽屉内测试（仅编辑态，先保存后测试） -->
        <div v-if="isEdit" class="flex items-center gap-3 rounded-control bg-sidebar px-3 py-2">
          <button
            type="button"
            class="rounded-control border border-line bg-white px-3 py-1.5 text-[12px] text-ink-secondary transition-colors hover:border-primary hover:text-primary disabled:opacity-50"
            :disabled="testing"
            @click="onTest"
          >
            {{ testing ? t.card.testing : t.drawer.btn_test }}
          </button>
          <span v-if="testResult?.success" class="text-[12px] text-[#12805c]">
            {{ t.card.test_success }} · {{ testResult.latency_ms }}{{ t.card.latency_unit }}
          </span>
          <span v-else-if="testResult && !testResult.success" class="text-[12px] text-[#c0342b]">
            {{ dsReasonText(testResult.reason_code) }}
          </span>
        </div>
        <div v-else class="text-[11px] text-ink-faint">{{ t.drawer.test_hint_create }}</div>
      </div>
    </div>

    <!-- 底部操作 -->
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
        class="rounded-control bg-primary px-5 py-2 text-[13px] font-medium text-white transition-colors hover:bg-primary-hover disabled:opacity-60"
        :disabled="saving"
        @click="submit"
      >
        {{ saving ? t.drawer.saving : t.drawer.btn_save }}
      </button>
    </div>
  </aside>
</template>
