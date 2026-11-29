<script setup lang="ts">
/**
 * 主框架（2026-09-06 千问办公客户端形态改版）：顶部应用栏 / 侧栏（可折叠）/ 主工作区 /
 * 底部状态栏。目录渲染全部来自 GET /app-catalog（mock 先行），角色差异化由接口下发内容
 * 驱动（A1）。顶栏整条为 CS 客户端拖拽区（原生窗控 overlay 落在其右侧留白），侧栏品牌
 * 行并入顶栏避免重复。
 * 2026-09-20 移动端 B/S 批次：≤767px 侧栏改全屏高度覆盖抽屉（fixed overlay+蒙层，
 * 蒙层点击/路由跳转自动收起），桌面折叠行为零变化；对话区左右栏组件自身已有
 * hidden lg:/xl: 断点，窄屏自然单列。
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useCatalogStore } from '../stores/catalog'
import { useChatStore } from '../stores/chat'
import { useLocaleStore } from '../stores/locale'
import { useIsMobile } from '../composables/useIsMobile'
import ModeSwitch from '../components/sidebar/ModeSwitch.vue'
import AppCategoryTree from '../components/sidebar/AppCategoryTree.vue'
import DevMenuList from '../components/sidebar/DevMenuList.vue'
import UserMgmtPanel from '../components/sidebar/UserMgmtPanel.vue'
import RecentChatsPanel from '../components/sidebar/RecentChatsPanel.vue'
import UserCard from '../components/sidebar/UserCard.vue'
import AppStatusBar from '../components/layout/AppStatusBar.vue'
import CommandPalette from '../components/layout/CommandPalette.vue'
import BrandLogo from '../components/brand/BrandLogo.vue'
import { useSkin } from '../composables/useSkin'
import { isDesktopClient, useHealthStatus } from '../composables/useHealthStatus'
import WinControls from '../components/common/WinControls.vue'

const catalog = useCatalogStore()
const chat = useChatStore()
const health = useHealthStatus()
const localeStore = useLocaleStore()
const route = useRoute()
const router = useRouter()
const { isMobile } = useIsMobile()
const { skin } = useSkin()
/** ChatGPT 版式专属侧栏件（新聊天一级入口 + 最近段）；办公版式零变化 */
const isChatgptSkin = computed(() => skin.value === 'chatgpt')
/** 开发态入口文案（2.1.65）：固定「新的任务」，不走后端 i18n 表（历史表值为「新聊天」） */
const newTaskLabel = computed(() => (localeStore.isEn ? 'New task' : '新的任务'))

/** 命令面板（第 3 期外壳）：Ctrl/⌘+K 或图标轨/侧栏搜索钮唤起 */
const paletteOpen = ref(false)

/** 侧栏折叠（千问办公左上面板钮；localStorage 记忆，'0'=折叠） */
const sidebarCollapsed = ref(localStorage.getItem('m10.sidebar') === '0')

/** 移动端抽屉开合（与桌面折叠状态互不干扰；关闭时 translate 滑出而非移除） */
const mobileNavOpen = ref(false)

function toggleSidebar(): void {
  if (isMobile.value) {
    mobileNavOpen.value = !mobileNavOpen.value
    return
  }
  sidebarCollapsed.value = !sidebarCollapsed.value
  localStorage.setItem('m10.sidebar', sidebarCollapsed.value ? '0' : '1')
}

// 路由跳转即收抽屉（点菜单/卡片导航后主区已切换，抽屉不再遮挡）；退出窄屏同步复位
watch(
  () => route.fullPath,
  () => {
    if (mobileNavOpen.value) mobileNavOpen.value = false
  },
)
watch(isMobile, (m) => {
  if (!m) mobileNavOpen.value = false
})

