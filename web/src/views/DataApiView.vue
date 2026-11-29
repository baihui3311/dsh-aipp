<script setup lang="ts">
/**
 * 数据 API 管理页（043，挂 dataapi:manage）。
 * 列表：名称/code/来源/状态/参数/授权/调用数/最后调用/操作（审核·启停）。
 * 审核=action approve|reject；调试=以当前用户身份真实调用（行级过滤按人收敛直观可验）。
 */
import { onMounted, ref } from 'vue'
import { ApiError } from '../api/http'
import {
  debugDataApi, listDataApis, reviewDataApi, setDataApiEnabled, type DataApiDebugResult, type DataApiItem,
} from '../api/dataApi'
import { useToast } from '../composables/useToast'
import { fmtDateTime } from '../utils/format'
import PageHead from '../components/page/PageHead.vue'

const toast = useToast()

const items = ref<DataApiItem[]>([])
const loaded = ref(false)
const loading = ref(false)
const loadErrorCode = ref<number | null>(null)
const statusFilter = ref('')

const debugTarget = ref<DataApiItem | null>(null)
const debugResult = ref<DataApiDebugResult | null>(null)
const debugBusy = ref(false)

const STATUS_LABELS: Record<string, string> = {
  pending: '待审核', active: '已启用', disabled: '已停用', rejected: '已驳回',
}
const STATUS_CLASSES: Record<string, string> = {
  pending: 'bg-[#fff7ed] text-[#d97706]', active: 'bg-[#e8f7ee] text-[#12805c]',
  disabled: 'bg-[#f1f4f9] text-ink-secondary', rejected: 'bg-[#fef2f2] text-[#c0342b]',
}

async function fetchList(): Promise<void> {
  loading.value = true
  try {
    items.value = (await listDataApis()).items
    loaded.value = true
    loadErrorCode.value = null
  } catch (e) {
    loadErrorCode.value = e instanceof ApiError ? e.code : -1
  } finally {
    loading.value = false
  }
}

async function review(item: DataApiItem, action: 'approve' | 'reject'): Promise<void> {
  try {
    await reviewDataApi(item.id, action)
    toast.show(action === 'approve' ? '已通过并启用' : '已驳回', 'success')
    await fetchList()
  } catch (e) {
    toast.show(e instanceof ApiError ? e.message : '操作失败', 'error')
  }
}

async function toggle(item: DataApiItem): Promise<void> {
  try {
    await setDataApiEnabled(item.id, item.status !== 'active')
    await fetchList()
  } catch (e) {
    toast.show(e instanceof ApiError ? e.message : '操作失败', 'error')
  }
}

async function openDebug(item: DataApiItem): Promise<void> {
  debugTarget.value = item
  debugResult.value = null
  debugBusy.value = true
  try {
    debugResult.value = await debugDataApi(item.id, {})
  } catch (e) {
    toast.show(e instanceof ApiError ? `[${e.code}] ${e.message}` : '调试失败', 'error')
  } finally {
    debugBusy.value = false
  }
}

function sourceLabel(item: DataApiItem): string {
  return item.source_type === 'view'
    ? `视图 · ${item.view_name ?? item.view_id}`
    : `模板 · ${item.template_code ?? item.template_id}`
}

onMounted(fetchList)
</script>

