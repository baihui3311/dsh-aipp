<script setup lang="ts">
/**
 * SQL 模板管理面板（迭代 4 PRD 5.3；契约 7.5）：DS 卡片展开区的「SQL 模板」Tab 内容。
 * - 列表：编码 / 名称 / 说明 / 参数个数 / 状态 / 注册时间 / 操作（编辑·启停·删除）
 * - 启停：软状态位（停用后 run_template 工具清单不再含该模板）；删除：物理删除 + 二次确认（D4-15）
 * - 注册/编辑经 TemplateFormDrawer（注册五道关失败 40001 内联明细在抽屉内展示）
 * 文案全部来自 texts.json（UI 框架层常量，JSON 豁免硬编码扫描同 mock 数据口径）。
 */
import { ref } from 'vue'
import { ApiError } from '../../api/http'
import { dsErrorText, useDatasourceStore } from '../../stores/datasource'
import { useToast } from '../../composables/useToast'
import texts from './texts.json'
import type { SqlTemplate } from '../../types'

const store = useDatasourceStore()
const toast = useToast()
const t = texts

/** 删除二次确认进行中的模板 id */
const confirmingDeleteId = ref<number | null>(null)
const deleting = ref(false)
/** 启停切换进行中的模板 id */
const togglingId = ref<number | null>(null)

function formatTime(iso: string): string {
  const ts = new Date(iso).getTime()
  return Number.isNaN(ts) ? '' : new Date(ts).toLocaleString()
}

async function onToggleStatus(tpl: SqlTemplate): Promise<void> {
  if (togglingId.value !== null) return
  togglingId.value = tpl.id
  try {
    await store.toggleTplStatus(tpl)
    toast.show(tpl.status === 'active' ? t.templates.disable_success : t.templates.enable_success, 'success')
  } catch (e) {
    toast.show(dsErrorText(e instanceof ApiError ? e.code : -1), 'error')
  } finally {
    togglingId.value = null
  }
}

async function confirmDelete(tpl: SqlTemplate): Promise<void> {
  if (deleting.value) return
  deleting.value = true
  try {
    await store.removeTemplate(tpl.id)
    confirmingDeleteId.value = null
    toast.show(t.templates.delete_success, 'success')
  } catch (e) {
    toast.show(dsErrorText(e instanceof ApiError ? e.code : -1), 'error')
  } finally {
    deleting.value = false
  }
}
</script>

<template>
  <div class="rounded-card border border-line bg-sidebar/60 p-3">
    <!-- 面板头：标题 + 注册按钮 -->
    <div class="flex items-center gap-3">
      <span class="text-[13px] font-medium text-ink">{{ t.templates.title }}</span>
      <div class="flex-1"></div>
      <button
        type="button"
        class="rounded-control bg-primary px-3 py-1.5 text-[12px] font-medium text-white transition-colors hover:bg-primary-hover"
        @click="store.openTplCreate()"
      >
        {{ t.templates.btn_register }}
      </button>
    </div>

    <!-- 加载态 -->
    <div v-if="store.templatesLoading" class="py-6 text-center text-[12px] text-ink-faint">
      {{ t.templates.loading }}
    </div>

    <!-- 空态 -->
    <div v-else-if="store.templates.length === 0" class="py-6 text-center text-[12px] text-ink-faint">
      {{ t.templates.empty }}
    </div>

    <!-- 模板表格 -->
    <div v-else class="mt-2 overflow-x-auto">
      <table class="w-full border-collapse text-[12px]">
        <thead>
          <tr class="text-left text-ink-faint">
            <th class="px-2 py-1.5 font-medium">{{ t.templates.col_code }}</th>
            <th class="px-2 py-1.5 font-medium">{{ t.templates.col_name }}</th>
            <th class="px-2 py-1.5 font-medium">{{ t.templates.col_description }}</th>
            <th class="px-2 py-1.5 font-medium">{{ t.templates.col_params }}</th>
            <th class="px-2 py-1.5 font-medium">{{ t.templates.col_status }}</th>
            <th class="px-2 py-1.5 font-medium">{{ t.templates.col_created_at }}</th>
            <th class="px-2 py-1.5 font-medium">{{ t.templates.col_actions }}</th>
          </tr>
        </thead>
        <tbody>
          <template v-for="tpl in store.templates" :key="tpl.id">
            <tr class="border-t border-line text-ink">
              <td class="px-2 py-2 font-mono">{{ tpl.code }}</td>
              <td class="px-2 py-2">{{ tpl.name }}</td>
              <td class="max-w-[180px] truncate px-2 py-2 text-ink-secondary" :title="tpl.description ?? ''">
                {{ tpl.description ?? '-' }}
              </td>
              <td class="px-2 py-2">{{ tpl.params.length }}{{ t.templates.params_unit }}</td>
              <td class="px-2 py-2">
                <span
                  class="rounded-full px-2 py-0.5 text-[11px]"
                  :class="tpl.status === 'active' ? 'bg-[#ecfdf3] text-[#12805c]' : 'bg-muted text-ink-faint'"
                >
                  {{ tpl.status === 'active' ? t.templates.status_active : t.templates.status_disabled }}
                </span>
              </td>
              <td class="whitespace-nowrap px-2 py-2 text-ink-faint">{{ formatTime(tpl.created_at) }}</td>
              <td class="whitespace-nowrap px-2 py-2">
                <button
                  type="button"
                  class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-white hover:text-primary"
                  @click="store.openTplEdit(tpl)"
                >
                  {{ t.templates.btn_edit }}
                </button>
                <button
                  type="button"
                  class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-white hover:text-primary disabled:opacity-50"
                  :disabled="togglingId === tpl.id"
                  @click="onToggleStatus(tpl)"
                >
                  {{ tpl.status === 'active' ? t.templates.btn_disable : t.templates.btn_enable }}
                </button>
                <button
                  type="button"
                  class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-white hover:text-[#c0342b]"
                  @click="confirmingDeleteId = tpl.id"
                >
                  {{ t.templates.btn_delete }}
                </button>
              </td>
            </tr>
            <!-- 删除二次确认行 -->
            <tr v-if="confirmingDeleteId === tpl.id">
              <td colspan="7" class="px-2 py-2">
                <div class="flex items-center gap-3 rounded-control border border-[#f5c2c7] bg-[#fef2f2] px-3 py-2">
                  <span class="flex-1 text-[12px] text-[#c0342b]">{{ t.templates.delete_confirm_text }}</span>
                  <button
                    type="button"
                    class="rounded-control bg-[#c0342b] px-3 py-1 text-[12px] font-medium text-white hover:bg-[#c0342b] disabled:opacity-60"
                    :disabled="deleting"
                    @click="confirmDelete(tpl)"
                  >
                    {{ deleting ? t.templates.deleting : t.templates.delete_confirm_yes }}
                  </button>
                  <button
                    type="button"
                    class="rounded-control border border-line bg-white px-3 py-1 text-[12px] text-ink-secondary hover:bg-sidebar"
                    @click="confirmingDeleteId = null"
                  >
                    {{ t.templates.delete_confirm_no }}
                  </button>
                </div>
              </td>
            </tr>
          </template>
        </tbody>
      </table>
    </div>
  </div>
</template>
