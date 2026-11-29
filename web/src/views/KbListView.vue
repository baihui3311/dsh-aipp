<script setup lang="ts">
/**
 * 知识库列表页（迭代 7，路由 /dev/kb 静态路由仅登录校验；PRD §7.1）。
 * 第 15 期按设计稿 P08 功能页模板补齐：全部/我创建的页签、行首文档图标 + 副行（嵌入模型）、
 * 分块策略列（平台单值 config 口径）、操作列「打开 · 检索测试 · ⋯」（RowMenu 收溢出）、
 * TablePager 每页分页器（客户端切片，tab 计数在已取列表上精确）。
 * 基础行为不变：搜索防抖 / 琥珀横幅（模型未就绪 + 容量提示）/ 删除二次确认（40902 绑定数 toast）/
 * 首接口 40301 统一错误面板；越权直达菜单可见性由服务端 catalog 过滤（demo 天然不含）。
 * 页面文案全部来自 components/kb/texts.json（PRD §7.1 枚举，JSON 豁免硬编码扫描，白名单注释补记）。
 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ApiError, BIZ } from '../api/http'
import { deleteKbBase, listKbBases, restoreKbBase, purgeKbBase, toggleKbBase } from '../api/kb'
import { useAuthStore } from '../stores/auth'
import { getSystemStatus } from '../api/admin'
import { useToast } from '../composables/useToast'
import { kbDeleteBoundText, kbErrorText, kbTexts, kbToastText } from '../components/kb/kbShared'
import KbBaseFormDrawer from '../components/kb/KbBaseFormDrawer.vue'
import RowMenu, { type RowMenuItem } from '../components/common/RowMenu.vue'
import TablePager from '../components/common/TablePager.vue'
import PageHead from '../components/page/PageHead.vue'
import { fmtDateTime, fmtInt } from '../utils/format'
import type { KbBase } from '../types'

const router = useRouter()
const auth = useAuthStore()
const toast = useToast()
const t = kbTexts

const items = ref<KbBase[]>([])
const loaded = ref(false)
const loading = ref(false)
const loadErrorCode = ref<number | null>(null)
const keyword = ref('')

/** 页签：全部 / 我创建的（已共享/已归档无数据模型，依赖缺失不渲染，文档交代） */
const activeTab = ref<'all' | 'mine'>('all')
/** 分页（客户端切片：P08「每页」分页器；tab 计数在整表上算才准） */
const page = ref(1)
const size = ref(10)

/** 嵌入模型状态（null=未拉取/无权限拉取 → 横幅不显示） */
const embeddingReady = ref<boolean | null>(null)
/** 平台 chunk 总量（>8 万出容量提示条，PRD §7.1/N7） */
const totalChunks = ref<number | null>(null)
/** 平台分块策略（config 单值全库统一；40301 等拉不到时列显示 —） */
const chunkStrategy = ref<{ chunk_tokens: number; overlap: number } | null>(null)
const CAPACITY_HINT_THRESHOLD = 80000

/** 删除二次确认进行中的库 id */
const confirmingId = ref<number | null>(null)
const deleting = ref(false)

/** 抽屉态（null=关闭；'create' 新建；KbBase 编辑） */
const drawerBase = ref<KbBase | null>(null)
const drawerOpen = ref(false)

let searchTimer: number | undefined

/** 054/P3 回收站模式（仅 kb:manage）：列出软删墓碑行，恢复/彻底删除 */
const recycleMode = ref(false)
const restoringId = ref<number | null>(null)
const purgingId = ref<number | null>(null)
const canManageKb = computed(() => auth.hasPerm('kb:manage'))

async function fetchList(): Promise<void> {
  loading.value = true
  try {
    const res = await listKbBases(keyword.value, 1, 100, recycleMode.value)
    items.value = res.items
    loaded.value = true
    loadErrorCode.value = null
  } catch (e) {
    loadErrorCode.value = e instanceof ApiError ? e.code : -1
  } finally {
    loading.value = false
  }
}

function toggleRecycle(): void {
  recycleMode.value = !recycleMode.value
  void fetchList()
}

async function confirmRestore(base: KbBase): Promise<void> {
  if (restoringId.value !== null) return
  restoringId.value = base.id
  try {
    await restoreKbBase(base.id)
    toast.show(t.list.restore_success, 'success')
    await fetchList()
  } catch (e) {
    toast.show(kbToastText(e), 'error')
  } finally {
    restoringId.value = null
  }
}

async function confirmPurge(base: KbBase): Promise<void> {
  if (purgingId.value !== null) return
  purgingId.value = base.id
  try {
    await purgeKbBase(base.id)
    toast.show(t.list.purge_success, 'success')
    await fetchList()
  } catch (e) {
    toast.show(kbToastText(e), 'error')
  } finally {
    purgingId.value = null
  }
}

