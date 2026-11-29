<script setup lang="ts">
/**
 * MCP 服务新建/编辑抽屉（迭代 10 T21，契约 §7.7；版式同 KbBaseFormDrawer）。
 * - 编辑态 code 只读（创建后不可改）；endpoint 仅 http/https
 * - 凭证三态：留空=不修改 / 勾选清除=auth:null / 填写=重置（保存后密文存储零回显，仅 has_auth 布尔）
 * - 40901 重码 / 40001 服务端校验按 code 内联红字；其余错误码 toast
 */
import { reactive, ref, watch } from 'vue'
import { ApiError, BIZ } from '../../api/http'
import { createMcpServer, updateMcpServer } from '../../api/mcp'
import { listUsers } from '../../api/user'
import { useToast } from '../../composables/useToast'
import type { McpServerItem } from '../../types'
import { mcpTexts, mcpToastText } from './mcpShared'

const props = defineProps<{
  /** 编辑态回填（null=新建） */
  server: McpServerItem | null
}>()

const emit = defineEmits<{
  close: []
  saved: []
}>()

const toast = useToast()
const t = mcpTexts

const CODE_PATTERN = /^[a-z0-9-]{2,50}$/

interface FormState {
  code: string
  name: string
  endpoint: string
  token: string
  clearToken: boolean
  /** P1 定向下发（046）：空数组/未选=全量；选中=仅名单内用户对话装配 */
  visibleUserIds: number[]
}

const form = reactive<FormState>({
  code: '',
  name: '',
  endpoint: '',
  token: '',
  clearToken: false,
  visibleUserIds: [],
})

/** 可见用户候选（r_user 全量；编辑态回显名单勾选） */
const userOptions = ref<Array<{ id: number; label: string }>>([])
void (async () => {
  try {
    const page = await listUsers({ page: 1, size: 500 })
    userOptions.value = (page.items ?? []).map(u => ({
      id: u.id,
      label: `${u.name}（${u.username}）`,
    }))
  } catch {
    userOptions.value = []  // 无 user:manage 时候选为空=仅编辑态回显勾选
  }
})()
const fieldError = ref('')
const saving = ref(false)
const isEdit = ref(false)

// 抽屉打开时初始化表单（编辑态凭证恒为空显——不填不改，密文零回显）
watch(
  () => props.server,
  (server) => {
    isEdit.value = server !== null
    form.code = server?.code ?? ''
    form.name = server?.name ?? ''
    form.endpoint = server?.endpoint ?? ''
    form.token = ''
    form.clearToken = false
    form.visibleUserIds = [...(server?.visibility?.user_ids ?? [])]
    fieldError.value = ''
  },
  { immediate: true },
)

/** 前端预校验（首条错误文案或 null） */
function validate(): string | null {
  if (!isEdit.value) {
    if (form.code.trim() === '') return t.drawer.v_code_required
    if (!CODE_PATTERN.test(form.code.trim())) return t.drawer.v_code_pattern
  }
  if (form.name.trim() === '') return t.drawer.v_name_required
  if (form.endpoint.trim() === '') return t.drawer.v_endpoint_required
  if (!/^https?:\/\//.test(form.endpoint.trim())) return t.drawer.v_endpoint_scheme
  return null
}

function buildAuth(): Record<string, unknown> | undefined {
  const token = form.token.trim()
  if (token === '') return undefined
  return { type: 'bearer', token }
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
    if (isEdit.value && props.server) {
      await updateMcpServer(props.server.id, {
        name: form.name.trim(),
        endpoint: form.endpoint.trim(),
        // auth 三态：勾选清除 → null；填写 → 重置；留空 → 缺省不变
        ...(form.clearToken ? { auth: null as unknown as Record<string, unknown> } : {}),
        ...(!form.clearToken && buildAuth() ? { auth: buildAuth() } : {}),
        visibility: { user_ids: form.visibleUserIds },
      })
      toast.show(t.drawer.update_success, 'success')
    } else {
      await createMcpServer({
        code: form.code.trim(),
        name: form.name.trim(),
        endpoint: form.endpoint.trim(),
        ...(buildAuth() ? { auth: buildAuth() } : {}),
        visibility: { user_ids: form.visibleUserIds },
      })
      toast.show(t.drawer.create_success, 'success')
    }
    emit('saved')
    emit('close')
  } catch (e) {
    // 40901 重码 / 40001 服务端校验：内联红字（按 code 分支）；其余错误码 toast
    if (e instanceof ApiError && (e.code === BIZ.CONFLICT_UNIQUE || e.code === BIZ.BAD_REQUEST)) {
      fieldError.value = e.code === BIZ.CONFLICT_UNIQUE ? mcpTexts.errors['40901'] : e.message
    } else {
      toast.show(mcpToastText(e), 'error')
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
  <!-- 遮罩 + 右侧抽屉（同 KbBaseFormDrawer 版式） -->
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
            maxlength="50"
            class="rounded-control border border-line px-3 py-2 text-body text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
          />
        </label>

        <label class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.drawer.field_endpoint }}</span>
          <input
            v-model="form.endpoint"
            type="text"
            maxlength="200"
            class="rounded-control border border-line px-3 py-2 font-mono text-body text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
          />
          <span class="text-[11px] text-ink-faint">{{ t.drawer.endpoint_hint }}</span>
        </label>

        <!-- 凭证（密文零回显；编辑态空显=不修改） -->
        <label class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">
            {{ t.drawer.field_token }}
            <span v-if="isEdit" class="ml-1 text-[11px] text-ink-faint">
              {{ props.server?.has_auth ? t.drawer.token_configured : t.drawer.token_not_configured }}
            </span>
          </span>
          <input
            v-model="form.token"
            type="password"
            maxlength="512"
            autocomplete="new-password"
            :disabled="form.clearToken"
            :placeholder="isEdit ? t.drawer.token_placeholder_edit : t.drawer.token_placeholder_create"
            class="rounded-control border border-line px-3 py-2 text-body text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20 disabled:bg-sidebar disabled:text-ink-faint"
          />
        </label>
        <label
          v-if="isEdit && props.server?.has_auth"
          class="flex items-center gap-1.5 text-body text-ink"
          :class="form.clearToken ? '' : 'cursor-pointer'"
        >
          <input v-model="form.clearToken" type="checkbox" class="h-3.5 w-3.5 accent-primary" />
          <span class="text-[13px] text-ink-secondary">{{ t.drawer.clear_token }}</span>
        </label>

        <!-- P1 定向下发（046）：可见用户多选（空=全量下发） -->
        <div v-if="userOptions.length > 0">
          <div class="mb-1 text-[13px] text-ink-secondary">可见用户（不选=全部用户可下发）</div>
          <div class="max-h-28 overflow-y-auto rounded-control border border-line px-2 py-1.5">
            <label
              v-for="opt in userOptions"
              :key="opt.id"
              class="flex items-center gap-1.5 py-0.5 text-body text-ink"
            >
              <input
                v-model="form.visibleUserIds"
                type="checkbox"
                :value="opt.id"
                class="h-3.5 w-3.5 accent-primary"
              />
              <span class="text-[13px]">{{ opt.label }}</span>
            </label>
          </div>
        </div>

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
