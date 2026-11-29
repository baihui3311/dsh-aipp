<script setup lang="ts">
/**
 * 组织树管理页（迭代 10 T18 实装，R10-01；PRD §7.1：左树右成员列；接口契约 §7.2 全挂 org:manage）。
 * 左：部门树（新增根/新增子级/改名/移动/启停；停用灰显；删除有子级或有人挂接 → 40001 阻止并展示数量）。
 * 右：选中部门成员列 + 添加用户/移出（OrgUserPanel，挂接走 PUT /users/{id} +dept_id 既有扩展）。
 * 越权直达：首接口 40301 统一错误面板；文案全走 components/org/texts.json（orgShared）。
 */
import { computed, onMounted, ref } from 'vue'
import { ApiError } from '../api/http'
import {
  createOrg,
  deleteOrg,
  listOrgTree,
  moveOrg,
  updateOrg,
  updateOrgStatus,
} from '../api/org'
import OrgTreePanel from '../components/org/OrgTreePanel.vue'
import OrgUserPanel from '../components/org/OrgUserPanel.vue'
import { orgErrorText, orgTexts, orgToastText } from '../components/org/orgShared'
import { useToast } from '../composables/useToast'
import type { OrgNode } from '../types'
import PageHead from '../components/page/PageHead.vue'

const t = orgTexts.tree
const tc = orgTexts.common
const toast = useToast()

const tree = ref<OrgNode[]>([])
const loading = ref(false)
const loaded = ref(false)
const errorCode = ref<number | null>(null)
const selectedId = ref<number | null>(null)

function findNode(nodes: OrgNode[], id: number): OrgNode | null {
  for (const n of nodes) {
    if (n.id === id) return n
    const hit = findNode(n.children, id)
    if (hit) return hit
  }
  return null
}

const selectedNode = computed<OrgNode | null>(() =>
  selectedId.value === null ? null : findNode(tree.value, selectedId.value),
)

async function loadTree(): Promise<void> {
  loading.value = true
  errorCode.value = null
  try {
    tree.value = await listOrgTree()
    loaded.value = true
  } catch (e) {
    errorCode.value = e instanceof ApiError ? e.code : -1
  } finally {
    loading.value = false
  }
}

function onSelect(node: OrgNode): void {
  selectedId.value = node.id
}

// ---------- 新建/编辑表单 ----------
interface DeptForm {
  mode: 'create' | 'edit'
  parentId: number | null
  parentName: string
  nodeId: number | null
  code: string
  name: string
  sort: number
}

const form = ref<DeptForm | null>(null)
const formError = ref('')
const submitting = ref(false)

function onCreateRoot(): void {
  formError.value = ''
  form.value = { mode: 'create', parentId: null, parentName: '', nodeId: null, code: '', name: '', sort: 0 }
}

function onCreateChild(node: OrgNode): void {
  formError.value = ''
  // 042 三级封顶：部门（level=3）下不可再建（集团→公司→部门）
  if ((node.level ?? 3) >= 3) {
    toast.show('组织层级最深为三级（集团→公司→部门），部门下不可再建', 'error')
    return
  }
  form.value = {
    mode: 'create',
    parentId: node.id,
    parentName: node.name,
    nodeId: null,
    code: '',
    name: '',
    sort: 0,
  }
}

function onEdit(node: OrgNode): void {
  formError.value = ''
  form.value = {
    mode: 'edit',
    parentId: node.parent_id,
    parentName: '',
    nodeId: node.id,
    code: node.code,
    name: node.name,
    sort: node.sort,
  }
}

async function submitForm(): Promise<void> {
  const f = form.value
  if (f === null || submitting.value) return
  if (f.code.trim() === '' || f.name.trim() === '') {
    formError.value = t.form_required
    return
  }
  submitting.value = true
  try {
    if (f.mode === 'create') {
      await createOrg({ parent_id: f.parentId, code: f.code.trim(), name: f.name.trim(), sort: f.sort })
      toast.show(t.create_success, 'success')
    } else {
      await updateOrg(f.nodeId!, { code: f.code.trim(), name: f.name.trim(), sort: f.sort })
      toast.show(t.update_success, 'success')
    }
    form.value = null
    await loadTree()
  } catch (e) {
    toast.show(orgToastText(e), 'error')
  } finally {
    submitting.value = false
  }
}

// ---------- 移动 ----------
const moveState = ref<{ node: OrgNode; targetId: number | null } | null>(null)

