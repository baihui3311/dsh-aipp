<script setup lang="ts">
/**
 * 企业应用面板：分组（AI大脑/业务分类）+ 分类手风琴 + 应用卡片墙（数据全部来自 /app-catalog）。
 * - 应用卡片：图标（entry.icon_svg 覆盖；'<' 开头按 SVG、否则按 emoji 文本；null 回落分类图标）+
 *   显示名 + 欢迎语首行摘要（机械截取，非业务文案）；点击 → /chat?agent=…&entry=…（D6-12 口径）
 * - 存量条目零漂移：无覆盖字段的条目（全 null）渲染形态与迭代 1-5 一致（分类图标 + 名称 + 摘要）
 * - 迭代 12（014 DDL）：group_code 分组渲染——AI大脑组（运营/PMC/成本）在上、业务分类在下；
 *   组序按 group 字段，组内按服务端 sort 序
 * - 2026-09-21：分组头整组收缩（AI大脑/业务分类可折叠，分类多时收起暂不用的组；
 *   超高滚动由 MainView 侧栏 nav overflow-y-auto 承载）
 */
import { computed } from 'vue'
import { useRouter } from 'vue-router'
import { useCatalogStore } from '../../stores/catalog'
import { useLocaleStore } from '../../stores/locale'
import { useChatStore } from '../../stores/chat'
import type { CatalogCategory, CatalogEntry } from '../../types'
import SvgIcon from '../common/SvgIcon.vue'

const catalog = useCatalogStore()
const localeStore = useLocaleStore()
const chat = useChatStore()
const router = useRouter()

/** AI大脑组（group_code='ai-brain'），渲染在业务分类之上 */
const aiBrainCategories = computed<CatalogCategory[]>(() =>
  catalog.categories.filter((c) => c.group_code === 'ai-brain'),
)

/** 业务分类默认组（group_code=null，存量分类零漂移） */
const bizCategories = computed<CatalogCategory[]>(() =>
  catalog.categories.filter((c) => c.group_code !== 'ai-brain'),
)

/** 渲染分组序列（空组不渲染组头） */
const groups = computed(() =>
  [
    { key: 'ai-brain', label: 'AI大脑', cats: aiBrainCategories.value },
    { key: 'biz', label: '业务分类', cats: bizCategories.value },
  ].filter((g) => g.cats.length > 0),
)

function isGroupExpanded(key: string): boolean {
  return catalog.groupExpanded[key] !== false
}

function onSelect(entry: CatalogEntry): void {
  // 已打开会话/已有消息时切换智能体 = 另起新对话（会话绑定 agent 以库内为准，防止串会话）
  if (chat.sessionId !== null || chat.messages.length > 0) chat.startNew()
  catalog.selectAgent(entry)
  // URL 带 agent+entry（PRD 5.3 契约形态；ChatHome 监听 query 应用，去重幂等）
  router.push({ path: '/chat', query: { agent: entry.agent_code, entry: String(entry.entry_id) } })
}

/** 欢迎语首行摘要（PRD 5.3；机械变换：取首行截 40 字，零业务文案；null=未配置欢迎语 → 空摘要） */
function summaryOf(entry: CatalogEntry): string {
  const first = (entry.welcome_prompt ?? '').split('\n')[0].trim()
  return first.length > 40 ? `${first.slice(0, 40)}…` : first
}

/** 卡片图标：entry.icon_svg 覆盖（emoji 文本或 SVG 标记），null 回落分类图标（D6-13） */
function iconOf(cat: CatalogCategory, entry: CatalogEntry): { kind: 'svg' | 'emoji'; value: string } {
  const raw = entry.icon_svg
  if (raw !== null && raw !== '') {
    return raw.startsWith('<') ? { kind: 'svg', value: raw } : { kind: 'emoji', value: raw }
  }
  return { kind: 'svg', value: cat.icon_svg }
}
</script>

<template>
  <div class="flex flex-col pb-2">
    <template v-for="group in groups" :key="group.key">
      <!-- 分组折叠头（2026-09-21：组名 + 分类数 + 旋转箭头；整组收缩，分类多时不一屏的场景） -->
      <div
        class="flex cursor-pointer select-none items-center px-5 pb-1.5 pt-3.5 text-[11px] font-semibold uppercase tracking-[0.5px] text-ink-faint transition-colors duration-150 hover:text-ink-secondary"
        @click="catalog.toggleGroup(group.key)"
      >
        <span class="flex-1">{{ group.label }}</span>
        <span class="mr-1.5 rounded-md bg-primary-soft px-1.5 py-px text-[10px] font-normal text-ink-secondary">
          {{ group.cats.length }}
        </span>
        <span
          class="w-3 text-center text-[10px] transition-transform duration-200"
          :class="isGroupExpanded(group.key) ? 'rotate-90' : ''"
        >▶</span>
      </div>

      <div v-show="isGroupExpanded(group.key)">
        <div v-for="cat in group.cats" :key="cat.code">
          <!-- 一级分类（手风琴） -->
          <div
            class="cat-item flex cursor-pointer select-none items-center px-5 py-2 text-nav transition-colors duration-150 hover:bg-primary-light"
            :class="catalog.expanded[cat.code] ? 'font-semibold text-ink' : 'text-primary-hover'"
            @click="catalog.toggleCategory(cat.code)"
          >
            <span class="mr-2 flex h-5 w-5 shrink-0 items-center justify-center">
              <SvgIcon :svg="cat.icon_svg" :size="16" />
            </span>
            <span class="flex-1 truncate">{{ localeStore.t('menu', `cat:${cat.code}`, cat.name) }}</span>
            <span
              class="w-4 text-center text-[11px] text-ink-faint transition-transform duration-200"
              :class="catalog.expanded[cat.code] ? 'rotate-90' : ''"
            >▶</span>
          </div>

          <!-- 应用卡片墙（PRD 5.3：图标 + 显示名 + 欢迎语首行摘要；千问风选中=浅灰圆角块） -->
          <div v-show="catalog.expanded[cat.code]" class="flex flex-col gap-1 px-3 py-1">
            <div
              v-for="entry in cat.entries"
              :key="entry.entry_id"
              class="agent-item flex cursor-pointer items-center gap-2.5 rounded-lg border border-transparent px-2.5 py-2 transition-all duration-150"
              :class="
                catalog.currentAgent?.entryId === entry.entry_id
                  ? 'bg-primary-light'
                  : 'hover:bg-primary-light'
              "
              @click="onSelect(entry)"
            >
              <!-- 图标（entry 覆盖 → 回落分类图标） -->
              <span class="flex h-8 w-8 shrink-0 items-center justify-center rounded-[8px] bg-sidebar text-ink-secondary">
                <span v-if="iconOf(cat, entry).kind === 'emoji'" class="text-[17px] leading-none">
                  {{ iconOf(cat, entry).value }}
                </span>
                <SvgIcon v-else :svg="iconOf(cat, entry).value" :size="17" />
              </span>
              <span class="min-w-0 flex-1">
                <span class="block truncate text-[14px] font-medium text-ink">{{ entry.name }}</span>
                <span v-if="summaryOf(entry)" class="block truncate text-[11px] text-ink-faint">
                  {{ summaryOf(entry) }}
                </span>
              </span>
            </div>
          </div>
        </div>
      </div>
    </template>
  </div>
</template>
