<script setup lang="ts">
/**
 * 目录外壳（2026-10-16 能力目录改版，设计稿 §1「外壳」层定稿）：
 * PageHead（标题+说明+计数徽+主操作）→ 工具条（搜索 / 状态页签 / 下拉筛选 / 排序 / 卡片·表格切换）
 * → 列表区（`#cards` 或 `#table` 按 view 二选一渲染，同一份数据）→ TablePager。
 *
 * 纯展示件：不持有任何列表数据，过滤与分页由 useCatalog 在页面里算好后把 paged 交给插槽，
 * 所以「切换视图不换数据」是结构上成立的，不是靠同步。
 * 首次加载/错误面板也在壳里，页面只写 `loading` / `error-text` / `@retry`。
 */
import PageHead from '../page/PageHead.vue'
import TablePager from '../common/TablePager.vue'
import type { CatalogOptionDef, CatalogTabDef, CatalogView } from '../../composables/useCatalog'

const props = withDefaults(
  defineProps<{
    title: string
    desc?: string
    /** 标题右侧计数徽（如「已启用 31 · 待审核 4 · 共 43」） */
    meta?: string
    searchPlaceholder?: string
    tabs?: CatalogTabDef[]
    tabCounts?: Record<string, number>
    filterLabel?: string
    filterOptions?: CatalogOptionDef[]
    sortOptions?: CatalogOptionDef[]
    /** 关掉视图切换（本页只有一种渲染器时） */
    viewSwitch?: boolean
    loading?: boolean
    loadingText?: string
    errorText?: string
    retryText?: string
    emptyText?: string
    /**
     * 数据被服务端截断时的提示（技能/命令等页首接口单页上限 100，外壳的过滤与分页在前端，
     * 超出部分不可见也不能假装不存在）。传了文案就在工具条下方常驻一行，不传不渲染。
     */
    cappedText?: string
    /** 过滤后是否真的没有条目（与 total=0 区分：后者可能是被筛没了） */
    empty?: boolean
    total: number
    page?: number
    size?: number
    sizes?: number[]
  }>(),
  {
    viewSwitch: true,
    loading: false,
    loadingText: '加载中…',
    empty: false,
    page: 1,
    size: 12,
    sizes: () => [12, 24, 48],
  },
)

const emit = defineEmits<{ retry: []; 'update:page': [number]; 'update:size': [number] }>()

const keyword = defineModel<string>('keyword', { default: '' })
const tab = defineModel<string>('tab', { default: '' })
const filter = defineModel<string>('filter', { default: '' })
const sort = defineModel<string>('sort', { default: '' })
const view = defineModel<CatalogView>('view', { default: 'card' })

const showToolbar = () => !props.errorText && !props.loading
function onPage(p: number, s: number): void {
  emit('update:page', p)
  emit('update:size', s)
}
</script>

<template>
  <div class="flex flex-1 flex-col overflow-hidden bg-white">
    <PageHead :title="title" :desc="desc">
      <template v-if="$slots['head-tabs']" #tabs>
        <slot name="head-tabs" />
      </template>
      <template v-if="$slots.back" #back>
        <slot name="back" />
      </template>
      <template v-if="meta" #meta>
        <span class="cat-meta">{{ meta }}</span>
      </template>
      <slot name="actions" />
    </PageHead>

    <div class="cat-body min-h-0 flex-1 overflow-y-auto px-6 py-4">
      <!-- 工具条 -->
      <div v-if="showToolbar()" class="cat-bar">
        <div v-if="searchPlaceholder" class="cat-search">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><circle cx="11" cy="11" r="7" /><path d="M20 20l-3.5-3.5" /></svg>
          <input v-model="keyword" type="search" :placeholder="searchPlaceholder" class="cat-search__i" />
        </div>
        <div v-if="tabs?.length" class="cat-seg">
          <button
            v-for="t in tabs"
            :key="t.key"
            type="button"
            class="cat-seg__b"
            :class="{ 'is-on': tab === t.key }"
            @click="tab = t.key"
          >
            {{ t.label }}<span v-if="tabCounts && tabCounts[t.key] != null" class="cat-seg__n">{{ tabCounts[t.key] }}</span>
          </button>
        </div>
        <div class="flex-1"></div>
        <select v-if="filterOptions?.length" v-model="filter" class="cat-sel" :aria-label="filterLabel">
          <option v-for="o in filterOptions" :key="o.value" :value="o.value">{{ o.label }}</option>
        </select>
        <select v-if="sortOptions?.length" v-model="sort" class="cat-sel" aria-label="排序">
          <option v-for="o in sortOptions" :key="o.value" :value="o.value">{{ o.label }}</option>
        </select>
        <div v-if="viewSwitch" class="cat-vsw">
          <button
            type="button"
            class="cat-vsw__b"
            :class="{ 'is-on': view === 'card' }"
            aria-label="卡片视图"
            @click="view = 'card'"
          >
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="3" y="3" width="7" height="7" rx="1.5" /><rect x="14" y="3" width="7" height="7" rx="1.5" /><rect x="3" y="14" width="7" height="7" rx="1.5" /><rect x="14" y="14" width="7" height="7" rx="1.5" /></svg>
          </button>
          <button
            type="button"
            class="cat-vsw__b"
            :class="{ 'is-on': view === 'table' }"
            aria-label="表格视图"
            @click="view = 'table'"
          >
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><path d="M4 6h16M4 12h16M4 18h16" /></svg>
          </button>
        </div>
      </div>

      <slot name="under-bar" />

      <div v-if="cappedText" class="cat-capped">{{ cappedText }}</div>

      <!-- 状态区 -->
      <div v-if="loading && total === 0" class="cat-state">{{ loadingText }}</div>
      <div v-else-if="errorText" class="cat-state cat-state--err">
        <div>{{ errorText }}</div>
        <button type="button" class="cat-btn" @click="emit('retry')">{{ retryText ?? '重试' }}</button>
      </div>
      <div v-else-if="empty" class="cat-state">{{ emptyText }}</div>

      <!-- 列表区：同一份数据两种渲染器 -->
      <template v-else>
        <div v-if="view === 'card'" class="cat-grid">
          <slot name="cards" />
        </div>
        <div v-else class="flex-none overflow-hidden rounded-card border border-line">
          <slot name="table" />
        </div>
        <div v-if="total > size" class="cat-pager">
          <TablePager :total="total" :page="page" :size="size" :size-options="sizes" @change="onPage" />
        </div>
      </template>
    </div>
  </div>
</template>
