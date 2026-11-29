<script setup lang="ts">
/**
 * 腾讯文档连接器设置抽屉（挂 config:manage，版式同 McpFormDrawer）。
 * - 针对连接器行的定点系统设置：client_id / client_secret / redirect_uri 三键
 *   （sys_config，键名 mcp_connector.tencent_docs.*，get_config 热读保存即生效）
 * - 打开时 GET /configs 预填现有值；保存逐键 upsert（已有→PUT 改值，缺→POST 建键，string 类型）
 * - redirect_uri 需与开放平台登记回调逐字一致；凭证值仅存库不进任何文档
 */
import { onMounted, reactive, ref } from 'vue'
import { createConfig, listConfigs, updateConfig } from '../../api/sysconfig'
import { useToast } from '../../composables/useToast'
import { mcpTexts, mcpToastText } from './mcpShared'

const emit = defineEmits<{
  close: []
  saved: []
}>()

const toast = useToast()
const t = mcpTexts

const GROUP = 'mcp_connector'
const KEYS = {
  clientId: 'mcp_connector.tencent_docs.client_id',
  clientSecret: 'mcp_connector.tencent_docs.client_secret',
  redirectUri: 'mcp_connector.tencent_docs.redirect_uri',
} as const

const form = reactive({ clientId: '', clientSecret: '', redirectUri: '' })
/** 各键当前是否已存在（决定保存走 PUT 还是 POST） */
const existing = ref<Record<string, string | null>>({
  [KEYS.clientId]: null,
  [KEYS.clientSecret]: null,
  [KEYS.redirectUri]: null,
})
/** redirect_uri 缺省建议值（登记到开放平台前可先按此填） */
const REDIRECT_URI_DEFAULT = `${location.origin}/api/v1/connectors/tencent-docs/callback`

const loading = ref(true)
const saving = ref(false)
const fieldError = ref('')
const secretVisible = ref(false)

onMounted(async () => {
  try {
    const groups = await listConfigs()
    const items = groups.find((g) => g.group_code === GROUP)?.items ?? []
    const byKey = new Map(items.map((i) => [i.cfg_key, i.cfg_value]))
    form.clientId = byKey.get(KEYS.clientId) ?? ''
    form.clientSecret = byKey.get(KEYS.clientSecret) ?? ''
    form.redirectUri = byKey.get(KEYS.redirectUri) ?? ''
    existing.value = {
      [KEYS.clientId]: byKey.get(KEYS.clientId) ?? null,
      [KEYS.clientSecret]: byKey.get(KEYS.clientSecret) ?? null,
      [KEYS.redirectUri]: byKey.get(KEYS.redirectUri) ?? null,
    }
  } catch (e) {
    toast.show(`${t.connector_settings_drawer.load_fail}：${mcpToastText(e)}`, 'error')
  } finally {
    loading.value = false
  }
})

function validate(): string | null {
  if (form.clientId.trim() === '') return t.connector_settings_drawer.v_client_id_required
  if (form.clientSecret.trim() === '') return t.connector_settings_drawer.v_client_secret_required
  if (!/^https?:\/\//.test(form.redirectUri.trim())) return t.connector_settings_drawer.v_redirect_uri_scheme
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
    const entries: Array<[string, string]> = [
      [KEYS.clientId, form.clientId.trim()],
      [KEYS.clientSecret, form.clientSecret.trim()],
      [KEYS.redirectUri, form.redirectUri.trim()],
    ]
    for (const [key, value] of entries) {
      if (existing.value[key] !== null && existing.value[key] !== undefined) {
        // 已有键：按现有行的 group_code 改值
        const groups = await listConfigs()
        const row = groups
          .flatMap((g) => g.items.map((i) => ({ group: g.group_code, ...i })))
          .find((i) => i.cfg_key === key)
        if (row) {
          await updateConfig(row.group, key, { cfg_value: value })
          continue
        }
      }
      await createConfig({
        group_code: GROUP,
        cfg_key: key,
        cfg_value: value,
        value_type: 'string',
        description: '腾讯文档连接器（微信扫码授权）',
      })
    }
    toast.show(t.connector_settings_drawer.save_success, 'success')
    emit('saved')
    emit('close')
  } catch (e) {
    toast.show(mcpToastText(e), 'error')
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
      <div class="text-title text-ink">{{ t.connector_settings_drawer.title }}</div>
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
      <div class="mb-4 text-[12px] text-ink-faint">{{ t.connector_settings_drawer.subtitle }}</div>
      <div v-if="loading" class="py-10 text-center text-body text-ink-faint">{{ t.common.loading }}</div>
      <div v-else class="flex flex-col gap-4">
        <label class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.connector_settings_drawer.field_client_id }}</span>
          <input
            v-model="form.clientId"
            type="text"
            maxlength="200"
            :placeholder="t.connector_settings_drawer.unconfigured_hint"
            class="rounded-control border border-line px-3 py-2 font-mono text-body text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
          />
        </label>

        <label class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.connector_settings_drawer.field_client_secret }}</span>
          <div class="flex items-center gap-2">
            <input
              v-model="form.clientSecret"
              :type="secretVisible ? 'text' : 'password'"
              maxlength="200"
              autocomplete="new-password"
              class="min-w-0 flex-1 rounded-control border border-line px-3 py-2 font-mono text-body text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
            />
            <button
              type="button"
              class="shrink-0 rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary"
              @click="secretVisible = !secretVisible"
            >
              {{ secretVisible ? t.connector_settings_drawer.hide_secret : t.connector_settings_drawer.show_secret }}
            </button>
          </div>
        </label>

        <label class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.connector_settings_drawer.field_redirect_uri }}</span>
          <input
            v-model="form.redirectUri"
            type="text"
            maxlength="300"
            :placeholder="REDIRECT_URI_DEFAULT"
            class="rounded-control border border-line px-3 py-2 font-mono text-body text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
          />
          <span class="text-[11px] text-ink-faint">{{ t.connector_settings_drawer.redirect_uri_hint }}</span>
        </label>

        <!-- 内联错误（前端预校验首条） -->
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
        :disabled="saving || loading"
        @click="submit"
      >
        {{ saving ? t.common.saving : t.common.save }}
      </button>
    </div>
  </aside>
</template>
