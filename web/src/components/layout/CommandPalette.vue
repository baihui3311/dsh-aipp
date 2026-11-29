<script setup lang="ts">
/**
 * 命令面板（第 3 期外壳，设计稿合并版 P06）：Ctrl/⌘+K 或图标轨/侧栏搜索钮唤起，
 * 一处覆盖「翻侧栏分组」与「历史页搜索」两条旧路径。
 * 结果集按当前工作区与权限点过滤——企业应用态不出开发页面，业务用户看不到未授权菜单；
 * 数据全部来自 /app-catalog 与 chat store 已加载的会话，不发新请求、不猜权限。
 * 键盘：↑↓ 移动、Enter 打开、Esc 关闭；鼠标点击即执行并关闭。
 * 文案来自 components/layout/texts.json（UI 框架层常量）。
 */
import { computed, nextTick, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ApiError } from '../../api/http'
import { useCatalogStore } from '../../stores/catalog'
import { useChatStore, chatErrorText } from '../../stores/chat'
import { useLocaleStore } from '../../stores/locale'
import { useToast } from '../../composables/useToast'
import type { ChatSessionSummary } from '../../types'
import texts from './texts.json'

const open = defineModel<boolean>('open', { default: false })

const router = useRouter()
const catalog = useCatalogStore()
const chat = useChatStore()
const localeStore = useLocaleStore()
const toast = useToast()
const t = texts.palette

type GroupKey = 'page' | 'app' | 'session' | 'action'
interface PaletteItem {
  key: string
  group: GroupKey
  label: string
  sub: string
  run: () => void
}

const q = ref('')
const active = ref(0)
const inputEl = ref<HTMLInputElement | null>(null)
const listEl = ref<HTMLElement | null>(null)

const GROUP_ORDER: GroupKey[] = ['action', 'page', 'app', 'session']
const GROUP_LABEL: Record<GroupKey, string> = {
  page: t.group_page,
  app: t.group_app,
  session: t.group_session,
  action: t.group_action,
}

function goChatWithAgent(agentCode: string, entryId: number): void {
  if (chat.sessionId !== null || chat.messages.length > 0) chat.startNew()
  void router.push({ path: '/chat', query: { agent: agentCode, entry: String(entryId) } })
}

async function openSession(s: ChatSessionSummary): Promise<void> {
  chat.previewMode = false
  try {
    await chat.openSession(s.id)
    void router.push('/chat')
  } catch (e) {
    toast.show(e instanceof ApiError ? chatErrorText(e.code) : chatErrorText(-1), 'error')
  }
}

/** 全量候选（按工作区与权限裁剪；未授权项本就不在目录里） */
const allItems = computed<PaletteItem[]>(() => {
  const items: PaletteItem[] = []
  const inDev = catalog.mode === 'dev'

  items.push({
    key: 'a-new',
    group: 'action',
    label: t.act_new_chat,
    sub: t.act_new_chat_sub,
    run: () => {
      chat.startNew()
      void router.push('/chat')
    },
  })
  if (catalog.hasDevPanel) {
    items.push({
      key: 'a-switch',
      group: 'action',
      label: inDev ? t.act_switch_app : t.act_switch_dev,
      sub: inDev
        ? localeStore.t('main', 'mode_app', '企业应用')
        : localeStore.t('main', 'mode_dev', '开发'),
      run: () => catalog.setMode(inDev ? 'app' : 'dev'),
    })
  }
  items.push({
    key: 'a-settings',
    group: 'action',
    label: t.act_settings,
    sub: t.act_settings_sub,
    run: () => void router.push('/settings'),
  })

  if (inDev) {
    for (const section of catalog.devSections) {
      for (const menu of section.menus) {
        const target = menu.route
        if (!target) continue
        items.push({
          key: `p-${menu.code}`,
          group: 'page',
          label: localeStore.t('menu', menu.code, menu.name),
          sub: t.sub_dev,
          run: () => void router.push(target),
        })
      }
    }
    for (const menu of catalog.sysMenus) {
      const target = menu.route
      if (!target) continue
      items.push({
        key: `p-${menu.code}`,
        group: 'page',
        label: localeStore.t('menu', menu.code, menu.name),
        sub: t.sub_sys,
        run: () => void router.push(target),
      })
    }
  } else {
    for (const cat of catalog.categories) {
      for (const entry of cat.entries) {
        items.push({
          key: `e-${entry.entry_id}`,
          group: 'app',
          label: entry.name,
          sub: localeStore.t('menu', `cat:${cat.code}`, cat.name),
          run: () => {
            catalog.selectAgent(entry)
            goChatWithAgent(entry.agent_code, entry.entry_id)
          },
        })
      }
    }
  }

  for (const s of chat.sessions.slice(0, 30)) {
    items.push({
      key: `s-${s.id}`,
      group: 'session',
      label: s.title,
      sub: s.agent_name,
      run: () => void openSession(s),
    })
  }
  return items
})

/** 过滤 + 分组（组内保持目录顺序；无查询词时每组限量，避免长列表淹没操作项） */
const groups = computed(() => {
  const tokens = q.value.trim().toLowerCase().split(/\s+/).filter((x) => x !== '')
  const hit = (item: PaletteItem): boolean => {
    if (tokens.length === 0) return true
    const hay = `${item.label} ${item.sub}`.toLowerCase()
    return tokens.every((tk) => hay.includes(tk))
  }
  const cap = tokens.length === 0 ? { action: 4, page: 8, app: 8, session: 5 } : null
  return GROUP_ORDER.map((g) => {
    const all = allItems.value.filter((i) => i.group === g && hit(i))
    return { key: g, label: GROUP_LABEL[g], items: cap ? all.slice(0, cap[g]) : all }
  }).filter((grp) => grp.items.length > 0)
})

