<script setup lang="ts">
/**
 * 组织树左侧面板（迭代 10 T18，PRD §7.1 左树契约）：
 * 平铺渲染（depth 缩进 + 展开/收起），停用节点灰显，行内动作=新增子级/改名/移动/启停/删除。
 * 纯展示组件：全部变更经 emit 上交 OrgManageView 执行，文案走 texts.json（orgShared）。
 */
import { computed, ref } from 'vue'
import type { OrgNode } from '../../types'
import { orgTexts } from './orgShared'

const t = orgTexts.tree
const tc = orgTexts.common

const props = defineProps<{
  nodes: OrgNode[]
  selectedId: number | null
  loading: boolean
}>()

/** 042 三级组织徽标（1=集团 2=公司 3=部门）；设计稿 P18：只有集团/公司给色块，部门是纯文字 */
const LEVEL_LABELS: Record<number, string> = { 1: '集团', 2: '公司', 3: '部门' }
const LEVEL_CLASSES: Record<number, string> = {
  1: 'bg-[#f3e8ff] text-[#6b3fd4]',
  2: 'bg-[#e0ecff] text-[#157eec]',
  3: 'text-ink-faint',
}

const emit = defineEmits<{
  select: [node: OrgNode]
  createChild: [node: OrgNode]
  edit: [node: OrgNode]
  move: [node: OrgNode]
  toggle: [node: OrgNode]
  remove: [node: OrgNode]
}>()

/** 展开状态（默认全部展开；部门量级 ≤500 契约） */
const collapsed = ref<Set<number>>(new Set())

function toggleExpand(id: number): void {
  const next = new Set(collapsed.value)
  if (next.has(id)) {
    next.delete(id)
  } else {
    next.add(id)
  }
  collapsed.value = next
}

interface FlatRow {
  node: OrgNode
  depth: number
  hasChildren: boolean
  isCollapsed: boolean
}

const rows = computed<FlatRow[]>(() => {
  const out: FlatRow[] = []
  const walk = (nodes: OrgNode[], depth: number): void => {
    for (const n of nodes) {
      const hasChildren = n.children.length > 0
      const isCollapsed = collapsed.value.has(n.id)
      out.push({ node: n, depth, hasChildren, isCollapsed })
      if (hasChildren && !isCollapsed) walk(n.children, depth + 1)
    }
  }
  walk(props.nodes, 0)
  return out
})
</script>

<template>
  <div class="flex h-full w-72 flex-none flex-col border-r border-line">
    <div class="flex-1 overflow-y-auto px-2 py-2">
      <div v-if="loading && rows.length === 0" class="py-10 text-center text-[12px] text-ink-faint">
        {{ tc.loading }}
      </div>
      <div v-else-if="rows.length === 0" class="py-10 text-center text-[12px] text-ink-faint">
        {{ t.empty }}
      </div>
      <div v-for="row in rows" :key="row.node.id" class="group">
        <div
          class="flex items-center gap-1 rounded-control px-1 py-1"
          :class="[
            selectedId === row.node.id ? 'bg-sidebar' : 'hover:bg-sidebar/60',
            row.node.status === 'disabled' ? 'opacity-50' : '',
          ]"
        >
          <button
            v-if="row.hasChildren"
            type="button"
            class="w-4 flex-none text-[10px] text-ink-faint"
            :title="row.isCollapsed ? t.expand : t.collapse"
            @click="toggleExpand(row.node.id)"
          >
            {{ row.isCollapsed ? '▸' : '▾' }}
          </button>
          <span v-else class="w-4 flex-none"></span>
          <button
            type="button"
            class="min-w-0 flex-1 truncate text-left text-[13px] text-ink"
            :style="{ paddingLeft: `${row.depth * 12}px` }"
            @click="emit('select', row.node)"
          >
            {{ row.node.name }}
            <span
              class="ml-1 rounded-full px-1.5 py-px text-[10px]"
              :class="LEVEL_CLASSES[row.node.level] ?? LEVEL_CLASSES[3]"
            >{{ LEVEL_LABELS[row.node.level] ?? '部门' }}</span>
            <span class="text-[11px] text-ink-faint">{{ row.node.user_count }}{{ t.user_count_suffix }}</span>
            <span v-if="row.node.status === 'disabled'" class="ml-1 rounded-full bg-muted px-1.5 text-[10px] text-ink-faint">
              {{ t.disabled_badge }}
            </span>
          </button>
        </div>
        <div
          class="mb-1 flex flex-wrap gap-0.5"
          :style="{ paddingLeft: `${row.depth * 12 + 20}px` }"
        >
          <button
            type="button"
            class="rounded px-1 py-0.5 text-[11px] text-ink-faint hover:bg-sidebar hover:text-primary"
            @click="emit('createChild', row.node)"
          >
            {{ t.act_add_child }}
          </button>
          <button
            type="button"
            class="rounded px-1 py-0.5 text-[11px] text-ink-faint hover:bg-sidebar hover:text-primary"
            @click="emit('edit', row.node)"
          >
            {{ t.act_rename }}
          </button>
          <button
            type="button"
            class="rounded px-1 py-0.5 text-[11px] text-ink-faint hover:bg-sidebar hover:text-primary"
            @click="emit('move', row.node)"
          >
            {{ t.act_move }}
          </button>
          <button
            type="button"
            class="rounded px-1 py-0.5 text-[11px] text-ink-faint hover:bg-sidebar hover:text-primary"
            @click="emit('toggle', row.node)"
          >
            {{ row.node.status === 'active' ? t.act_disable : t.act_enable }}
          </button>
          <button
            type="button"
            class="rounded px-1 py-0.5 text-[11px] text-ink-faint hover:bg-sidebar hover:text-[#c0342b]"
            @click="emit('remove', row.node)"
          >
            {{ t.act_delete }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>