/** 模型状态与平台总量（system/status knowledge 区块；40301 静默——kb:manage 单点账号无 stats:read） */
async function fetchKnowledge(): Promise<void> {
  try {
    const status = await getSystemStatus()
    embeddingReady.value = status.knowledge?.embedding_model.status === 'ready'
    totalChunks.value = status.knowledge?.total_chunks ?? null
    chunkStrategy.value = status.knowledge?.chunk_strategy ?? null
  } catch {
    embeddingReady.value = null
    totalChunks.value = null
    chunkStrategy.value = null
  }
}

function onSearchInput(): void {
  window.clearTimeout(searchTimer)
  searchTimer = window.setTimeout(() => {
    page.value = 1
    void fetchList()
  }, 300)
}

/** 我创建的页签过滤（created_by 服务端建库时落 operator_id；种子库为 NULL 落在「全部」） */
const mineCount = computed<number>(() => {
  const uid = auth.user?.id
  if (uid === undefined) return 0
  return items.value.filter((b) => b.created_by === uid).length
})

const filtered = computed<KbBase[]>(() => {
  if (activeTab.value !== 'mine') return items.value
  const uid = auth.user?.id ?? null
  if (uid === null) return []
  return items.value.filter((b) => b.created_by === uid)
})

const paged = computed<KbBase[]>(() => {
  const start = (page.value - 1) * size.value
  return filtered.value.slice(start, start + size.value)
})

function onPagerChange(p: number, s: number): void {
  page.value = p
  size.value = s
}

function switchTab(tab: 'all' | 'mine'): void {
  if (activeTab.value === tab) return
  activeTab.value = tab
  page.value = 1
}

function openCreate(): void {
  drawerBase.value = null
  drawerOpen.value = true
}

function onSaved(): void {
  void fetchList()
  void fetchKnowledge()
}

function onManage(base: KbBase): void {
  void router.push(`/dev/kb/${base.id}`)
}

/** 检索测试：进详情页检索测试台标签页（KbDetailView 读 ?tab=search） */
function onSearchTest(base: KbBase): void {
  void router.push({ path: `/dev/kb/${base.id}`, query: { tab: 'search' } })
}

function rowMenuItems(base: KbBase): RowMenuItem[] {
  return [
    base.status === 'active'
      ? { key: 'disable', label: t.list.op_disable }
      : { key: 'enable', label: t.list.op_enable },
    { key: 'delete', label: t.list.op_delete, danger: true },
  ]
}

function onRowMenu(key: string, base: KbBase): void {
  if (key === 'disable' || key === 'enable') void onToggle(base)
  else if (key === 'delete') askDelete(base)
}

async function onToggle(base: KbBase): Promise<void> {
  const next = base.status === 'active' ? 'disabled' : 'active'
  try {
    await toggleKbBase(base.id, { status: next })
    toast.show(next === 'active' ? t.list.toggle_success_active : t.list.toggle_success_disabled, 'success')
    void fetchList()
  } catch (e) {
    toast.show(kbToastText(e), 'error')
  }
}

function askDelete(base: KbBase): void {
  confirmingId.value = base.id
}

async function confirmDelete(base: KbBase): Promise<void> {
  if (deleting.value) return
  deleting.value = true
  try {
    await deleteKbBase(base.id)
    confirmingId.value = null
    toast.show(t.list.delete_success, 'success')
    void fetchList()
    void fetchKnowledge()
  } catch (e) {
    // 40902 绑定中删库：toast 含绑定数（按 code 分支，禁按 message）
    if (e instanceof ApiError && e.code === BIZ.CONFLICT_RELATED) {
      toast.show(kbDeleteBoundText(e), 'error')
    } else {
      toast.show(kbToastText(e), 'error')
    }
  } finally {
    deleting.value = false
  }
}

onMounted(() => {
  // 加载失败由 loadErrorCode 驱动错误面板（含 40301 越权直达），无需 toast
  void fetchList()
  void fetchKnowledge()
})
</script>