/** 移动目标候选：全树平铺（缩进），排除自身及自身子树（成环由服务端 40001 兜底） */
const moveOptions = computed<Array<{ id: number | null; label: string }>>(() => {
  const s = moveState.value
  if (s === null) return []
  const excluded = new Set<number>()
  const collect = (n: OrgNode): void => {
    excluded.add(n.id)
    n.children.forEach(collect)
  }
  collect(s.node)
  const out: Array<{ id: number | null; label: string }> = [{ id: null, label: t.move_root_option }]
  const walk = (nodes: OrgNode[], depth: number): void => {
    for (const n of nodes) {
      if (excluded.has(n.id)) continue
      out.push({ id: n.id, label: `${'　'.repeat(depth)}${n.name}` })
      walk(n.children, depth + 1)
    }
  }
  walk(tree.value, 0)
  return out
})

function onMove(node: OrgNode): void {
  moveState.value = { node, targetId: node.parent_id }
}

async function submitMove(): Promise<void> {
  const s = moveState.value
  if (s === null || submitting.value) return
  submitting.value = true
  try {
    await moveOrg(s.node.id, { new_parent_id: s.targetId })
    toast.show(t.move_success, 'success')
    moveState.value = null
    await loadTree()
  } catch (e) {
    toast.show(orgToastText(e), 'error')
  } finally {
    submitting.value = false
  }
}

// ---------- 启停 ----------
async function onToggle(node: OrgNode): Promise<void> {
  const next = node.status === 'active' ? 'disabled' : 'active'
  try {
    await updateOrgStatus(node.id, { status: next })
    toast.show(next === 'disabled' ? t.disable_success : t.enable_success, 'success')
    await loadTree()
  } catch (e) {
    toast.show(orgToastText(e), 'error')
  }
}

// ---------- 删除（保护：40001 message 含子部门数/在职用户数，直显） ----------
const deleteTarget = ref<OrgNode | null>(null)
const deleting = ref(false)

async function confirmDelete(): Promise<void> {
  const node = deleteTarget.value
  if (node === null || deleting.value) return
  deleting.value = true
  try {
    await deleteOrg(node.id)
    toast.show(t.delete_success, 'success')
    deleteTarget.value = null
    if (selectedId.value === node.id) selectedId.value = null
    await loadTree()
  } catch (e) {
    toast.show(orgToastText(e), 'error')
    deleteTarget.value = null
  } finally {
    deleting.value = false
  }
}

/** 成员挂接变化（添加/移出）→ 刷新树 user_count，保持选中 */
function onPanelChanged(): void {
  void loadTree()
}

onMounted(() => {
  void loadTree()
})
</script>

