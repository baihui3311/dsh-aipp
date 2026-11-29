<script setup lang="ts">
/**
 * 系统设置页（迭代 10，R10-09；PRD §7.4，契约 §7.6，挂 config:manage）。
 * - 分组 Tab + 每行：键名/描述/按 value_type 渲染控件（ConfigValueField）/[保存]/行尾最近修改人与时间
 * - 保存即热生效：PUT 成功 → toast → 再拉取分组（改值→toast→再拉取新值闭环）；40001 行内红字直显服务端明细
 * - 新建配置键抽屉（重键 40901 内联）；删除行内二次确认（管控 4 键 40001 toast 直显）
 * - security policy 互链卡（/sys/security）；越权直达 40301 → 统一错误面板 + 重试
 * 页面文案全部来自 components/sysconfig/texts.json（JSON 豁免硬编码扫描，同 kb 口径）。
 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ApiError } from '../api/http'
import { deleteConfig, listConfigs, updateConfig } from '../api/sysconfig'
import ConfigCreateDrawer from '../components/sysconfig/ConfigCreateDrawer.vue'
import ConfigValueField from '../components/sysconfig/ConfigValueField.vue'
import { sysconfigErrorText, sysconfigGroupLabel, sysconfigKeyHint, sysconfigTexts, sysconfigToastText } from '../components/sysconfig/sysconfigShared'
import { useToast } from '../composables/useToast'
import { fmtDateTime } from '../utils/format'
import type { ConfigGroup, ConfigItem } from '../types'
import PageHead from '../components/page/PageHead.vue'

const router = useRouter()
const toast = useToast()
const t = sysconfigTexts

const groups = ref<ConfigGroup[]>([])
const activeGroup = ref('')
const loaded = ref(false)
const loading = ref(false)
const loadErrorCode = ref<number | null>(null)

/** 行内编辑值（`${group}/${key}` → 字符串模型） */
const editValues = ref<Record<string, string>>({})
/** 行内错误（40001 服务端明细） */
const rowErrors = ref<Record<string, string>>({})
const savingKey = ref<string | null>(null)

/** 删除二次确认进行中的行标识 */
const confirmingKey = ref<string | null>(null)
const deleting = ref(false)

const drawerOpen = ref(false)

const activeItems = computed<ConfigItem[]>(() => {
  const g = groups.value.find((x) => x.group_code === activeGroup.value)
  return g ? g.items : []
})

function rowId(group: string, key: string): string {
  return `${group}/${key}`
}

/** 拉取分组并同步行内编辑模型（保存后再拉取新值同走本函数） */
async function fetchGroups(): Promise<void> {
  loading.value = true
  try {
    const res = await listConfigs()
    groups.value = res
    const values: Record<string, string> = {}
    for (const g of res) {
      for (const item of g.items) values[rowId(g.group_code, item.cfg_key)] = item.cfg_value
    }
    editValues.value = values
    rowErrors.value = {}
    if (!res.some((g) => g.group_code === activeGroup.value)) {
      activeGroup.value = res.length > 0 ? res[0].group_code : ''
    }
    loaded.value = true
    loadErrorCode.value = null
  } catch (e) {
    loadErrorCode.value = e instanceof ApiError ? e.code : -1
  } finally {
    loading.value = false
  }
}

/** 保存单行：json 本地预校验 → PUT → toast → 再拉取（热生效闭环） */
async function onSave(group: string, item: ConfigItem): Promise<void> {
  const id = rowId(group, item.cfg_key)
  if (savingKey.value !== null) return
  const value = editValues.value[id] ?? ''
  if (item.value_type === 'json') {
    try {
      JSON.parse(value)
    } catch {
      rowErrors.value = { ...rowErrors.value, [id]: t.view.json_invalid }
      return
    }
  }
  savingKey.value = id
  try {
    await updateConfig(group, item.cfg_key, { cfg_value: value })
    toast.show(t.view.save_success, 'success')
    void fetchGroups()
  } catch (e) {
    // 40001 类型校验：行内红字直显服务端明细；其余错误码 toast
    if (e instanceof ApiError && e.code === 40001) {
      rowErrors.value = { ...rowErrors.value, [id]: e.message }
    } else {
      toast.show(sysconfigToastText(e), 'error')
    }
  } finally {
    savingKey.value = null
  }
}