<template>
  <div class="flex flex-1 flex-col overflow-hidden bg-white">
    <!-- 顶栏：标题 + 说明行 + 搜索 + 新建按钮（PRD §7.1） -->
    <PageHead :title="t.list.title" :desc="t.list.subtitle">
      <template #actions>
        <input
          v-if="loadErrorCode === null"
          v-model="keyword"
          type="text"
          :placeholder="t.list.search_placeholder"
          class="w-56 rounded-control border border-line px-3 py-2 text-[13px] text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
          @input="onSearchInput"
        />
        <button
          v-if="loadErrorCode === null"
          type="button"
          class="rounded-control bg-primary px-4 py-2 text-[13px] font-medium text-white transition-colors hover:bg-primary-hover"
          @click="openCreate"
        >
          {{ t.list.new_button }}
        </button>
        <button
          v-if="canManageKb"
          type="button"
          class="rounded-control border px-4 py-2 text-[13px] transition-colors"
          :class="recycleMode ? 'border-primary bg-primary-light text-primary' : 'border-line bg-white text-ink-secondary hover:border-primary hover:text-primary'"
          @click="toggleRecycle"
        >
          {{ recycleMode ? t.list.recycle_exit : t.list.recycle_enter }}
        </button>
      </template>
    </PageHead>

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
          <div class="text-body text-ink-secondary">{{ kbErrorText(loadErrorCode) }}</div>
          <button
            type="button"
            class="mt-4 rounded-control border border-line bg-white px-5 py-2 text-[13px] text-ink-secondary transition-colors hover:border-primary hover:text-primary"
            @click="fetchList"
          >
            {{ t.common.retry }}
          </button>
        </div>

        <template v-else>
          <!-- 琥珀色嵌入模型横幅（模型未就绪时，PRD §7.1） -->
          <div
            v-if="embeddingReady === false"
            class="rounded-control border border-[#f4d06f] bg-[#fffaeb] px-4 py-2.5 text-[12px] text-[#b25e09]"
          >
            {{ t.list.banner_model_not_ready }}
          </div>

          <!-- 容量提示条（平台 chunk 总量 >8 万，PRD §7.1/N7） -->
          <div
            v-if="totalChunks !== null && totalChunks > CAPACITY_HINT_THRESHOLD"
            class="rounded-control border border-[#f4d06f] bg-[#fffaeb] px-4 py-2.5 text-[12px] text-[#b25e09]"
          >
            {{ t.list.capacity_hint }}
          </div>

          <!-- 页签组（P08；已共享/已归档依赖共享/归档数据模型，未渲染） -->
          <div v-if="items.length > 0" class="flex items-center gap-1">
            <button
              type="button"
              class="rounded-control px-3 py-1.5 text-[13px] transition-colors"
              :class="activeTab === 'all' ? 'bg-primary-soft font-medium text-primary' : 'text-ink-secondary hover:bg-sidebar hover:text-ink'"
              @click="switchTab('all')"
            >
              {{ t.list.tab_all }} {{ items.length }}
            </button>
            <button
              type="button"
              class="rounded-control px-3 py-1.5 text-[13px] transition-colors"
              :class="activeTab === 'mine' ? 'bg-primary-soft font-medium text-primary' : 'text-ink-secondary hover:bg-sidebar hover:text-ink'"
              @click="switchTab('mine')"
            >
              {{ t.list.tab_mine }} {{ mineCount }}
            </button>
          </div>

          <!-- 空态 -->
          <div v-if="filtered.length === 0" class="py-20 text-center text-body text-ink-faint">
            {{ keyword.trim() === '' ? t.list.empty : t.list.empty_search }}
          </div>

          <!-- 知识库表格（P08 八列） -->
          <div v-else class="rounded-card border border-line">
            <table class="tbl w-full border-collapse text-[13px]">
              <thead>
                <tr class="bg-sidebar text-left text-[12px] text-ink-secondary">
                  <th class="px-4 py-2.5 font-medium">{{ t.list.col_name }}</th>
                  <th class="px-4 py-2.5 font-medium">{{ t.list.col_purpose }}</th>
                  <th class="px-4 py-2.5 font-medium">{{ t.list.col_chunk_strategy }}</th>
                  <th class="text-right w-20 px-4 py-2.5 font-medium">{{ t.list.col_doc_count }}</th>
                  <th class="text-right w-24 px-4 py-2.5 font-medium">{{ t.list.col_chunk_count }}</th>
                  <th class="w-20 px-4 py-2.5 font-medium">{{ t.list.col_status }}</th>
                  <th class="w-40 px-4 py-2.5 font-medium">{{ t.list.col_updated_at }}</th>
                  <th class="w-48 px-4 py-2.5 font-medium">{{ t.list.col_actions }}</th>
                </tr>
              </thead>
              <tbody>
                <template v-for="base in paged" :key="base.id">
                  <tr class="border-t border-line">
                    <td class="px-4 py-2.5">
                      <div class="flex items-center gap-2.5">
                        <span
                          class="flex h-8 w-8 shrink-0 items-center justify-center rounded-control bg-primary-soft text-ink-secondary"
                          aria-hidden="true"
                        >
                          <svg viewBox="0 0 20 20" class="h-4 w-4" fill="none" stroke="currentColor" stroke-width="1.5">
                            <path
                              d="M6 2.5h5.5L15 6v10a1.5 1.5 0 0 1-1.5 1.5h-7.5A1.5 1.5 0 0 1 4.5 16V4A1.5 1.5 0 0 1 6 2.5Z"
                              stroke-linejoin="round"
                            />
                            <path d="M11.5 2.5V6H15" stroke-linejoin="round" />
                            <path d="M7 10.5h6M7 13h4" stroke-linecap="round" />
                          </svg>
                        </span>
                        <div class="min-w-0">
                          <div class="truncate font-medium text-ink">{{ base.name }}</div>
                          <div class="truncate text-[12px] text-ink-faint">{{ base.embedding_model }}</div>
                        </div>
                      </div>
                    </td>
                    <td class="max-w-[220px] truncate px-4 py-2.5 text-ink-secondary">
                      {{ base.description ?? '—' }}
                    </td>
                    <td class="px-4 py-2.5 text-ink-secondary">
                      <template v-if="chunkStrategy">
                        {{ chunkStrategy.chunk_tokens }} / {{ chunkStrategy.overlap }} 重叠
                      </template>
                      <template v-else>—</template>
                    </td>
                    <td class="text-right px-4 py-2.5 text-ink">{{ fmtInt(base.doc_count) }}</td>
                    <td class="text-right px-4 py-2.5 text-ink">{{ fmtInt(base.chunk_count) }}</td>
                    <td class="px-4 py-2.5">
                      <span
                        class="rounded-full px-2 py-0.5 text-[11px] font-medium"
                        :class="
                          base.status === 'active'
                            ? 'bg-[#ecfdf3] text-[#12805c]'
                            : 'bg-muted text-ink-faint'
                        "
                      >
                        {{ base.status === 'active' ? t.list.status_active : t.list.status_disabled }}
                      </span>
                    </td>
                    <td class="px-4 py-2.5 text-[12px] text-ink-secondary">{{ fmtDateTime(base.updated_at) }}</td>
                    <td class="px-4 py-2.5">
                      <div class="flex items-center gap-1">
                        <button
                          type="button"
                          class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary"
                          @click="onManage(base)"
                        >
                          {{ t.list.op_open }}
                        </button>
                        <template v-if="recycleMode">
                          <button
                            type="button"
                            class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary disabled:opacity-50"
                            :disabled="restoringId === base.id"
                            @click="confirmRestore(base)"
                          >
                            {{ t.list.op_restore }}
                          </button>
                          <button
                            type="button"
                            class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-[#c0342b] disabled:opacity-50"
                            :disabled="purgingId === base.id"
                            @click="confirmPurge(base)"
                          >
                            {{ t.list.op_purge }}
                          </button>
                        </template>
                        <template v-else>
                        <button
                          type="button"
                          class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary"
                          @click="onSearchTest(base)"
                        >
                          {{ t.list.op_search_test }}
                        </button>
                        <RowMenu :items="rowMenuItems(base)" @select="(k: string) => onRowMenu(k, base)" />
                        </template>
                      </div>
                    </td>
                  </tr>
                  <!-- 删除二次确认（绑定中删除被 40902 拒绝时 toast 含绑定数，PRD §7.1） -->
                  <tr v-if="confirmingId === base.id" class="border-t border-line">
                    <td colspan="8" class="px-4 py-2">
                      <div class="flex items-center gap-3 rounded-control border border-[#f5c2c7] bg-[#fef2f2] px-3 py-2">
                        <span class="flex-1 text-[12px] text-[#c0342b]">{{ t.list.delete_confirm_text }}</span>
                        <button
                          type="button"
                          class="rounded-control bg-[#c0342b] px-3 py-1 text-[12px] font-medium text-white hover:bg-[#c0342b] disabled:opacity-60"
                          :disabled="deleting"
                          @click="confirmDelete(base)"
                        >
                          {{ deleting ? t.list.deleting : t.list.delete_confirm_yes }}
                        </button>
                        <button
                          type="button"
                          class="rounded-control border border-line bg-white px-3 py-1 text-[12px] text-ink-secondary hover:bg-sidebar"
                          @click="confirmingId = null"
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

          <!-- 每页分页器（P08；客户端切片，tab/关键词计数在整表上算） -->
          <TablePager
            v-if="filtered.length > 0"
            :total="filtered.length"
            :page="page"
            :size="size"
            :loading="loading"
            @change="onPagerChange"
          />
        </template>
      </div>
    </div>

    <!-- 新建抽屉（编辑入口在详情页头部，PRD §7.2） -->
    <KbBaseFormDrawer
      v-if="drawerOpen"
      :base="drawerBase"
      @close="drawerOpen = false"
      @saved="onSaved"
    />
  </div>
</template>
