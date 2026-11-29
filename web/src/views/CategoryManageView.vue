<script setup lang="ts">
/**
 * 分类管理页（039，/sys/categories；菜单闸=catalog:manage，仅 admin 角色可见）：
 * 企业应用态分类（AI大脑 / 业务分类两组）手工新增/修改/删除/启停 + xlsx 批量导入（按名称 upsert）
 * + 导入模板下载。删除保护：分类下仍有应用条目 → 40902（服务端阻断，文案按 code 分支）。
 * 用户维度的分类可见授权在 /sys/users 行内「分类授权」抽屉（UserCategoryDrawer）。
 */
import { computed, onMounted, ref } from 'vue'
import {
  createCategory,
  deleteCategory,
  downloadImportTemplate,
  importCategories,
  listAdminCategories,
  updateCategory,
  type AdminCategory,
} from '../api/sysCatalog'
import { listOrgOptions } from '../api/org'
import { ApiError } from '../api/http'
import { useToast } from '../composables/useToast'
import type { OrgOption } from '../types'
import SvgIcon from '../components/common/SvgIcon.vue'
import PageHead from '../components/page/PageHead.vue'

const toast = useToast()

const loading = ref(false)
const loadErrorCode = ref<number | null>(null)
const items = ref<AdminCategory[]>([])

const aiBrainCats = computed(() => items.value.filter((c) => c.group_code === 'ai-brain'))
const bizCats = computed(() => items.value.filter((c) => c.group_code === null))

/** 页签态（AI大脑 / 业务分类 两组分页签浏览与维护；导入/新增均按当前页签走） */
const activeTab = ref<'ai-brain' | 'biz'>('biz')
const tabCats = computed(() => (activeTab.value === 'ai-brain' ? aiBrainCats.value : bizCats.value))
const tabEmptyText = computed(() =>
  activeTab.value === 'ai-brain' ? '暂无 AI大脑 分组分类' : '暂无业务分组分类',
)

function switchTab(tab: 'ai-brain' | 'biz'): void {
  activeTab.value = tab
  confirmDeleteId.value = null
}

/** 错误文案按 code 分支（本页自有口径；40902=有条目阻断删除，区别于角色 40902 文案） */
function errText(e: unknown): string {
  const code = e instanceof ApiError ? e.code : -1
  const map: Record<number, string> = {
    40001: '输入不合法，请检查名称/排序后重试',
    40901: '同名分类已存在',
    40902: '该分类下仍有应用条目，请先迁移条目再删除',
    40401: '分类不存在或已被删除',
    40301: '当前账号无此管理权限，请联系管理员',
  }
  return map[code] ?? '操作失败，请稍后重试'
}

async function fetchCategories(): Promise<void> {
  loading.value = true
  loadErrorCode.value = null
  try {
    items.value = (await listAdminCategories()).items
  } catch (e) {
    loadErrorCode.value = e instanceof ApiError ? e.code : -1
  } finally {
    loading.value = false
  }
}

// ===== 新增/编辑抽屉 =====
const editMode = ref<'create' | 'edit' | null>(null)
const editTarget = ref<AdminCategory | null>(null)
const formName = ref('')
const formGroup = ref<'biz' | 'ai-brain'>('biz')
const formSort = ref(0)
const formIcon = ref('')
const formEnabled = ref(true)
// 042 组织限定（NULL=全集团可见）
const formGroupId = ref<number | null>(null)
const formCompanyId = ref<number | null>(null)
const orgOptions = ref<OrgOption[]>([])
const groupOptions = computed(() => orgOptions.value.filter((o) => o.level === 1))
const companyOptions = computed(() =>
  orgOptions.value.filter((o) => o.level === 2 && o.parent_id === formGroupId.value),
)
const saving = ref(false)

function openCreate(): void {
  editTarget.value = null
  editMode.value = 'create'
  formName.value = ''
  formGroup.value = activeTab.value
  formSort.value = (activeTab.value === 'ai-brain' ? aiBrainCats.value.length : bizCats.value.length) + 1
  formIcon.value = ''
  formGroupId.value = null
  formCompanyId.value = null
  formEnabled.value = true
}

function openEdit(cat: AdminCategory): void {
  editTarget.value = cat
  editMode.value = 'edit'
  formName.value = cat.name
  formGroup.value = cat.group_code === 'ai-brain' ? 'ai-brain' : 'biz'
  formSort.value = cat.sort
  formIcon.value = cat.icon_svg
  formGroupId.value = cat.group_id ?? null
  formCompanyId.value = cat.company_id ?? null
  formEnabled.value = cat.enabled
}

