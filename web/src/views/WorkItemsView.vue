<script setup lang="ts">
/**
 * 工作项与准入管理页（2.1.74，dsh 对照 P1；路由 /dev/workitems，菜单挂 task:manage）。
 * 三页签：工单看板（work_item）/ 准入规则（admission_rule，mode 显式开闸）/
 * 影子决策（admission_log 的 would_accept 观测面）。
 * 文案本地常量（2.1.65 先例：绕开 i18n 表历史值）；开 auto 走二次确认。
 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useToast } from '../composables/useToast'
import {
  listAdmissionLog,
  listAdmissionRules,
  listWorkItems,
  setRuleMode,
  type AdmissionLogOut,
  type AdmissionRuleOut,
  type WorkItemOut,
} from '../api/workitems'

const router = useRouter()
const toast = useToast()

type TabKey = 'items' | 'rules' | 'log'
const tab = ref<TabKey>('items')
const tabs: { key: TabKey; label: string }[] = [
  { key: 'items', label: '工单看板' },
  { key: 'rules', label: '准入规则' },
  { key: 'log', label: '影子决策' },
]

const loading = ref(false)
const items = ref<WorkItemOut[]>([])
const rules = ref<AdmissionRuleOut[]>([])
const logs = ref<AdmissionLogOut[]>([])

const itemFilter = ref<'all' | 'open' | 'in_progress' | 'ended'>('all')
const filteredItems = computed(() =>
  itemFilter.value === 'all' ? items.value : items.value.filter((i) => i.status === itemFilter.value),
)

function fmtTime(iso: string | null): string {
  if (!iso) return '—'
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? iso : `${d.toLocaleDateString()} ${d.toLocaleTimeString()}`
}

const itemStatusText: Record<string, string> = {
  open: '待处理',
  in_progress: '执行中',
  ended: '已关单',
}
const outcomeText: Record<string, string> = {
  completed: '完成',
  closed: '关闭',
  dropped: '丢弃',
  failed: '失败',
}
function itemBadgeClass(w: WorkItemOut): string {
  if (w.status === 'open') return 'bg-[#fffbeb] text-[#b25e09]'
  if (w.status === 'in_progress') return 'bg-[#eef4fe] text-[#1558b0]'
  return w.outcome === 'completed' ? 'bg-[#ecfdf3] text-[#12805c]' : 'bg-[#fef2f2] text-[#c0342b]'
}
function logBadgeClass(l: AdmissionLogOut): string {
  if (l.decision === 'accept') return 'bg-[#ecfdf3] text-[#12805c]'
  return l.would_accept ? 'bg-[#eef4fe] text-[#1558b0]' : 'bg-[#f5f5f7] text-[#6e6e73]'
}
const modeText: Record<string, string> = {
  observe: '观察（影子决策）',
  auto: '自动接单',
  off: '停用',
}

async function load(): Promise<void> {
  loading.value = true
  try {
    const [a, b, c] = await Promise.all([
      listWorkItems({ limit: 200 }),
      listAdmissionRules(),
      listAdmissionLog({ limit: 100 }),
    ])
    items.value = a
    rules.value = b
    logs.value = c
  } catch {
    toast.show('加载失败，请重试', 'error')
  } finally {
    loading.value = false
  }
}

const switching = ref<number | null>(null)
async function onModeChange(rule: AdmissionRuleOut, mode: string): Promise<void> {
  if (mode === rule.mode) return
  if (
    mode === 'auto' &&
    !window.confirm(`确认把规则「${rule.name}」切到自动接单？切换后命中事件将建单并自动执行。`)
  ) {
    return
  }
  switching.value = rule.id
  try {
    await setRuleMode(rule.id, mode as AdmissionRuleOut['mode'])
    rule.mode = mode as AdmissionRuleOut['mode']
    toast.show('规则模式已更新（已落审计）', 'success')
  } catch {
    toast.show('模式切换失败', 'error')
  } finally {
    switching.value = null
  }
}

onMounted(() => {
  void load()
})
</script>

<template>
  <div class="mx-auto w-full max-w-[1080px] px-6 py-6">
    <!-- 头部 -->
    <div class="flex items-center gap-3">
      <button
        type="button"
        class="flex h-8 w-8 shrink-0 items-center justify-center rounded-full border border-line text-ink-secondary transition-colors hover:border-primary hover:text-primary"
        title="返回"
        @click="router.push('/dev/tasks')"
      >
        <svg viewBox="0 0 24 24" class="h-4 w-4" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M19 12H5M12 19l-7-7 7-7" /></svg>
      </button>
      <div class="min-w-0 flex-1">
        <h1 class="text-[17px] font-semibold text-ink">工作项与准入</h1>
        <p class="mt-0.5 text-[12px] text-ink-secondary">
          事件源 → 准入判定 → 工单执行；默认观察（影子决策只记不执行），开自动接单须逐条显式切换
        </p>
      </div>
      <button type="button" class="cat-btn" :disabled="loading" @click="load">刷新</button>
    </div>

    <!-- 页签 -->
    <div class="mt-4 flex items-center gap-1 border-b border-line">
      <button
        v-for="x in tabs"
        :key="x.key"
        type="button"
        class="rounded-t-lg px-4 py-2 text-[13px] transition-colors"
        :class="tab === x.key ? 'border-b-2 border-primary font-medium text-primary' : 'text-ink-secondary hover:text-primary'"
        @click="tab = x.key"
      >
        {{ x.label }}
      </button>
    </div>

    <!-- ① 工单看板 -->
    <div v-if="tab === 'items'" class="mt-4">
      <div class="flex items-center gap-1">
        <button
          v-for="(label, key) in { all: '全部', open: '待处理', in_progress: '执行中', ended: '已关单' }"
          :key="key"
          type="button"
          class="rounded-full px-3 py-1 text-[12px]"
          :class="itemFilter === key ? 'bg-ink text-white' : 'bg-sidebar text-ink-secondary hover:text-primary'"
          @click="itemFilter = key as typeof itemFilter"
        >
          {{ label }}
        </button>
      </div>
      <div class="mt-3 overflow-hidden rounded-xl border border-line bg-white">
        <div class="overflow-x-auto">
          <table class="tbl w-full min-w-[820px] border-collapse text-[13px]">
            <thead>
              <tr class="bg-sidebar text-left text-[12px] text-ink-secondary">
                <th class="w-14 px-4 py-2.5 font-medium">ID</th>
                <th class="w-24 px-4 py-2.5 font-medium">来源</th>
                <th class="px-4 py-2.5 font-medium">标题</th>
                <th class="w-20 px-4 py-2.5 font-medium">状态</th>
                <th class="w-24 px-4 py-2.5 font-medium">结果</th>
                <th class="w-28 px-4 py-2.5 font-medium">执行会话</th>
                <th class="w-40 px-4 py-2.5 font-medium">时间</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="w in filteredItems" :key="w.id" class="border-t border-line align-top">
                <td class="px-4 py-2.5 font-mono text-[12px] text-ink-secondary">{{ w.id }}</td>
                <td class="px-4 py-2.5 text-ink-secondary">{{ w.kind }}#{{ w.source_ref }}</td>
                <td class="px-4 py-2.5">
                  <div class="max-w-[420px] truncate" :title="w.title">{{ w.title }}</div>
                  <div v-if="w.summary" class="mt-0.5 max-w-[420px] truncate text-[11px] text-ink-faint" :title="w.summary">{{ w.summary }}</div>
                </td>
                <td class="px-4 py-2.5">
                  <span class="rounded-full px-2 py-0.5 text-[11px] font-medium" :class="itemBadgeClass(w)">
                    {{ itemStatusText[w.status] }}
                  </span>
                </td>
                <td class="px-4 py-2.5 text-ink-secondary">{{ w.outcome ? outcomeText[w.outcome] : '—' }}</td>
                <td class="px-4 py-2.5 font-mono text-[12px] text-ink-secondary">{{ w.session_id ?? '—' }}</td>
                <td class="px-4 py-2.5 font-mono text-[11px] text-ink-faint">{{ fmtTime(w.ended_at ?? w.created_at) }}</td>
              </tr>
              <tr v-if="filteredItems.length === 0">
                <td colspan="7" class="px-4 py-8 text-center text-[12px] text-ink-faint">
                  {{ loading ? '加载中…' : '暂无工单（事件源默认观察模式，不自动建单）' }}
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>

    <!-- ② 准入规则 -->
    <div v-else-if="tab === 'rules'" class="mt-4">
      <div class="overflow-hidden rounded-xl border border-line bg-white">
        <div class="overflow-x-auto">
          <table class="tbl w-full min-w-[760px] border-collapse text-[13px]">
            <thead>
              <tr class="bg-sidebar text-left text-[12px] text-ink-secondary">
                <th class="w-20 px-4 py-2.5 font-medium">事件源</th>
                <th class="px-4 py-2.5 font-medium">规则</th>
                <th class="px-4 py-2.5 font-medium">条件</th>
                <th class="w-14 px-4 py-2.5 font-medium">优先级</th>
                <th class="w-44 px-4 py-2.5 font-medium">模式</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="r in rules" :key="r.id" class="border-t border-line align-top">
                <td class="px-4 py-2.5 text-ink-secondary">{{ r.kind }}</td>
                <td class="px-4 py-2.5">{{ r.name }}<div class="text-[11px] text-ink-faint">#{{ r.id }}</div></td>
                <td class="px-4 py-2.5 font-mono text-[11px] text-ink-secondary">{{ r.match_json ?? '全部命中' }}</td>
                <td class="px-4 py-2.5 font-mono text-[12px] text-ink-secondary">{{ r.priority }}</td>
                <td class="px-4 py-2.5">
                  <select
                    class="rounded-control border border-line bg-white px-2 py-1 text-[12px] text-ink"
                    :value="r.mode"
                    :disabled="switching === r.id || !r.enabled"
                    @change="onModeChange(r, ($event.target as HTMLSelectElement).value)"
                  >
                    <option value="observe">{{ modeText.observe }}</option>
                    <option value="auto">{{ modeText.auto }}</option>
                    <option value="off">{{ modeText.off }}</option>
                  </select>
                  <div v-if="!r.enabled" class="mt-0.5 text-[11px] text-ink-faint">规则已停用</div>
                </td>
              </tr>
              <tr v-if="rules.length === 0">
                <td colspan="5" class="px-4 py-8 text-center text-[12px] text-ink-faint">暂无规则（无规则=fail-closed 一律忽略）</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
      <p class="mt-2 text-[11px] text-ink-faint">
        观察模式：命中只记录「本来会接」（见影子决策页签），不建单不执行；自动接单：命中即建工单并自动执行，请逐条评估后开启。
      </p>
    </div>

    <!-- ③ 影子决策 -->
    <div v-else class="mt-4">
      <div class="overflow-hidden rounded-xl border border-line bg-white">
        <div class="overflow-x-auto">
          <table class="tbl w-full min-w-[760px] border-collapse text-[13px]">
            <thead>
              <tr class="bg-sidebar text-left text-[12px] text-ink-secondary">
                <th class="w-40 px-4 py-2.5 font-medium">时间</th>
                <th class="w-28 px-4 py-2.5 font-medium">事件源</th>
                <th class="w-24 px-4 py-2.5 font-medium">判定</th>
                <th class="px-4 py-2.5 font-medium">理由</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="l in logs" :key="l.id" class="border-t border-line align-top">
                <td class="px-4 py-2.5 font-mono text-[11px] text-ink-faint">{{ fmtTime(l.created_at) }}</td>
                <td class="px-4 py-2.5 text-ink-secondary">{{ l.kind }}#{{ l.source_ref }}</td>
                <td class="px-4 py-2.5">
                  <span class="rounded-full px-2 py-0.5 text-[11px] font-medium" :class="logBadgeClass(l)">
                    {{ l.decision === 'accept' ? '接单' : l.would_accept ? '本来会接' : '忽略' }}
                  </span>
                </td>
                <td class="px-4 py-2.5 text-ink-secondary">{{ l.reason ?? '—' }}</td>
              </tr>
              <tr v-if="logs.length === 0">
                <td colspan="4" class="px-4 py-8 text-center text-[12px] text-ink-faint">暂无判定记录（事件源触发后在此可见）</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>
  </div>
</template>