function askDelete(group: string, item: ConfigItem): void {
  confirmingKey.value = rowId(group, item.cfg_key)
}

async function confirmDelete(group: string, item: ConfigItem): Promise<void> {
  if (deleting.value) return
  deleting.value = true
  try {
    await deleteConfig(group, item.cfg_key)
    confirmingKey.value = null
    toast.show(t.view.delete_success, 'success')
    void fetchGroups()
  } catch (e) {
    // 管控键禁删 40001：toast 直显服务端明细
    toast.show(sysconfigToastText(e), 'error')
  } finally {
    deleting.value = false
  }
}

function onSaved(): void {
  void fetchGroups()
}

function gotoSecurity(): void {
  void router.push('/sys/security')
}

onMounted(() => {
  // 加载失败由 loadErrorCode 驱动错误面板（含 40301 越权直达），无需 toast
  void fetchGroups()
})
</script>

<template>
  <div class="flex flex-1 flex-col overflow-hidden bg-white">
    <!-- 顶栏：标题 + 说明 + 新建按钮（PRD §7.4） -->
    <PageHead :title="t.view.title" :desc="t.view.subtitle">
        <button
          v-if="loadErrorCode === null"
          type="button"
          class="rounded-control bg-primary px-4 py-2 text-[13px] font-medium text-white transition-colors hover:bg-primary-hover"
          @click="drawerOpen = true"
        >
          {{ t.view.new_button }}
        </button>
    </PageHead>

    <!-- 分组 Tab -->
    <div v-if="loadErrorCode === null && groups.length > 0" class="flex items-center gap-1 border-b border-line px-6">
      <button
        v-for="g in groups"
        :key="g.group_code"
        type="button"
        class="border-b-2 px-4 py-2.5 text-[13px] transition-colors"
        :class="
          activeGroup === g.group_code
            ? 'border-primary font-medium text-primary'
            : 'border-transparent text-ink-secondary hover:text-ink'
        "
        @click="activeGroup = g.group_code"
      >
        {{ sysconfigGroupLabel(g.group_code) }}
      </button>
    </div>

    <div class="min-h-0 flex-1 overflow-y-auto px-6 py-4">
      <div class="flex w-full flex-col gap-3">
        <!-- 首次加载 -->
        <div v-if="loading && !loaded" class="py-16 text-center text-body text-ink-faint">
          {{ t.common.loading }}
        </div>

        <!-- 首接口失败统一错误面板（40301 越权直达 / 网络异常等） -->
        <div
          v-else-if="loadErrorCode !== null"
          class="flex flex-col items-center rounded-card border border-line bg-sidebar py-16"
        >
          <div class="text-body text-ink-secondary">{{ sysconfigErrorText(loadErrorCode) }}</div>
          <button
            type="button"
            class="mt-4 rounded-control border border-line bg-white px-5 py-2 text-[13px] text-ink-secondary transition-colors hover:border-primary hover:text-primary"
            @click="fetchGroups"
          >
            {{ t.common.retry }}
          </button>
        </div>

        <template v-else>
          <!-- 空态 -->
          <div v-if="activeItems.length === 0" class="py-20 text-center text-body text-ink-faint">
            {{ t.view.empty_group }}
          </div>

          <!-- 配置项表格（键名与描述 / 值控件 / 最近修改 / 操作） -->
          <div v-else class="rounded-card border border-line">
            <table class="tbl w-full border-collapse text-[13px]">
              <thead>
                <tr class="bg-sidebar text-left text-[12px] text-ink-secondary">
                  <th class="px-4 py-2.5 font-medium">{{ t.view.col_key }}</th>
                  <th class="w-[340px] px-4 py-2.5 font-medium">{{ t.view.col_value }}</th>
                  <th class="w-44 px-4 py-2.5 font-medium">{{ t.view.col_updated }}</th>
                  <th class="w-28 px-4 py-2.5 font-medium">{{ t.view.col_actions }}</th>
                </tr>
              </thead>
              <tbody>
                <template v-for="item in activeItems" :key="item.cfg_key">
                  <tr class="border-t border-line">
                    <td class="px-4 py-2.5">
                      <div class="font-medium text-ink">{{ item.cfg_key }}</div>
                      <div
                        v-if="sysconfigKeyHint(item.cfg_key) || item.description"
                        class="mt-0.5 max-w-[280px] text-[11px] text-ink-faint"
                      >
                        {{ sysconfigKeyHint(item.cfg_key) || item.description }}
                      </div>
                      <div class="mt-0.5 text-[11px] text-ink-faint">{{ item.value_type }}</div>
                    </td>
                    <td class="px-4 py-2.5">
                      <ConfigValueField
                        v-model="editValues[rowId(activeGroup, item.cfg_key)]"
                        :value-type="item.value_type"
                      />
                      <!-- 说明列常驻（设计稿 P19：避免运维猜键义）——无内置说明时退到
                           后端 description，两者都空则显式标「未配置说明」，不留空行 -->
                      <div class="mt-1 text-[11px] leading-4 text-ink-faint">
                        说明：{{ sysconfigKeyHint(item.cfg_key) || item.description || t.view.no_hint }}
                      </div>
                      <div v-if="rowErrors[rowId(activeGroup, item.cfg_key)]" class="mt-1 text-[12px] text-[#c0342b]">
                        {{ rowErrors[rowId(activeGroup, item.cfg_key)] }}
                      </div>
                    </td>
                    <td class="px-4 py-2.5 text-[12px] text-ink-secondary">
                      <div>{{ fmtDateTime(item.updated_at) }}</div>
                      <div class="text-ink-faint">#{{ item.updated_by ?? '—' }}</div>
                    </td>
                    <td class="px-4 py-2.5">
                      <div class="flex items-center gap-1">
                        <button
                          type="button"
                          class="rounded-control bg-primary px-3 py-1 text-[12px] font-medium text-white transition-colors hover:bg-primary-hover disabled:opacity-60"
                          :disabled="savingKey !== null"
                          @click="onSave(activeGroup, item)"
                        >
                          {{ savingKey === rowId(activeGroup, item.cfg_key) ? t.common.saving : t.common.save }}
                        </button>
                        <button
                          type="button"
                          class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-[#c0342b]"
                          @click="askDelete(activeGroup, item)"
                        >
                          {{ t.view.op_delete }}
                        </button>
                      </div>
                    </td>
                  </tr>
                  <!-- 删除二次确认（管控键被 40001 拒绝时 toast 直显服务端明细） -->
                  <tr v-if="confirmingKey === rowId(activeGroup, item.cfg_key)" class="border-t border-line">
                    <td colspan="4" class="px-4 py-2">
                      <div class="flex items-center gap-3 rounded-control border border-[#f5c2c7] bg-[#fef2f2] px-3 py-2">
                        <span class="flex-1 text-[12px] text-[#c0342b]">{{ t.view.delete_confirm_text }}</span>
                        <button
                          type="button"
                          class="rounded-control bg-[#c0342b] px-3 py-1 text-[12px] font-medium text-white hover:bg-[#c0342b] disabled:opacity-60"
                          :disabled="deleting"
                          @click="confirmDelete(activeGroup, item)"
                        >
                          {{ t.view.delete_confirm_yes }}
                        </button>
                        <button
                          type="button"
                          class="rounded-control border border-line bg-white px-3 py-1 text-[12px] text-ink-secondary hover:bg-sidebar"
                          :disabled="deleting"
                          @click="confirmingKey = null"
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

          <!-- security policy 互链卡（PRD §7.4） -->
          <div class="flex items-center gap-3 rounded-card border border-line bg-sidebar px-5 py-4">
            <div class="flex-1">
              <div class="text-body font-medium text-ink">{{ t.view.security_card_title }}</div>
              <div class="mt-0.5 text-[12px] text-ink-secondary">{{ t.view.security_card_text }}</div>
            </div>
            <button
              type="button"
              class="rounded-control border border-line bg-white px-4 py-2 text-[13px] text-ink-secondary transition-colors hover:border-primary hover:text-primary"
              @click="gotoSecurity"
            >
              {{ t.view.security_card_button }}
            </button>
          </div>
        </template>
      </div>
    </div>

    <!-- 新建配置键抽屉 -->
    <ConfigCreateDrawer v-if="drawerOpen" @close="drawerOpen = false" @saved="onSaved" />
  </div>
</template>