/** 桌面沿用宽度折叠；≤767px 改覆盖式抽屉（fixed 覆盖层，开合走 hidden 免 transform 动画时钟依赖） */
const asideClass = computed(() => {
  if (isMobile.value) {
    return mobileNavOpen.value
      ? 'fixed inset-y-0 left-0 z-40 w-sidebar min-w-sidebar shadow-2xl'
      : 'hidden'
  }
  return sidebarCollapsed.value ? 'w-0 min-w-0 border-r-0' : 'w-sidebar min-w-sidebar'
})

onMounted(() => {
  // 失败不抛出：401 由 http 层自动续期，其他错误在侧栏内展示重试入口
  catalog.fetchCatalog().catch(() => {})
  window.addEventListener('keydown', onGlobalKeydown)
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', onGlobalKeydown)
})

/** 图标轨「新建对话」：清会话上下文回空白对话（AppCategoryTree 切智能体同口径） */
function newChat(): void {
  chat.startNew()
  if (route.path !== '/chat') void router.push('/chat')
}

/** Ctrl/⌘+K 唤起/收起命令面板（拦截浏览器默认搜索聚焦） */
function onGlobalKeydown(e: KeyboardEvent): void {
  if ((e.ctrlKey || e.metaKey) && !e.altKey && (e.key === 'k' || e.key === 'K')) {
    e.preventDefault()
    paletteOpen.value = !paletteOpen.value
  }
}
</script>