<template>
  <div class="flex flex-1 flex-col overflow-hidden bg-white">
    <PageHead :title="t.title" :desc="t.subtitle">
      <button
        v-if="errorCode === null"
        type="button"
        class="rounded-control bg-primary px-4 py-2 text-[13px] font-medium text-white transition-colors hover:bg-primary-hover"
        @click="onCreateRoot"
      >
        {{ t.new_root }}
      </button>
    </PageHead>

    <!-- 首接口失败统一错误面板（40301 越权直达） -->
    <div v-if="errorCode !== null" class="flex flex-1 flex-col items-center justify-center">
      <div class="text-body text-ink-secondary">{{ orgErrorText(errorCode) }}</div>
      <button
        type="button"
        class="mt-4 rounded-control border border-line bg-white px-5 py-2 text-[13px] text-ink-secondary transition-colors hover:border-primary hover:text-primary"
        @click="loadTree"
      >
        {{ tc.retry }}
      </button>
    </div>

    <div v-else class="flex min-h-0 flex-1">
      <OrgTreePanel
        :nodes="tree"
        :selected-id="selectedId"
        :loading="loading"
        @select="onSelect"
        @create-child="onCreateChild"
        @edit="onEdit"
        @move="onMove"
        @toggle="onToggle"
        @remove="deleteTarget = $event"
      />
      <OrgUserPanel :dept="selectedNode" @changed="onPanelChanged" />
    </div>

    <!-- 新建/编辑部门对话框 -->
    <div
      v-if="form !== null"
      class="fixed inset-0 z-50 flex items-center justify-center bg-black/30"
      @click.self="form = null"
    >
      <div class="w-[400px] rounded-card bg-white p-5 shadow-lg">
        <div class="text-title text-ink">
          {{ form.mode === 'create' ? (form.parentId === null ? t.form_title_create_root : t.form_title_create_child) : t.form_title_edit }}
        </div>
        <div v-if="form.parentName !== ''" class="mt-1 text-[12px] text-ink-faint">
          {{ t.form_parent_prefix }}{{ form.parentName }}
        </div>
        <div class="mt-4 flex flex-col gap-3">
          <div>
            <label class="mb-1 block text-[12px] text-ink-secondary">{{ t.form_code }}</label>
            <input
              v-model="form.code"
              type="text"
              :placeholder="t.form_code_placeholder"
              class="w-full rounded-control border border-line px-3 py-1.5 text-[13px] text-ink outline-none focus:border-primary"
            />
          </div>
          <div>
            <label class="mb-1 block text-[12px] text-ink-secondary">{{ t.form_name }}</label>
            <input
              v-model="form.name"
              type="text"
              :placeholder="t.form_name_placeholder"
              class="w-full rounded-control border border-line px-3 py-1.5 text-[13px] text-ink outline-none focus:border-primary"
            />
          </div>
          <div>
            <label class="mb-1 block text-[12px] text-ink-secondary">{{ t.form_sort }}</label>
            <input
              v-model.number="form.sort"
              type="number"
              min="0"
              class="w-full rounded-control border border-line px-3 py-1.5 text-[13px] text-ink outline-none focus:border-primary"
            />
          </div>
          <div v-if="formError !== ''" class="text-[12px] text-[#c0342b]">{{ formError }}</div>
        </div>
        <div class="mt-5 flex justify-end gap-2">
          <button
            type="button"
            class="rounded-control border border-line bg-white px-4 py-1.5 text-[13px] text-ink-secondary hover:bg-sidebar"
            @click="form = null"
          >
            {{ tc.cancel }}
          </button>
          <button
            type="button"
            class="rounded-control bg-primary px-4 py-1.5 text-[13px] font-medium text-white hover:bg-primary-hover disabled:opacity-50"
            :disabled="submitting"
            @click="submitForm"
          >
            {{ submitting ? tc.saving : tc.save }}
          </button>
        </div>
      </div>
    </div>

    <!-- 移动部门对话框 -->
    <div
      v-if="moveState !== null"
      class="fixed inset-0 z-50 flex items-center justify-center bg-black/30"
      @click.self="moveState = null"
    >
      <div class="w-[400px] rounded-card bg-white p-5 shadow-lg">
        <div class="text-title text-ink">{{ t.move_title }} · {{ moveState.node.name }}</div>
        <div class="mt-4">
          <label class="mb-1 block text-[12px] text-ink-secondary">{{ t.move_target_label }}</label>
          <select
            v-model="moveState.targetId"
            class="w-full rounded-control border border-line bg-white px-2 py-1.5 text-[13px] text-ink outline-none focus:border-primary"
          >
            <option v-for="o in moveOptions" :key="String(o.id)" :value="o.id">{{ o.label }}</option>
          </select>
          <div class="mt-1 text-[11px] text-ink-faint">{{ t.move_self_hint }}</div>
        </div>
        <div class="mt-5 flex justify-end gap-2">
          <button
            type="button"
            class="rounded-control border border-line bg-white px-4 py-1.5 text-[13px] text-ink-secondary hover:bg-sidebar"
            @click="moveState = null"
          >
            {{ tc.cancel }}
          </button>
          <button
            type="button"
            class="rounded-control bg-primary px-4 py-1.5 text-[13px] font-medium text-white hover:bg-primary-hover disabled:opacity-50"
            :disabled="submitting"
            @click="submitMove"
          >
            {{ submitting ? tc.saving : tc.save }}
          </button>
        </div>
      </div>
    </div>

    <!-- 删除二次确认（删除保护由服务端 40001 阻止并 toast 数量明细） -->
    <div
      v-if="deleteTarget !== null"
      class="fixed inset-0 z-50 flex items-center justify-center bg-black/30"
      @click.self="deleteTarget = null"
    >
      <div class="w-[400px] rounded-card bg-white p-5 shadow-lg">
        <div class="text-[13px] text-ink">
          {{ t.delete_confirm_prefix }}{{ deleteTarget.name }}{{ t.delete_confirm_suffix }}
        </div>
        <div class="mt-5 flex justify-end gap-2">
          <button
            type="button"
            class="rounded-control border border-line bg-white px-4 py-1.5 text-[13px] text-ink-secondary hover:bg-sidebar"
            @click="deleteTarget = null"
          >
            {{ tc.cancel }}
          </button>
          <button
            type="button"
            class="rounded-control bg-[#c0342b] px-4 py-1.5 text-[13px] font-medium text-white hover:bg-[#c0342b] disabled:opacity-60"
            :disabled="deleting"
            @click="confirmDelete"
          >
            {{ tc.confirm }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>
