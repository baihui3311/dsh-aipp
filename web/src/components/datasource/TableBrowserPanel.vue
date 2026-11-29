<script setup lang="ts">
/**
 * 数据表浏览面板（2026-09-10 表直查；免注册视图直读表）。
 * - 模式：全部=全库表清单（sys.tables 实连目标库）；局部=已注册表白名单（table-regs）
 * - 局部注册：「选择数据表」弹窗（TablePickDialog）勾选保存（PUT 全量替换）
 * - 预览：复用预览弹窗表名模式（OBJECT_ID 实名核验/TOP 强制/15s 熔断服务端收口）
 * 文案全部来自 texts.json（UI 框架层常量，JSON 豁免硬编码扫描同 mock 数据口径）。
 */
import { computed, onMounted, ref } from 'vue'
import { ApiError } from '../../api/http'
import { dsErrorText, useDatasourceStore } from '../../stores/datasource'
import { useToast } from '../../composables/useToast'
import texts from './texts.json'
import TablePickDialog from './TablePickDialog.vue'
import type { DsTableItem } from '../../types'

const store = useDatasourceStore()
const toast = useToast()
const t = texts

const keyword = ref('')
const pickOpen = ref(false)

/** 全库表名 → 行数（局部模式回填行数估计；大小写不敏感对齐 SQL Server 标识符） */
const tablesByName = computed(() => {
  const map = new Map<string, number | null>()
  for (const x of store.tables) map.set(x.name.toLowerCase(), x.row_count)
  return map
})

/** 当前模式展示清单：全部=store.tables；局部=注册清单映射回表行（无行数资料显示 -） */
const displayTables = computed<DsTableItem[]>(() => {
  if (store.tablesMode === 'all') return store.tables
  return store.tableRegs.map((r) => ({
    name: r.table_name,
    table_type: 'BASE TABLE',
    row_count: tablesByName.value.get(r.table_name.toLowerCase()) ?? null,
  }))
})

const filtered = computed(() => {
  const kw = keyword.value.trim().toLowerCase()
  if (!kw) return displayTables.value
  return displayTables.value.filter((x) => x.name.toLowerCase().includes(kw))
})

function rowCount(n: number | null): string {
  return n === null ? '-' : n.toLocaleString()
}

function emptyText(): string {
  if (store.tablesMode === 'local') return t.tables.local_empty
  return store.tables.length === 0 ? t.tables.empty : t.tables.filter_empty
}

async function refresh(): Promise<void> {
  try {
    if (store.tablesMode === 'local') {
      await store.fetchTableRegs()
    } else {
      await store.fetchTables()
    }
  } catch (e) {
    toast.show(dsErrorText(e instanceof ApiError ? e.code : -1), 'error')
  }
}

async function setMode(mode: 'all' | 'local'): Promise<void> {
  try {
    await store.setTablesMode(mode)
  } catch (e) {
    toast.show(dsErrorText(e instanceof ApiError ? e.code : -1), 'error')
  }
}

function onPreview(name: string): void {
  if (store.viewsForId === null) return
  store.openTablePreview(store.viewsForId, name)
}

onMounted(() => {
  void refresh()
})
</script>

<template>
  <div class="rounded-card border border-line bg-sidebar/60 p-3">
    <!-- 面板头：标题 + 名称过滤 + 计数 + 全部/局部 + 选择/刷新 -->
    <div class="flex items-center gap-3">
      <span class="text-[13px] font-medium text-ink">{{ t.tables.title }}</span>
      <input
        v-model="keyword"
        type="text"
        :placeholder="t.tables.search_placeholder"
        class="w-52 rounded-control border border-line bg-white px-3 py-1.5 text-[12px] text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
      />
      <span class="text-[11px] text-ink-faint">{{ t.tables.count_prefix }}{{ filtered.length }}{{ t.tables.count_suffix }}</span>
      <div class="flex-1"></div>
      <!-- 全部/局部 分段切换 -->
      <div class="flex overflow-hidden rounded-control border border-line">
        <button
          type="button"
          class="px-3 py-1.5 text-[12px] transition-colors"
          :class="store.tablesMode === 'all' ? 'bg-primary text-white' : 'bg-white text-ink-secondary hover:bg-sidebar'"
          @click="setMode('all')"
        >
          {{ t.tables.mode_all }}
        </button>
        <button
          type="button"
          class="px-3 py-1.5 text-[12px] transition-colors"
          :class="store.tablesMode === 'local' ? 'bg-primary text-white' : 'bg-white text-ink-secondary hover:bg-sidebar'"
          @click="setMode('local')"
        >
          {{ t.tables.mode_local }}
        </button>
      </div>
      <button
        v-if="store.tablesMode === 'local'"
        type="button"
        class="rounded-control border border-line bg-white px-3 py-1.5 text-[12px] text-ink-secondary transition-colors hover:border-primary hover:text-primary"
        @click="pickOpen = true"
      >
        {{ t.tables.btn_pick }}
      </button>
      <button
        type="button"
        class="rounded-control border border-line bg-white px-3 py-1.5 text-[12px] text-ink-secondary transition-colors hover:border-primary hover:text-primary"
        :disabled="store.tablesMode === 'all' ? store.tablesLoading : store.tableRegsLoading"
        @click="refresh"
      >
        {{ store.tablesMode === 'all'
          ? (store.tablesLoading ? t.tables.loading : t.tables.btn_refresh)
          : (store.tableRegsLoading ? t.tables.loading : t.tables.btn_refresh) }}
      </button>
    </div>
    <div class="mt-1 text-[11px] text-ink-faint">{{ t.tables.hint }}</div>

    <!-- 加载态（局部模式看注册清单加载） -->
    <div
      v-if="store.tablesMode === 'all' ? store.tablesLoading : store.tableRegsLoading"
      class="py-6 text-center text-[12px] text-ink-faint"
    >
      {{ t.tables.loading }}
    </div>

    <!-- 空态 -->
    <div v-else-if="filtered.length === 0" class="py-6 text-center text-[12px] text-ink-faint">
      {{ emptyText() }}
    </div>

    <!-- 表清单 -->
    <div v-else class="mt-2 max-h-[360px] overflow-auto">
      <table class="w-full border-collapse text-[12px]">
        <thead class="sticky top-0 bg-sidebar/60">
          <tr class="text-left text-ink-faint">
            <th class="px-2 py-1.5 font-medium">{{ t.tables.col_name }}</th>
            <th class="px-2 py-1.5 font-medium">{{ t.tables.col_type }}</th>
            <th class="px-2 py-1.5 font-medium">{{ t.tables.col_rows }}</th>
            <th class="px-2 py-1.5 font-medium">{{ t.tables.col_actions }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="item in filtered" :key="item.name" class="border-t border-line text-ink">
            <td class="px-2 py-2 font-mono">{{ item.name }}</td>
            <td class="px-2 py-2 text-ink-secondary">{{ item.table_type }}</td>
            <td class="px-2 py-2 text-ink-secondary">{{ rowCount(item.row_count) }}</td>
            <td class="whitespace-nowrap px-2 py-2">
              <button
                type="button"
                class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-white hover:text-primary"
                @click="onPreview(item.name)"
              >
                {{ t.tables.btn_preview }}
              </button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <!-- 局部注册选择弹窗 -->
    <TablePickDialog v-if="pickOpen" @close="pickOpen = false" />
  </div>
</template>