async function onSave(): Promise<void> {
  const name = formName.value.trim()
  if (name === '' || name.length > 50) {
    toast.show('请填写 1~50 字的分类名称', 'error')
    return
  }
  if (saving.value) return
  saving.value = true
  const payload = {
    name,
    group_code: formGroup.value === 'ai-brain' ? 'ai-brain' : null,
    sort: formSort.value,
    icon_svg: formIcon.value.trim() !== '' ? formIcon.value.trim() : null,
    group_id: formGroupId.value,
    company_id: formCompanyId.value,
  }
  try {
    if (editMode.value === 'create') {
      await createCategory(payload)
      toast.show('分类已创建', 'success')
    } else if (editTarget.value !== null) {
      await updateCategory(editTarget.value.id, { ...payload, enabled: formEnabled.value, org_set: true })
      toast.show('分类已保存', 'success')
    }
    editMode.value = null
    editTarget.value = null
    await fetchCategories()
  } catch (e) {
    toast.show(errText(e), 'error')
  } finally {
    saving.value = false
  }
}

// ===== 删除（行内二次确认；40902 服务端阻断） =====
const confirmDeleteId = ref<number | null>(null)
const deleting = ref(false)

async function onConfirmDelete(): Promise<void> {
  const id = confirmDeleteId.value
  if (id === null || deleting.value) return
  deleting.value = true
  try {
    await deleteCategory(id)
    toast.show('分类已删除', 'success')
    confirmDeleteId.value = null
    await fetchCategories()
  } catch (e) {
    toast.show(errText(e), 'error')
  } finally {
    deleting.value = false
  }
}

// ===== 启停 =====
const togglingId = ref<number | null>(null)

async function onToggleEnabled(cat: AdminCategory): Promise<void> {
  if (togglingId.value !== null) return
  togglingId.value = cat.id
  try {
    await updateCategory(cat.id, { enabled: !cat.enabled })
    await fetchCategories()
  } catch (e) {
    toast.show(errText(e), 'error')
  } finally {
    togglingId.value = null
  }
}

// ===== xlsx 导入 + 模板下载 =====
const importing = ref(false)
const fileInput = ref<HTMLInputElement | null>(null)

function onPickImport(): void {
  fileInput.value?.click()
}

async function onImportFile(ev: Event): Promise<void> {
  const input = ev.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file) return
  if (!file.name.toLowerCase().endsWith('.xlsx')) {
    toast.show('仅支持 .xlsx 文件，请将 Excel 另存为 xlsx 后重试', 'error')
    return
  }
  if (importing.value) return
  importing.value = true
  try {
    const r = await importCategories(file)
    const skippedNote = r.skipped.length > 0 ? `，跳过 ${r.skipped.length} 行` : ''
    toast.show(`导入完成：新建 ${r.created} 个、更新 ${r.updated} 个${skippedNote}`, 'success')
    await fetchCategories()
  } catch (e) {
    toast.show(errText(e), 'error')
  } finally {
    importing.value = false
  }
}

async function onDownloadTemplate(): Promise<void> {
  try {
    const { blob, filename } = await downloadImportTemplate()
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = filename
    a.click()
    URL.revokeObjectURL(url)
  } catch {
    toast.show('模板下载失败，请稍后重试', 'error')
  }
}

onMounted(() => {
  void listOrgOptions()
    .then((d) => (orgOptions.value = d))
    .catch(() => (orgOptions.value = []))
  void fetchCategories()
})
</script>