<template>
  <div class="flex flex-1 flex-col overflow-hidden bg-white">
    <PageHead title="数据 API" desc="对话生成的数据接口登记与审核（按用户授权下发）">
      <template #meta>
        <span class="shrink-0 rounded-full bg-brand-weak px-2 py-0.5 text-[11px] font-semibold text-brand">dataapi:manage</span>
      </template>
      <select v-model="statusFilter" class="rounded-control border border-line bg-white px-2 py-1.5 text-[12px] text-ink outline-none">
        <option value="">全部状态</option>
        <option value="pending">待审核</option>
        <option value="active">已启用</option>
        <option value="disabled">已停用</option>
        <option value="rejected">已驳回</option>
      </select>
      <button
        type="button"
        class="rounded-control bg-primary px-3 py-1.5 text-[12px] font-semibold text-white hover:bg-primary-hover"
        @click="fetchList"
      >刷新</button>
    </PageHead>

    <div class="min-h-0 flex-1 overflow-auto px-6 py-4">
      <div v-if="loadErrorCode !== null" class="rounded-control border border-line bg-[#fef2f2] px-4 py-3 text-[13px] text-[#c0342b]">
        加载失败（{{ loadErrorCode }}）
        <button type="button" class="ml-2 text-brand underline" @click="fetchList">重试</button>
      </div>

      <table v-else class="tbl w-full border-collapse text-[12.5px]">
        <thead>
          <tr class="border-b border-line text-left text-ink-secondary">
            <th class="py-2 pr-3 font-medium">名称 / code</th>
            <th class="py-2 pr-3 font-medium">来源</th>
            <th class="py-2 pr-3 font-medium">状态</th>
            <th class="text-right py-2 pr-3 font-medium">参数</th>
            <th class="py-2 pr-3 font-medium">授权</th>
            <th class="py-2 pr-3 font-medium">调用</th>
            <th class="py-2 pr-3 font-medium">最后调用</th>
            <th class="py-2 pr-3 font-medium">操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="it in items.filter((x) => statusFilter === '' || x.status === statusFilter)" :key="it.id" class="border-b border-[#f1f3f8]">
            <td class="py-2.5 pr-3">
              <div class="font-semibold text-ink">{{ it.name }}</div>
              <div class="font-mono text-[11px] text-ink-faint">{{ it.code }} · {{ it.method }} {{ it.endpoint }}</div>
            </td>
            <td class="py-2.5 pr-3 text-ink-secondary">{{ sourceLabel(it) }}<div class="text-[11px] text-ink-faint">{{ it.datasource_name }}</div></td>
            <td class="py-2.5 pr-3">
              <span class="rounded-full px-2 py-0.5 text-[11px] font-semibold" :class="STATUS_CLASSES[it.status]">{{ STATUS_LABELS[it.status] }}</span>
            </td>
            <td class="text-right py-2.5 pr-3 text-ink-secondary">{{ it.params.length }}</td>
            <td class="py-2.5 pr-3 text-ink-secondary">{{ it.grant_count }} 人</td>
            <td class="py-2.5 pr-3 text-ink-secondary">{{ it.invoke_count }}</td>
            <td class="py-2.5 pr-3 text-[11.5px] text-ink-faint">{{ it.last_invoked_at ? fmtDateTime(it.last_invoked_at) : '—' }}</td>
            <td class="py-2.5 pr-3">
              <button v-if="it.status === 'pending'" type="button" class="mr-1 rounded-control border border-[#b7e3c6] px-2 py-1 text-[11.5px] text-[#12805c] hover:bg-[#e8f7ee]" @click="review(it, 'approve')">通过</button>
              <button v-if="it.status === 'pending'" type="button" class="mr-1 rounded-control border border-[#f3c4c0] px-2 py-1 text-[11.5px] text-[#c0342b] hover:bg-[#fef2f2]" @click="review(it, 'reject')">驳回</button>
              <button v-if="it.status === 'active'" type="button" class="mr-1 rounded-control border border-line px-2 py-1 text-[11.5px] text-ink-secondary hover:bg-[#f7f9fc]" @click="toggle(it)">停用</button>
              <button v-else-if="it.status === 'disabled'" type="button" class="mr-1 rounded-control border border-[#b7e3c6] px-2 py-1 text-[11.5px] text-[#12805c] hover:bg-[#e8f7ee]" @click="toggle(it)">启用</button>
              <button type="button" class="rounded-control border border-line px-2 py-1 text-[11.5px] text-ink-secondary hover:bg-[#f7f9fc]" @click="openDebug(it)">调试</button>
            </td>
          </tr>
          <tr v-if="loaded && items.length === 0">
            <td colspan="8" class="py-8 text-center text-ink-faint">暂无数据 API。可在「新建对话」中说「把某视图做成接口」生成。</td>
          </tr>
        </tbody>
      </table>

      <!-- 调试面板 -->
      <div v-if="debugTarget" class="mt-4 rounded-control border border-line bg-[#fbfcff] p-4">
        <div class="mb-2 flex items-center gap-2">
          <span class="text-[13px] font-semibold text-ink">调试：{{ debugTarget.name }}</span>
          <span class="text-[11px] text-ink-faint">以当前登录用户身份调用（{{ debugResult?.caller ?? '…' }}）</span>
          <button type="button" class="ml-auto text-[12px] text-ink-secondary underline" @click="debugTarget = null">关闭</button>
        </div>
        <div v-if="debugResult" class="overflow-auto rounded-control border border-line bg-white">
          <table class="tbl w-full border-collapse text-[12px]">
            <thead>
              <tr class="bg-[#f7f9fc] text-left text-ink-secondary">
                <th v-for="c in debugResult.columns" :key="c.name" class="px-3 py-1.5 font-medium">{{ c.name }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(row, i) in debugResult.rows.slice(0, 20)" :key="i" class="border-t border-[#f1f3f8]">
                <td v-for="(cell, j) in row" :key="j" class="px-3 py-1.5 text-ink">{{ cell }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <div v-else-if="debugBusy" class="text-[12px] text-ink-faint">调用中…</div>
      </div>
    </div>
  </div>
</template>
