<script setup lang="ts">
/**
 * 绑定智能体面板（迭代 7，PRD §7.2 绑定标签页；契约 §7.5）。
 * - 已绑定列表：智能体名 / code / 状态 / 解绑（二次确认；解绑生效范围=新会话）
 * - 添加绑定：agent-options 多选（仅 draft/published，含 general-agent）+ 确认；
 *   重复绑定服务端 UQ 幂等 bound:false 静默忽略（不报错）
 * 文案全部来自 texts.json。
 */
import { onMounted, ref } from 'vue'
import { ApiError } from '../../api/http'
import { bindKbAgent, listKbAgentOptions, listKbBindings, unbindKbAgent } from '../../api/kb'
import { useToast } from '../../composables/useToast'
import { kbErrorText, kbTexts, kbToastText } from './kbShared'
import type { KbAgentOption, KbBinding } from '../../types'

const props = defineProps<{
  baseId: number
}>()

const toast = useToast()
const t = kbTexts

const bindings = ref<KbBinding[]>([])
const options = ref<KbAgentOption[]>([])
const loading = ref(false)
const errorCode = ref<number | null>(null)

/** 添加绑定展开态与勾选集 */
const addOpen = ref(false)
const selected = ref<Set<string>>(new Set())
const binding = ref(false)

/** 解绑二次确认进行中的 agent_code */
const confirmingCode = ref<string | null>(null)
const unbinding = ref(false)

async function fetchAll(): Promise<void> {
  loading.value = true
  errorCode.value = null
  // 绑定列表与候选选项解耦加载：options 失败（如 429 限流）不得遮蔽已绑定列表——
  // T06 真实联调实证缺陷：绑定 POST 成功后 options 429 → Promise.all 整拒 →
  // 绑定数据已 200 返回却被丢弃、面板误翻错误态（成功 toast 与错误面板并存）。
  const [b, o] = await Promise.allSettled([listKbBindings(props.baseId), listKbAgentOptions()])
  if (b.status === 'fulfilled') {
    bindings.value = b.value.items
  } else {
    errorCode.value = b.reason instanceof ApiError ? b.reason.code : -1
  }
  if (o.status === 'fulfilled') {
    options.value = o.value.items
  } else {
    // 候选加载失败仅影响「添加绑定」候选区：保留旧候选 + toast 提示，不翻转整板
    toast.show(kbToastText(o.reason), 'error')
  }
  loading.value = false
}

function agentStatusText(status: string): string {
  const map: Record<string, string> = {
    draft: t.bindings.agent_status_draft,
    published: t.bindings.agent_status_published,
    offline: t.bindings.agent_status_offline,
  }
  return map[status] ?? status
}

function agentStatusClass(status: string): string {
  if (status === 'published') return 'bg-[#ecfdf3] text-[#12805c]'
  if (status === 'draft') return 'bg-muted text-ink-faint'
  return 'bg-[#fef2f2] text-[#c0342b]'
}

/** 未绑定的候选（已绑定的不重复展示；重复绑定服务端幂等 bound:false 静默） */
function bindableOptions(): KbAgentOption[] {
  const bound = new Set(bindings.value.map((b) => b.agent_code))
  return options.value.filter((o) => !bound.has(o.code))
}

function toggleSelect(code: string): void {
  const next = new Set(selected.value)
  if (next.has(code)) next.delete(code)
  else next.add(code)
  selected.value = next
}

async function confirmBind(): Promise<void> {
  if (binding.value) return
  if (selected.value.size === 0) {
    toast.show(t.bindings.bind_none_selected, 'info')
    return
  }
  binding.value = true
  try {
    for (const code of selected.value) {
      // 重复绑定 200 bound:false 幂等静默（契约 §7.5）；offline 40001 按 code toast
      await bindKbAgent(props.baseId, code)
    }
    toast.show(t.bindings.bind_success, 'success')
    selected.value = new Set()
    addOpen.value = false
    await fetchAll()
  } catch (e) {
    toast.show(kbToastText(e), 'error')
  } finally {
    binding.value = false
  }
}

function askUnbind(code: string): void {
  confirmingCode.value = code
}

async function confirmUnbind(code: string): Promise<void> {
  if (unbinding.value) return
  unbinding.value = true
  try {
    await unbindKbAgent(props.baseId, code)
    confirmingCode.value = null
    toast.show(t.bindings.unbind_success, 'success')
    await fetchAll()
  } catch (e) {
    toast.show(kbToastText(e), 'error')
  } finally {
    unbinding.value = false
  }
}

onMounted(() => {
  void fetchAll()
})
</script>