<template>
  <div class="flex min-h-0 flex-1 flex-col overflow-y-auto bg-app px-6 py-5">
    <PageHead
      class="page-head--flush"
      title="分类管理"
      desc="维护企业应用态的分类（AI大脑 / 业务分类）；分类下仍有应用条目时不可删除。"
    >
      <button
        type="button"
        class="rounded-control bg-primary px-3 py-1.5 text-[13px] font-medium text-white hover:bg-primary-hover"
        @click="openCreate"
      >
        新增分类
      </button>
      <button
        type="button"
        class="rounded-control border border-line bg-white px-3 py-1.5 text-[13px] text-ink-secondary transition-colors hover:border-primary hover:text-primary disabled:opacity-50"
        :disabled="importing"
        @click="onPickImport"
      >
        {{ importing ? '导入中…' : 'Excel 导入' }}
      </button>
      <button
        type="button"
        class="rounded-control border border-line bg-white px-3 py-1.5 text-[13px] text-ink-secondary transition-colors hover:border-primary hover:text-primary"
        @click="onDownloadTemplate"
      >
        下载导入模板
      </button>
      <input ref="fileInput" type="file" accept=".xlsx" class="hidden" @change="onImportFile" />
      <template #tabs>
        <!-- 页签（AI大脑 / 业务分类） -->
        <div class="flex w-full items-center gap-1 border-b border-line">
          <button
            type="button"
            class="-mb-px rounded-t-md border border-b-0 px-4 py-2 text-[13px] transition-colors"
            :class="activeTab === 'ai-brain' ? 'border-line bg-white font-medium text-primary' : 'border-transparent text-ink-secondary hover:text-primary'"
            @click="switchTab('ai-brain')"
          >
            AI大脑（{{ aiBrainCats.length }}）
          </button>
          <button
            type="button"
            class="-mb-px rounded-t-md border border-b-0 px-4 py-2 text-[13px] transition-colors"
            :class="activeTab === 'biz' ? 'border-line bg-white font-medium text-primary' : 'border-transparent text-ink-secondary hover:text-primary'"
            @click="switchTab('biz')"
          >
            业务分类（{{ bizCats.length }}）
          </button>
        </div>
      </template>
    </PageHead>

    <!-- 首接口失败统一错误面板 -->
    <div
      v-if="loadErrorCode !== null"
      class="mt-4 rounded-control border border-line bg-white px-4 py-6 text-center text-[13px] text-ink-secondary"
    >
      加载失败（{{ loadErrorCode }}），请刷新重试
    </div>

    <template v-else>
      <!-- 当前页签表格 -->
    <div class="mt-3 shrink-0 overflow-hidden rounded-xl border border-line bg-white">
      <table class="tbl w-full text-[13px]">
        <thead>
          <tr class="border-b border-line text-left text-[12px] text-ink-faint">
            <th class="px-4 py-2 font-normal">分类</th>
            <th class="px-4 py-2 font-normal">编码</th>
            <th class="px-4 py-2 font-normal text-[#6b3fd4]">集团</th>
            <th class="px-4 py-2 font-normal text-[#157eec]">公司</th>
            <th class="px-4 py-2 font-normal">排序</th>
            <th class="text-right px-4 py-2 font-normal">条目数</th>
            <th class="px-4 py-2 font-normal">状态</th>
            <th class="px-4 py-2 text-right font-normal">操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="c in tabCats" :key="c.id" class="border-b border-line last:border-b-0">
            <td class="px-4 py-2">
              <span class="flex items-center gap-2">
                <span class="flex h-5 w-5 items-center justify-center text-primary">
                  <SvgIcon :svg="c.icon_svg" :size="16" />
                </span>
                <span class="text-ink">{{ c.name }}</span>
              </span>
            </td>
            <td class="px-4 py-2 text-ink-faint">{{ c.code }}</td>
            <td class="px-4 py-2 text-[#6b3fd4]">{{ c.group_name ?? '不限' }}</td>
            <td class="px-4 py-2 text-[#157eec]">{{ c.company_name ?? '不限' }}</td>
            <td class="px-4 py-2 text-ink-secondary">{{ c.sort }}</td>
            <td class="text-right px-4 py-2 text-ink-secondary">{{ c.entry_count }}</td>
            <td class="px-4 py-2">
              <span
                class="rounded-md px-1.5 py-px text-[11px]"
                :class="c.enabled ? 'bg-primary-soft text-primary-hover' : 'bg-sidebar text-ink-faint'"
              >
                {{ c.enabled ? '启用' : '停用' }}
              </span>
            </td>
            <td class="px-4 py-2 text-right">
              <button
                type="button"
                class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary"
                @click="openEdit(c)"
              >
                编辑
              </button>
              <button
                type="button"
                class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary"
                :disabled="togglingId === c.id"
                @click="onToggleEnabled(c)"
              >
                {{ c.enabled ? '停用' : '启用' }}
              </button>
              <button
                v-if="confirmDeleteId !== c.id"
                type="button"
                class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-[#c0342b]"
                @click="confirmDeleteId = c.id"
              >
                删除
              </button>
              <template v-else>
                <button
                  type="button"
                  class="rounded-control px-2 py-1 text-[12px] text-[#c0342b] hover:bg-sidebar disabled:opacity-50"
                  :disabled="deleting"
                  @click="onConfirmDelete"
                >
                  确认删除
                </button>
                <button
                  type="button"
                  class="rounded-control px-2 py-1 text-[12px] text-ink-faint hover:bg-sidebar"
                  @click="confirmDeleteId = null"
                >
                  取消
                </button>
              </template>
            </td>
          </tr>
          <tr v-if="tabCats.length === 0">
            <td colspan="6" class="px-4 py-6 text-center text-[12px] text-ink-faint">{{ tabEmptyText }}</td>
          </tr>
        </tbody>
      </table>
    </div>

    <!-- 删除二次确认提示条 -->
      <div
        v-if="confirmDeleteId !== null"
        class="mt-3 flex shrink-0 items-center gap-3 rounded-control border border-[#f5c2c7] bg-[#fef2f2] px-3 py-2"
      >
        <span class="flex-1 text-[12px] text-[#c0342b]">
          确认删除该分类？分类下有应用条目时删除会被拒绝；已授权该分类的用户授权将一并清除。
        </span>
      </div>
    </template>

    <!-- 新增/编辑抽屉 -->
    <div v-if="editMode !== null" class="fixed inset-0 z-50 flex justify-end bg-black/30" @click.self="editMode = null">
      <div class="drawer">
        <div class="flex items-center gap-2 border-b border-line px-5 py-4">
          <div class="text-title text-ink">{{ editMode === 'create' ? '新增分类' : '编辑分类' }}</div>
          <div class="flex-1"></div>
          <button
            type="button"
            class="rounded-control px-2 py-1 text-[13px] text-ink-secondary hover:bg-sidebar"
            @click="editMode = null"
          >
            关闭
          </button>
        </div>
        <div class="min-h-0 flex-1 overflow-y-auto px-5 py-4">
          <div class="flex flex-col gap-4">
            <div class="flex flex-col gap-1.5">
              <label class="text-[12px] text-ink-secondary">分类名称（必填，≤50 字）</label>
              <input
                v-model="formName"
                type="text"
                maxlength="50"
                class="rounded-control border border-line bg-white px-2 py-1.5 text-[13px] text-ink outline-none focus:border-primary"
              />
            </div>
            <div class="flex flex-col gap-1.5">
              <label class="text-[12px] text-ink-secondary">所属分组</label>
              <select
                v-model="formGroup"
                class="rounded-control border border-line bg-white px-2 py-1.5 text-[13px] text-ink outline-none focus:border-primary"
              >
                <option value="biz">业务分类</option>
                <option value="ai-brain">AI大脑</option>
              </select>
            </div>
            <!-- 042 组织限定（NULL=全集团可见） -->
            <div class="flex flex-col gap-1.5">
              <label class="text-[12px] text-ink-secondary">所属集团 / 所属公司（不限=全集团可见）</label>
              <div class="flex gap-2">
                <select
                  v-model="formGroupId"
                  class="min-w-0 flex-1 rounded-control border border-line bg-white px-2 py-1.5 text-[13px] text-ink outline-none focus:border-primary"
                  @change="formCompanyId = null"
                >
                  <option :value="null">不限集团</option>
                  <option v-for="g in groupOptions" :key="g.id" :value="g.id">{{ g.name }}</option>
                </select>
                <select
                  v-model="formCompanyId"
                  class="min-w-0 flex-1 rounded-control border border-line bg-white px-2 py-1.5 text-[13px] text-ink outline-none focus:border-primary"
                  :disabled="formGroupId === null"
                >
                  <option :value="null">不限公司</option>
                  <option v-for="c in companyOptions" :key="c.id" :value="c.id">{{ c.name }}</option>
                </select>
              </div>
            </div>
            <div class="flex flex-col gap-1.5">
              <label class="text-[12px] text-ink-secondary">排序（小者在前）</label>
              <input
                v-model.number="formSort"
                type="number"
                min="0"
                max="9999"
                class="rounded-control border border-line bg-white px-2 py-1.5 text-[13px] text-ink outline-none focus:border-primary"
              />
            </div>
            <div class="flex flex-col gap-1.5">
              <label class="text-[12px] text-ink-secondary">图标 SVG（可选；缺省用默认图标）</label>
              <textarea
                v-model="formIcon"
                rows="4"
                placeholder="SVG 内部元素，如 &lt;path d=&quot;M3 9h18&quot;/&gt;"
                class="rounded-control border border-line bg-white px-2 py-1.5 font-mono text-[12px] text-ink outline-none focus:border-primary"
              ></textarea>
              <div v-if="formIcon.trim() !== ''" class="flex items-center gap-2 text-[12px] text-ink-faint">
                预览：
                <span class="flex h-5 w-5 items-center justify-center text-primary">
                  <SvgIcon :svg="formIcon" :size="16" />
                </span>
              </div>
            </div>
            <div v-if="editMode === 'edit'" class="flex items-center gap-2">
              <label class="text-[12px] text-ink-secondary">启用</label>
              <input v-model="formEnabled" type="checkbox" class="h-4 w-4 accent-primary" />
              <span class="text-[11px] text-ink-faint">停用后企业应用态不再下发该分类</span>
            </div>
          </div>
        </div>
        <div class="flex justify-end gap-2 border-t border-line px-5 py-3">
          <button
            type="button"
            class="rounded-control border border-line bg-white px-3 py-1.5 text-[13px] text-ink-secondary hover:bg-sidebar"
            @click="editMode = null"
          >
            取消
          </button>
          <button
            type="button"
            class="rounded-control bg-primary px-3 py-1.5 text-[13px] font-medium text-white hover:bg-primary-hover disabled:opacity-60"
            :disabled="saving"
            @click="onSave"
          >
            {{ saving ? '保存中…' : '保存' }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>
