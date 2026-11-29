<script setup lang="ts">
/**
 * 开发菜单渲染（数据全部来自 /app-catalog）：
 * 分组手风琴（2026-09-08：section 折叠头，默认收缩；含当前选中菜单的组自动展开，显式收起除外）、
 * 动态角标（badge 为 null 隐藏，严禁回填假数字）、
 * 选中态浅灰圆角块（2026-09-05 千问风改版，原左侧蓝条已移除）。
 * 菜单超高由 MainView 侧栏 nav overflow-y-auto 承载（细滚动条全局样式）。
 */
import { useRoute, useRouter } from 'vue-router'
import { useCatalogStore } from '../../stores/catalog'
import { useLocaleStore } from '../../stores/locale'
import { useSkin } from '../../composables/useSkin'
import type { CatalogSection } from '../../types'
import SvgIcon from '../common/SvgIcon.vue'

const catalog = useCatalogStore()
const localeStore = useLocaleStore()
const route = useRoute()
const router = useRouter()
const { skin } = useSkin()

/** 第 18 期：ChatGPT 皮顶部已有「新聊天」大按钮，构建组里的「新建对话」（dev-new-chat）
 * 与其重复——皮下隐藏（办公皮无顶部入口，保留）。徽标数与手风琴逻辑同用过滤后清单。 */
function visibleMenus(section: CatalogSection): CatalogSection['menus'] {
  if (skin.value !== 'chatgpt') return section.menus
  return section.menus.filter((m) => m.code !== 'dev-new-chat')
}

/** 分组名映射（UI 框架文本；后端 section 仅序号无名称，未知序号兜底「分组 N」；042 随语言切换） */
const SECTION_NAMES: Record<number, string> = { 1: '构建', 2: '资源', 3: '观测', 4: '同步' }
const SECTION_NAMES_EN: Record<number, string> = { 1: 'Build', 2: 'Resources', 3: 'Insights', 4: 'Sync' }

function sectionName(section: number): string {
  if (localeStore.isEn) {
    return SECTION_NAMES_EN[section] ?? `Group ${section}`
  }
  return SECTION_NAMES[section] ?? `分组 ${section}`
}

function isCollapsed(section: CatalogSection): boolean {
  const explicit = catalog.devExpanded[String(section.section)]
  if (explicit !== undefined) return !explicit
  // 缺省收缩；唯一例外：当前路由停在本组菜单上时展开，避免选中项被藏住
  return !visibleMenus(section).some((m) => m.route !== null && m.route === route.path)
}

function onMenuClick(itemRoute: string | null): void {
  if (itemRoute) router.push(itemRoute)
}
</script>

<template>
  <div class="flex flex-col pb-2">
    <!-- 面板标签（原型 .panel-label，UI 框架文本） -->
    <div class="px-5 pb-1.5 pt-3.5 text-[11px] font-semibold uppercase tracking-[0.5px] text-ink-faint">
      开发
    </div>

    <template v-for="(section, si) in catalog.devSections" :key="section.section">
      <!-- section 分隔线（第一段之前不渲染，原型 .dev-separator） -->
      <div v-if="si > 0" class="mx-3 my-2 h-px bg-line" />

      <!-- 分组折叠头（手风琴：名称 + 菜单数 + 旋转箭头；默认收缩，选中项所在组自动展开） -->
      <div
        class="flex cursor-pointer select-none items-center px-5 py-2 text-nav transition-colors duration-150 hover:bg-primary-light"
        :class="isCollapsed(section) ? 'text-primary-hover' : 'font-semibold text-ink'"
        @click="catalog.toggleDevSection(section.section)"
      >
        <span class="flex-1 truncate">{{ sectionName(section.section) }}</span>
        <span class="mr-1.5 rounded-md bg-primary-soft px-1.5 py-px text-[10px] text-ink-secondary">
          {{ visibleMenus(section).length }}
        </span>
        <span
          class="w-4 text-center text-[11px] text-ink-faint transition-transform duration-200"
          :class="isCollapsed(section) ? '' : 'rotate-90'"
        >▶</span>
      </div>

      <!-- 菜单项（千问风选中=浅灰圆角块；动态角标 null 隐藏） -->
      <div v-show="!isCollapsed(section)">
        <div
          v-for="menu in visibleMenus(section)"
          :key="menu.code"
          class="dev-menu-item mx-2.5 flex cursor-pointer items-center rounded-lg px-2.5 py-[9px] text-nav transition-all duration-150"
          :class="
            route.path === menu.route
              ? 'bg-primary-light font-medium text-ink'
              : 'text-primary-hover hover:bg-primary-light'
          "
          @click="onMenuClick(menu.route)"
        >
          <span class="mr-2.5 flex h-5 w-5 shrink-0 items-center justify-center">
            <SvgIcon :svg="menu.icon_svg" :size="16" />
          </span>
          <span class="flex-1 truncate">{{ localeStore.t('menu', menu.code, menu.name) }}</span>
          <span
            v-if="menu.badge !== null"
            class="rounded-lg bg-primary-soft px-1.5 py-px text-[10px] text-ink-secondary"
          >{{ menu.badge }}</span>
        </div>
      </div>
    </template>
  </div>
</template>