<template>
  <div class="flex flex-col gap-3">
    <div v-if="loading && bindings.length === 0" class="py-12 text-center text-body text-ink-faint">
      {{ t.common.loading }}
    </div>

    <div v-else-if="errorCode !== null" class="flex flex-col items-center py-12">
      <div class="text-body text-ink-secondary">{{ kbErrorText(errorCode) }}</div>
      <button
        type="button"
        class="mt-4 rounded-control border border-line bg-white px-5 py-2 text-[13px] text-ink-secondary transition-colors hover:border-primary hover:text-primary"
        @click="fetchAll"
      >
        {{ t.common.retry }}
      </button>
    </div>

    <template v-else>
      <!-- 已绑定列表 -->
      <div class="rounded-card border border-line">
        <table class="w-full border-collapse text-[13px]">
          <thead>
            <tr class="bg-sidebar text-left text-[12px] text-ink-secondary">
              <th class="px-4 py-2.5 font-medium">{{ t.bindings.col_agent_name }}</th>
              <th class="px-4 py-2.5 font-medium">{{ t.bindings.col_agent_code }}</th>
              <th class="w-24 px-4 py-2.5 font-medium">{{ t.bindings.col_agent_status }}</th>
              <th class="w-32 px-4 py-2.5 font-medium">{{ t.bindings.col_actions }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="bindings.length === 0">
              <td colspan="4" class="px-4 py-10 text-center text-body text-ink-faint">
                {{ t.bindings.empty }}
              </td>
            </tr>
            <template v-for="b in bindings" :key="b.agent_code">
              <tr class="border-t border-line">
                <td class="px-4 py-2.5 font-medium text-ink">{{ b.agent_name }}</td>
                <td class="px-4 py-2.5 font-mono text-[12px] text-ink-secondary">{{ b.agent_code }}</td>
                <td class="px-4 py-2.5">
                  <span class="rounded-full px-2 py-0.5 text-[11px] font-medium" :class="agentStatusClass(b.agent_status)">
                    {{ agentStatusText(b.agent_status) }}
                  </span>
                </td>
                <td class="px-4 py-2.5">
                  <button
                    type="button"
                    class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-[#c0342b]"
                    @click="askUnbind(b.agent_code)"
                  >
                    {{ t.bindings.op_unbind }}
                  </button>
                </td>
              </tr>
              <!-- 解绑二次确认（生效范围=新会话，进行中会话不热切换，PRD R7-06） -->
              <tr v-if="confirmingCode === b.agent_code" class="border-t border-line">
                <td colspan="4" class="px-4 py-2">
                  <div class="flex items-center gap-3 rounded-control border border-[#f5c2c7] bg-[#fef2f2] px-3 py-2">
                    <span class="flex-1 text-[12px] text-[#c0342b]">{{ t.bindings.unbind_confirm_text }}</span>
                    <button
                      type="button"
                      class="rounded-control bg-[#c0342b] px-3 py-1 text-[12px] font-medium text-white hover:bg-[#c0342b] disabled:opacity-60"
                      :disabled="unbinding"
                      @click="confirmUnbind(b.agent_code)"
                    >
                      {{ t.bindings.unbind_confirm_yes }}
                    </button>
                    <button
                      type="button"
                      class="rounded-control border border-line bg-white px-3 py-1 text-[12px] text-ink-secondary hover:bg-sidebar"
                      @click="confirmingCode = null"
                    >
                      {{ t.common.cancel }}
                    </button>
                  </div>
                </td>
              </tr>
            </template>
          </tbody>
        </table>
      </div>

      <!-- 添加绑定（多选 + 确认） -->
      <div v-if="!addOpen">
        <button
          type="button"
          class="rounded-control border border-line bg-white px-4 py-2 text-[13px] text-ink-secondary transition-colors hover:border-primary hover:text-primary"
          @click="addOpen = true"
        >
          {{ t.bindings.add_title }}
        </button>
      </div>
      <div v-else class="rounded-card border border-line p-4">
        <div class="text-[13px] font-medium text-ink">{{ t.bindings.add_title }}</div>
        <div class="mt-1 text-[11px] text-ink-faint">{{ t.bindings.add_hint }}</div>
        <div v-if="bindableOptions().length === 0" class="mt-3 text-[12px] text-ink-faint">
          {{ t.bindings.options_empty }}
        </div>
        <div v-else class="mt-3 flex max-h-56 flex-col gap-1 overflow-y-auto">
          <label
            v-for="opt in bindableOptions()"
            :key="opt.code"
            class="flex cursor-pointer items-center gap-2 rounded-control px-2 py-1.5 hover:bg-sidebar"
          >
            <input
              type="checkbox"
              :checked="selected.has(opt.code)"
              class="h-3.5 w-3.5 accent-primary"
              @change="toggleSelect(opt.code)"
            />
            <span class="text-[13px] text-ink">{{ opt.name }}</span>
            <span class="font-mono text-[11px] text-ink-faint">{{ opt.code }}</span>
            <span class="rounded-full px-2 py-0.5 text-[11px] font-medium" :class="agentStatusClass(opt.status)">
              {{ agentStatusText(opt.status) }}
            </span>
          </label>
        </div>
        <div class="mt-3 flex items-center justify-end gap-2">
          <button
            type="button"
            class="rounded-control border border-line bg-white px-4 py-2 text-[13px] text-ink-secondary hover:bg-sidebar"
            :disabled="binding"
            @click="addOpen = false"
          >
            {{ t.common.cancel }}
          </button>
          <button
            type="button"
            class="rounded-control bg-primary px-4 py-2 text-[13px] font-medium text-white transition-colors hover:bg-primary-hover disabled:opacity-60"
            :disabled="binding || bindableOptions().length === 0"
            @click="confirmBind"
          >
            {{ binding ? t.bindings.binding : t.bindings.add_confirm }}
          </button>
        </div>
      </div>
    </template>
  </div>
</template>