<template>
  <div class="flex h-screen flex-col overflow-hidden bg-white">
    <!-- ===== 顶部应用栏（40px；2.1.67 自绘窗控贴右缘，浏览器模式无此钮） ===== -->
    <header class="flex h-10 shrink-0 items-center gap-2.5 border-b border-line bg-white pl-3">
      <button
        type="button"
        title="折叠/展开侧栏"
        class="sidebar-toggle flex h-7 w-7 items-center justify-center rounded-md text-ink-secondary transition-colors duration-150 hover:bg-primary-light hover:text-ink"
        @click="toggleSidebar"
      >
        <svg viewBox="0 0 24 24" class="h-4 w-4" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
          <rect x="3" y="4" width="18" height="16" rx="3" />
          <path d="M9.5 4v16" />
        </svg>
      </button>
      <div class="flex items-center">
        <BrandLogo :size="22" with-text text-class="text-[14px] text-ink" />
      </div>

      <!-- 右上角版本号（2026-09-17）：/health app_version，与底栏同源；CS 模式右缘避让原生窗控 overlay -->
      <div
        class="ml-auto flex select-none items-center gap-2 text-[11px] text-ink-faint"
        :class="isDesktopClient ? 'mr-2' : 'mr-3'"
      >
        <!-- 042 多语言：中/EN 即时切换（localStorage 持久；菜单/分类名走 sys_i18n bundle） -->
        <div class="flex items-center overflow-hidden rounded-full border border-line text-[11px]">
          <button
            type="button"
            class="px-2 py-0.5 transition-colors"
            :class="!localeStore.isEn ? 'bg-primary text-white' : 'text-ink-secondary hover:bg-sidebar'"
            @click="localeStore.setLocale('zh-CN')"
          >中</button>
          <button
            type="button"
            class="px-2 py-0.5 transition-colors"
            :class="localeStore.isEn ? 'bg-primary text-white' : 'text-ink-secondary hover:bg-sidebar'"
            @click="localeStore.setLocale('en-US')"
          >EN</button>
        </div>
        <span v-if="health.version.value !== ''">v{{ health.version.value }}</span>
      </div>
      <!-- 2.1.67 自绘窗控：仅桌面客户端渲染，贴右缘 -->
      <WinControls v-if="isDesktopClient" class="ml-1 h-full" />
    </header>

    <div class="relative flex min-h-0 flex-1">
      <!-- 移动端抽屉蒙层（≤767px 且抽屉展开时渲染） -->
      <div
        v-if="isMobile && mobileNavOpen"
        class="fixed inset-0 z-30 bg-black/30"
        @click="mobileNavOpen = false"
      ></div>
      <!-- ===== 图标轨（第 3 期外壳）：52px 常驻动作轨。仅 ChatGPT 版式显示
           （office 版式由 main.css 的 .app-rail 规则隐藏，单 DOM 不分叉）；<1024px 随侧栏抽屉化一并隐藏 ===== -->
      <nav
        class="app-rail hidden w-[52px] shrink-0 flex-col items-center gap-1 border-r border-line bg-sidebar py-2 lg:flex"
      >
        <button
          type="button"
          title="折叠/展开侧栏"
          class="rail-btn"
          @click="toggleSidebar"
        >
          <svg viewBox="0 0 24 24" class="h-[18px] w-[18px]" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
            <rect x="3" y="4" width="18" height="16" rx="3" />
            <path d="M9.5 4v16" />
          </svg>
        </button>
        <!-- 2.1.65：新建对话入口仅开发态出现（企业应用态不提供新对话） -->
        <button v-if="catalog.mode === 'dev'" type="button" title="新建对话" class="rail-btn" @click="newChat">
          <svg viewBox="0 0 24 24" class="h-[18px] w-[18px]" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
            <path d="M12 5v14M5 12h14" />
          </svg>
        </button>
        <button type="button" title="搜索（Ctrl K）" class="rail-btn" @click="paletteOpen = true">
          <svg viewBox="0 0 24 24" class="h-[18px] w-[18px]" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
            <circle cx="11" cy="11" r="7" />
            <path d="m20 20-3.6-3.6" />
          </svg>
        </button>
        <button
          v-if="catalog.hasDevPanel"
          type="button"
          title="历史会话"
          class="rail-btn"
          @click="router.push('/dev/history')"
        >
          <svg viewBox="0 0 24 24" class="h-[18px] w-[18px]" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
            <path d="M21 12a9 9 0 1 1-3.5-7.1" />
            <path d="M12 7.5V12l3 2" />
          </svg>
        </button>
        <div class="flex-1"></div>
        <button type="button" title="个人设置" class="rail-btn" @click="router.push('/settings')">
          <svg viewBox="0 0 24 24" class="h-[18px] w-[18px]" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
            <path d="M12 3.5l1.6 1.9 2.4-.4.6 2.4 2.2 1-1 2.2 1.4 2-1.9 1.4v2.4l-2.4.5-1 2.2-2.2-1-2.2 1-1-2.2-2.4-.5v-2.4L4.3 15l1.4-2-1-2.2 2.2-1 .6-2.4 2.4.4z" />
            <circle cx="12" cy="12" r="2.6" />
          </svg>
        </button>
      </nav>

      <!-- ===== 左侧栏（桌面 280px，验收 A3；千问风白底；可折叠；≤767px 覆盖抽屉） ===== -->
      <aside
        class="flex min-h-0 flex-col overflow-hidden border-r border-line bg-side transition-[width] duration-200"
        :class="asideClass"
      >
        <div class="flex min-h-0 w-sidebar min-w-sidebar flex-1 flex-col">
          <!-- 模式切换（仅当用户具备开发面板时渲染，A1 角色差异化） -->
          <ModeSwitch v-if="catalog.hasDevPanel" />

          <!-- 「新聊天」一级入口（第 10 期 P02，仅 ChatGPT 版式 + 开发态）：
               2.1.65 拍板——企业应用态不提供该入口，只在开发态出现；文案固定「新的任务」 -->
          <button
            v-if="isChatgptSkin && catalog.mode === 'dev'"
            type="button"
            class="mx-3 mt-1 flex h-[34px] items-center gap-2 rounded-control border border-line px-2.5 text-[13px] font-medium text-ink transition-colors hover:bg-muted"
            @click="router.push('/chat/new')"
          >
            <svg viewBox="0 0 24 24" class="h-4 w-4 shrink-0" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
              <path d="M12 5v14M5 12h14" />
            </svg>
            <span class="flex-1 text-left">{{ newTaskLabel }}</span>
          </button>

          <!-- 命令面板入口（第 3 期外壳）：替代「翻侧栏分组 + 历史页搜索」两条旧路径。
               第 17 期：ChatGPT 皮下搜索下移到「最近」栏上方（见下方常驻块），办公版式保持原位 -->
          <button
            v-if="!isChatgptSkin"
            type="button"
            class="mx-3 mt-1 flex h-[34px] items-center gap-2 rounded-control px-2.5 text-[13px] text-ink-faint transition-colors hover:bg-muted hover:text-ink-secondary"
            @click="paletteOpen = true"
          >
            <svg viewBox="0 0 24 24" class="h-4 w-4 shrink-0" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
              <circle cx="11" cy="11" r="7" />
              <path d="m20 20-3.6-3.6" />
            </svg>
            <span class="flex-1 text-left">{{ localeStore.t('main', 'search_hint', '搜索…') }}</span>
            <kbd class="shrink-0 rounded border border-line px-1 text-[10px] leading-4 text-ink-faint">Ctrl K</kbd>
          </button>

          <!-- 导航面板区（独立滚动；scrollbar-gutter 防折叠切换时布局跳动） -->
          <nav class="flex min-h-0 flex-1 flex-col overflow-y-auto pt-1 [scrollbar-gutter:stable]">
            <div v-if="catalog.loading && !catalog.catalog" class="px-5 py-6 text-nav text-ink-faint">
              目录加载中…
            </div>
            <div v-else-if="catalog.error" class="px-5 py-6 text-nav text-ink-faint">
              目录加载失败
              <button
                type="button"
                class="mt-2 block text-primary hover:underline"
                @click="catalog.fetchCatalog(true)"
              >
                点击重试
              </button>
            </div>
            <template v-else>
              <AppCategoryTree v-show="catalog.mode === 'app'" />
              <DevMenuList v-show="catalog.mode === 'dev'" />
            </template>
          </nav>

          <!-- 搜索 + 「最近」段（第 17 期：ChatGPT 皮下搜索下移，钉在最近栏上方常驻；
               办公版式无最近段，搜索保留在侧栏顶部原位） -->
          <template v-if="isChatgptSkin">
            <button
              type="button"
              class="mx-3 mb-1 flex h-[34px] shrink-0 items-center gap-2 rounded-control px-2.5 text-[13px] text-ink-faint transition-colors hover:bg-muted hover:text-ink-secondary"
              @click="paletteOpen = true"
            >
              <svg viewBox="0 0 24 24" class="h-4 w-4 shrink-0" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
                <circle cx="11" cy="11" r="7" />
                <path d="m20 20-3.6-3.6" />
              </svg>
              <span class="flex-1 text-left">{{ localeStore.t('main', 'search_hint', '搜索…') }}</span>
              <kbd class="shrink-0 rounded border border-line px-1 text-[10px] leading-4 text-ink-faint">Ctrl K</kbd>
            </button>
            <RecentChatsPanel />
          </template>

          <!-- 用户区：用户管理折叠面板（sys，按权限下发）+ 当前用户卡片（shrink-0 恒贴底，不被长分类挤出） -->
          <div class="shrink-0 border-t border-line bg-side px-4 py-3">
            <UserMgmtPanel v-if="catalog.hasSysPanel" />
            <UserCard />
          </div>
        </div>
      </aside>

      <!-- ===== 主工作区 ===== -->
      <main class="flex min-w-0 flex-1 flex-col bg-white">
        <router-view />
      </main>
    </div>

    <!-- ===== 底部状态栏（连接状态 + 版本） ===== -->
    <AppStatusBar />

    <!-- 命令面板（Ctrl/⌘+K；Teleport 到 body） -->
    <CommandPalette v-model:open="paletteOpen" />
  </div>
</template>
