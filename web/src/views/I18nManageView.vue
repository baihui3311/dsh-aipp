<script setup lang="ts">
/**
 * 多语言管理页（042，/sys/i18n，i18n:manage 闸）：
 * 命名空间页签 + 条目表格（键/中文/英文/来源）+ 行内编辑抽屉 +
 * 缺失英文过滤 + 关键字搜索 + Excel 批量导入 + 菜单种子同步。
 * 编辑走 PUT /i18n/entry（source 置 manual）；导入走 multipart（同 sysCatalog 先例）。
 */
import { computed, onMounted, ref } from 'vue'
import { ApiError } from '../api/http'
import {
  importI18n,
  listI18nEntries,
  listI18nNamespaces,
  seedI18nMenus,
  upsertI18nEntry,
  type I18nEntryItem,
} from '../api/i18n'
import { useToast } from '../composables/useToast'
import PageHead from '../components/page/PageHead.vue'

const toast = useToast()

const namespaces = ref<Array<{ ns: string; count: number }>>([])
const nsFilter = ref('')
const keyword = ref('')
const missingOnly = ref(false)
const page = ref(1)
const size = 20
const total = ref(0)
const items = ref<I18nEntryItem[]>([])
const loading = ref(false)
const loaded = ref(false)
const errorCode = ref<number | null>(null)

const nsTabs = computed(() => [{ ns: '', count: 0 }, ...namespaces.value])

function nsLabel(ns: string): string {
  if (ns === '') return '全部'
  if (ns === 'menu') return '菜单'
  return ns
}

async function loadNamespaces(): Promise<void> {
  try {
    namespaces.value = (await listI18nNamespaces()).items
  } catch {
    namespaces.value = []
  }
}

async function load(): Promise<void> {
  loading.value = true
  errorCode.value = null
  try {
    const d = await listI18nEntries({
      ns: nsFilter.value || undefined,
      q: keyword.value || undefined,
      missing_locale: missingOnly.value ? 'en-US' : undefined,
      page: page.value,
      size,
    })
    items.value = d.items
    total.value = d.total
    loaded.value = true
  } catch (e) {
    errorCode.value = e instanceof ApiError ? e.code : -1
  } finally {
    loading.value = false
  }
}

function onTab(ns: string): void {
  nsFilter.value = ns
  page.value = 1
  void load()
}

function onSearch(): void {
  page.value = 1
  void load()
}

function toggleMissing(): void {
  missingOnly.value = !missingOnly.value
  page.value = 1
  void load()
}

function prevPage(): void {
  if (page.value > 1) {
    page.value -= 1
    void load()
  }
}
function nextPage(): void {
  if (page.value * size < total.value) {
    page.value += 1
    void load()
  }
}

// ---------- 种子同步 ----------
const seeding = ref(false)
async function onSeed(): Promise<void> {
  if (seeding.value) return
  seeding.value = true
  try {
    const d = await seedI18nMenus()
    toast.show(`菜单/分类名称种子同步完成（新增 ${d.added} 条）`, 'success')
    await Promise.all([loadNamespaces(), load()])
  } catch (e) {
    toast.show(e instanceof ApiError ? e.message : '种子同步失败', 'error')
  } finally {
    seeding.value = false
  }
}

// ---------- Excel 导入 ----------
const importRef = ref<HTMLInputElement | null>(null)
const importing = ref(false)
function pickImport(): void {
  importRef.value?.click()
}
async function onImportFile(ev: Event): Promise<void> {
  const input = ev.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file || importing.value) return
  importing.value = true
  try {
    const r = await importI18n(file)
    const failNote = r.failed.length > 0 ? `，失败 ${r.failed.length} 条` : ''
    toast.show(`导入完成：成功 ${r.imported} 条${failNote}`, r.failed.length > 0 ? 'error' : 'success')
    await Promise.all([loadNamespaces(), load()])
  } catch (e) {
    toast.show(e instanceof ApiError ? e.message : '导入失败', 'error')
  } finally {
    importing.value = false
  }
}

// ---------- 编辑抽屉 ----------
const editing = ref<I18nEntryItem | null>(null)
const editLocale = ref<'zh-CN' | 'en-US'>('en-US')
const editText = ref('')
const editSaving = ref(false)

function openEdit(item: I18nEntryItem, locale: 'zh-CN' | 'en-US'): void {
  editing.value = item
  editLocale.value = locale
  editText.value = item.texts[locale] ?? ''
}