const flat = computed(() => groups.value.flatMap((g) => g.items))

watch(flat, () => {
  if (active.value >= flat.value.length) active.value = 0
})
watch(q, () => {
  active.value = 0
})

watch(open, (v) => {
  if (!v) return
  q.value = ''
  active.value = 0
  if (!chat.sessionsLoaded && !chat.sessionsLoading) chat.fetchSessions().catch(() => {})
  void nextTick(() => inputEl.value?.focus())
})

function move(step: number): void {
  const n = flat.value.length
  if (n === 0) return
  active.value = (active.value + step + n) % n
  void nextTick(() => {
    const el = listEl.value?.querySelector<HTMLElement>('[data-active="1"]')
    el?.scrollIntoView({ block: 'nearest' })
  })
}

function runItem(item: PaletteItem | undefined): void {
  if (!item) return
  open.value = false
  item.run()
}

function onInputKeydown(e: KeyboardEvent): void {
  if (e.key === 'ArrowDown') {
    e.preventDefault()
    move(1)
  } else if (e.key === 'ArrowUp') {
    e.preventDefault()
    move(-1)
  } else if (e.key === 'Enter') {
    e.preventDefault()
    runItem(flat.value[active.value])
  } else if (e.key === 'Escape') {
    e.preventDefault()
    open.value = false
  }
}
</script>

<template>
  <Teleport to="body">
    <div v-if="open" class="fixed inset-0 z-[80]">
      <div class="absolute inset-0 bg-black/25" @click="open = false"></div>
      <div class="absolute left-1/2 top-[12vh] w-[min(560px,calc(100vw-32px))] -translate-x-1/2">
        <div class="overflow-hidden rounded-card border border-line bg-white shadow-pop">
          <!-- 搜索行 -->
          <div class="flex items-center gap-2.5 border-b border-line px-4 py-3">
            <svg viewBox="0 0 24 24" class="h-4 w-4 shrink-0 text-ink-faint" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round">
              <circle cx="11" cy="11" r="7" />
              <path d="m20 20-3.6-3.6" />
            </svg>
            <input
              ref="inputEl"
              v-model="q"
              type="text"
              class="min-w-0 flex-1 bg-transparent text-[15px] text-ink outline-none placeholder:text-ghost"
              :placeholder="t.placeholder"
              role="combobox"
              aria-expanded="true"
              aria-controls="cmd-list"
              @keydown="onInputKeydown"
            />
            <kbd class="shrink-0 rounded border border-line px-1.5 py-px text-[11px] text-ink-faint">Esc</kbd>
          </div>

          <!-- 结果 -->
          <div id="cmd-list" ref="listEl" class="max-h-[52vh] overflow-y-auto p-1.5" role="listbox">
            <div v-if="flat.length === 0" class="px-3 py-8 text-center text-[13px] text-ink-faint">
              {{ t.empty }}
            </div>
            <template v-for="grp in groups" :key="grp.key">
              <div class="px-2.5 pb-1 pt-2 text-[11px] font-semibold tracking-[0.4px] text-ink-faint">
                {{ grp.label }}
              </div>
              <button
                v-for="item in grp.items"
                :key="item.key"
                type="button"
                role="option"
                :data-active="flat[active]?.key === item.key ? '1' : '0'"
                :aria-selected="flat[active]?.key === item.key"
                class="flex w-full items-center gap-2.5 rounded-control px-2.5 py-2 text-left transition-colors duration-100"
                :class="flat[active]?.key === item.key ? 'bg-primary-light' : 'hover:bg-primary-light'"
                @click="runItem(item)"
                @mouseenter="active = flat.findIndex((x) => x.key === item.key)"
              >
                <span class="flex h-5 w-5 shrink-0 items-center justify-center text-ink-faint">
                  <svg v-if="item.group === 'page'" viewBox="0 0 24 24" class="h-4 w-4" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="3.5" y="4" width="17" height="16" rx="3" /><path d="M9.5 4v16" /></svg>
                  <svg v-else-if="item.group === 'app'" viewBox="0 0 24 24" class="h-4 w-4" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="3.5" y="3.5" width="7" height="7" rx="1.8" /><rect x="13.5" y="3.5" width="7" height="7" rx="1.8" /><rect x="3.5" y="13.5" width="7" height="7" rx="1.8" /><rect x="13.5" y="13.5" width="7" height="7" rx="1.8" /></svg>
                  <svg v-else-if="item.group === 'session'" viewBox="0 0 24 24" class="h-4 w-4" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12a8.5 8.5 0 1 1-3.2-6.6" /><path d="M8.5 11.5h7M8.5 8h4" /></svg>
                  <svg v-else viewBox="0 0 24 24" class="h-4 w-4" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M9 7 4.5 12 9 17M15 7l4.5 5L15 17" /></svg>
                </span>
                <span class="min-w-0 flex-1 truncate text-[13.5px] text-ink">{{ item.label }}</span>
                <span class="shrink-0 truncate text-[11.5px] text-ink-faint">{{ item.sub }}</span>
              </button>
            </template>
          </div>

          <!-- 脚注（窄屏上下堆叠，避免键位提示折行） -->
          <div class="flex flex-col gap-1 border-t border-line px-4 py-2 text-[11px] leading-4 text-ink-faint sm:flex-row sm:items-center sm:gap-3">
            <span class="whitespace-nowrap">{{ t.hint_keys }}</span>
            <span class="hidden flex-1 sm:inline"></span>
            <span>{{ t.hint_scope }}</span>
          </div>
        </div>
      </div>
    </div>
  </Teleport>
</template>