async function saveEdit(): Promise<void> {
  const item = editing.value
  if (item === null || editSaving.value) return
  if (editText.value.trim() === '') {
    toast.show('译文不能为空', 'error')
    return
  }
  editSaving.value = true
  try {
    await upsertI18nEntry({ ns: item.ns, key: item.key, locale: editLocale.value, text: editText.value.trim() })
    toast.show('已保存', 'success')
    editing.value = null
    await load()
  } catch (e) {
    toast.show(e instanceof ApiError ? e.message : '保存失败', 'error')
  } finally {
    editSaving.value = false
  }
}

onMounted(() => {
  void loadNamespaces()
  void load()
})
</script>

<template>
  <div class="flex min-h-0 flex-1 flex-col overflow-y-auto bg-app px-6 py-5">
    <PageHead
      class="page-head--flush"
      title="多语言管理"
      desc="界面菜单与字段文案中英对照（sys_i18n）"
    >
      <input ref="importRef" type="file" accept=".xlsx" class="hidden" @change="onImportFile" />
      <button
        type="button"
        class="rounded-control border border-line bg-white px-3 py-1.5 text-[12px] text-ink-secondary hover:border-primary hover:text-primary"
        :disabled="importing"
        @click="pickImport"
      >
        {{ importing ? '导入中…' : 'Excel 导入' }}
      </button>
      <button
        type="button"
        class="rounded-control bg-primary px-3 py-1.5 text-[12px] font-medium text-white hover:bg-primary-hover disabled:opacity-60"
        :disabled="seeding"
        @click="onSeed"
      >
        {{ seeding ? '同步中…' : '同步菜单种子' }}
      </button>
      <template #tabs>
        <!-- 命名空间页签 -->
        <div class="flex flex-wrap gap-2">
          <button
            v-for="tab in nsTabs"
            :key="tab.ns"
            type="button"
            class="rounded-full border px-3 py-1 text-[12px] transition-colors"
            :class="nsFilter === tab.ns ? 'border-primary bg-primary text-white' : 'border-line bg-white text-ink-secondary hover:border-primary'"
            @click="onTab(tab.ns)"
          >
            {{ nsLabel(tab.ns) }}<span v-if="tab.count > 0" class="ml-1 opacity-70">{{ tab.count }}</span>
          </button>
        </div>
      </template>
    </PageHead>

    <!-- 搜索行 -->
    <div class="mt-3 flex flex-wrap items-center gap-2">
      <input
        v-model="keyword"
        type="text"
        placeholder="搜索键或文案…"
        class="w-56 rounded-control border border-line bg-white px-3 py-1.5 text-[13px] text-ink outline-none focus:border-primary"
        @keyup.enter="onSearch"
      />
      <button type="button" class="rounded-control bg-primary px-3 py-1.5 text-[12px] font-medium text-white hover:bg-primary-hover" @click="onSearch">
        搜索
      </button>
      <button
        type="button"
        class="rounded-control border px-3 py-1.5 text-[12px] transition-colors"
        :class="missingOnly ? 'border-[#d97706] bg-[#fffbeb] text-[#92400e]' : 'border-line bg-white text-ink-secondary'"
        @click="toggleMissing"
      >
        仅看缺失英文
      </button>
      <div class="flex-1"></div>
      <span class="text-[11px] text-ink-faint">共 {{ total }} 条</span>
    </div>

    <!-- 错误面板 -->
    <div v-if="errorCode !== null" class="mt-4 rounded-card border border-line bg-white py-14 text-center text-body text-ink-secondary">
      {{ errorCode === 40301 ? '当前账号无多语言管理权限' : '加载失败，请稍后重试' }}
      <button type="button" class="ml-3 rounded-control border border-line px-3 py-1 text-[12px] text-ink-secondary hover:border-primary hover:text-primary" @click="load">重试</button>
    </div>

    <div v-else-if="loading && !loaded" class="mt-4 rounded-card border border-line bg-white py-14 text-center text-body text-ink-faint">加载中…</div>

    <div v-else class="mt-3 overflow-x-auto rounded-card border border-line bg-white">
      <table class="tbl w-full border-collapse text-[13px]">
        <thead>
          <tr class="bg-sidebar text-left text-[12px] text-ink-secondary">
            <th class="px-3 py-2 font-medium">命名空间</th>
            <th class="px-3 py-2 font-medium">键</th>
            <th class="px-3 py-2 font-medium">中文</th>
            <th class="px-3 py-2 font-medium">英文</th>
            <th class="px-3 py-2 font-medium">来源</th>
            <th class="px-3 py-2 font-medium">操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-if="items.length === 0">
            <td colspan="6" class="px-3 py-10 text-center text-body text-ink-faint">暂无条目（可先「同步菜单种子」）</td>
          </tr>
          <tr v-for="it in items" :key="`${it.ns}:${it.key}`" class="border-t border-line" :class="'en-US' in it.texts && it.texts['en-US'] ? '' : 'bg-[#fffbeb]'">
            <td class="px-3 py-2 text-ink-faint">{{ it.ns }}</td>
            <td class="px-3 py-2 font-mono text-[12px] text-ink-secondary">{{ it.key }}</td>
            <td class="px-3 py-2 text-ink">{{ it.texts['zh-CN'] ?? '—' }}</td>
            <td class="px-3 py-2 text-ink">{{ it.texts['en-US'] ?? '⚠ 缺失' }}</td>
            <td class="px-3 py-2">
              <span class="rounded-full bg-muted px-2 py-0.5 text-[11px] text-ink-faint">{{ it.source === 'manual' ? '人工' : '种子' }}</span>
            </td>
            <td class="whitespace-nowrap px-3 py-2">
              <button type="button" class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary" @click="openEdit(it, 'zh-CN')">改中文</button>
              <button type="button" class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary" @click="openEdit(it, 'en-US')">改英文</button>
            </td>
          </tr>
        </tbody>
      </table>
      <div class="flex items-center justify-end gap-2 border-t border-line px-3 py-2">
        <button type="button" class="rounded-control border border-line px-3 py-1 text-[12px] text-ink-secondary disabled:opacity-40" :disabled="page <= 1" @click="prevPage">上一页</button>
        <span class="text-[12px] text-ink-faint">{{ page }} / {{ Math.max(1, Math.ceil(total / size)) }}</span>
        <button type="button" class="rounded-control border border-line px-3 py-1 text-[12px] text-ink-secondary disabled:opacity-40" :disabled="page * size >= total" @click="nextPage">下一页</button>
      </div>
    </div>

    <!-- 编辑抽屉 -->
    <div v-if="editing !== null" class="fixed inset-0 z-50 flex justify-end bg-black/30" @click.self="editing = null">
      <div class="drawer">
        <div class="flex items-center justify-between border-b border-line px-5 py-4">
          <div class="text-body font-medium text-ink">编辑译文 · {{ editLocale === 'zh-CN' ? '中文' : '英文' }}</div>
          <button type="button" class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar" @click="editing = null">关闭</button>
        </div>
        <div class="min-h-0 flex-1 overflow-y-auto px-5 py-4">
          <div class="mb-4">
            <label class="mb-1 block text-[12px] text-ink-secondary">键（{{ editing.ns }}）</label>
            <div class="rounded-control bg-sidebar px-3 py-2 font-mono text-[12px] text-ink">{{ editing.key }}</div>
          </div>
          <div class="mb-4">
            <label class="mb-1 block text-[12px] text-ink-secondary">当前中文</label>
            <div class="rounded-control bg-sidebar px-3 py-2 text-[13px] text-ink">{{ editing.texts['zh-CN'] ?? '—' }}</div>
          </div>
          <div>
            <label class="mb-1 block text-[12px] text-ink-secondary">译文（{{ editLocale === 'zh-CN' ? '中文' : 'English' }}，≤500 字）</label>
            <textarea
              v-model="editText"
              rows="4"
              maxlength="500"
              class="w-full rounded-control border border-line px-3 py-2 text-[13px] text-ink outline-none focus:border-primary"
            ></textarea>
          </div>
        </div>
        <div class="flex justify-end gap-2 border-t border-line px-5 py-3">
          <button type="button" class="rounded-control border border-line bg-white px-4 py-2 text-[13px] text-ink-secondary hover:bg-sidebar" @click="editing = null">取消</button>
          <button type="button" class="rounded-control bg-primary px-4 py-2 text-[13px] font-medium text-white hover:bg-primary-hover disabled:opacity-60" :disabled="editSaving" @click="saveEdit">
            {{ editSaving ? '保存中…' : '保存' }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>
