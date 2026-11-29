/** 目录 store：目录树、面板模式（app/dev）、当前选中智能体、输入框回填信号 */
import { defineStore } from 'pinia'
import { getAppCatalog } from '../api/catalog'
import { persistPanelMode, readPersistedPanelMode } from './catalog-context-persist'
import type {
  AppCatalog,
  CatalogCategory,
  CatalogEntry,
  CatalogEntrySkill,
  CatalogEntryWebapp,
  CatalogMenu,
  CatalogSection,
  CatalogUser,
  QuickAction,
} from '../types'

export type PanelMode = 'app' | 'dev'

/** 技能默认预填文本（迭代 11）：@code（名称）：说明，多技能逐行；名称缺省或与 code 同名时省略括号 */
function skillPrefillText(skills: CatalogEntrySkill[]): string {
  return skills
    .map((s) => {
      const label = s.name && s.name !== s.code ? `（${s.name}）` : ''
      return `@${s.code}${label}${s.description ? `：${s.description}` : ''}`
    })
    .join('\n')
}

/** 当前选中智能体（徽标 + 引导词回填）。
 *  迭代 6（D6-13）：应用条目携带覆盖语义字段（icon/preset_prompts/tools_enabled），
 *  欢迎态 chips 与 chat 入参 entry_id 由此驱动。
 *  迭代 11：skills/webapp 随条目下发——技能供对话框默认预填「@code+说明」，
 *  webapp 供欢迎态渲染看板缩略图（ChatHome 消费）。 */
export interface SelectedAgent {
  entryId: number
  agentCode: string
  name: string
  welcomePrompt: string
  /** 预置提示词 chips（点击=直接发送非回填；空数组=无 chips 态，走引导词回填旧行为） */
  presetPrompts: string[]
  /** 应用图标（null=回落分类图标） */
  iconSvg: string | null
  /** 数据查询工具闸口（D6-12；展示层不使用，发送时 entry_id 透传给服务端判定） */
  toolsEnabled: boolean
  /** 应用条目维度对话框显示闸（037；通用智能体条目恒显示，判定在 ChatHome） */
  chatInputEnabled: boolean
  /** 智能体绑定的技能（应用入口默认预填「@code+简单使用说明」） */
  skills: CatalogEntrySkill[]
  /** 智能体绑定的网页小程序（欢迎态看板缩略图；null=无绑定） */
  webapp: CatalogEntryWebapp | null
}

interface CatalogState {
  catalog: AppCatalog | null
  loading: boolean
  error: string | null
  mode: PanelMode
  currentAgent: SelectedAgent | null
  /** 已展开分类 code 集合（手风琴） */
  expanded: Record<string, boolean>
  /** 应用态分组展开状态（key='ai-brain'|'biz'；组头整组收缩，AI大脑默认展开、业务分类默认收缩） */
  groupExpanded: Record<string, boolean>
  /** 企业应用浏览页当前分类 code（第 6 期 P07：展开分类=进该分类横幅+卡片墙，收起=回品牌默认页；null=不渲染浏览页） */
  browseCategory: string | null
  /** 开发面板分组显式展开状态（key=String(section)；缺省视为收缩，含当前选中菜单的组例外由视图判定） */
  devExpanded: Record<string, boolean>
  /** 用户管理折叠区开关（sys 面板） */
  sysOpen: boolean
  /** 输入框回填信号：seq 自增触发（同文本重复点击也生效），text 为回填内容 */
  fillSeq: number
  fillText: string
  /** InputCard 已消费的回填序号（品牌默认态首点条目时输入卡未挂载，挂载后凭差值补发一次，防陈旧重放） */
  fillConsumed: number
}

export const useCatalogStore = defineStore('catalog', {
  state: (): CatalogState => ({
    catalog: null,
    loading: false,
    error: null,
    mode: 'app',
    currentAgent: null,
    expanded: {},
    groupExpanded: { 'ai-brain': true, biz: false },
    browseCategory: null,
    devExpanded: {},
    sysOpen: false,
    fillSeq: 0,
    fillText: '',
    fillConsumed: 0,
  }),
  getters: {
    /** 目录接口 user 块（用户卡片展示主口径） */
    user: (s): CatalogUser | null => s.catalog?.user ?? null,
    categories: (s): CatalogCategory[] => s.catalog?.app_panel.categories ?? [],
    devSections: (s): CatalogSection[] => s.catalog?.dev_panel.sections ?? [],
    sysMenus: (s): CatalogMenu[] => s.catalog?.sys_panel.menus ?? [],
    quickActions: (s): QuickAction[] => s.catalog?.quick_actions ?? [],
    /** 是否具备开发面板（A1：无权限角色不渲染模式切换与开发树） */
    hasDevPanel(): boolean {
      return this.devSections.length > 0
    },
    /** 是否具备用户管理区（A1） */
    hasSysPanel(): boolean {
      return this.sysMenus.length > 0
    },
  },
  actions: {
    /** 拉取目录（默认只拉一次；force=true 强制刷新） */
    async fetchCatalog(force = false): Promise<void> {
      if (this.catalog && !force) return
      this.loading = true
      this.error = null
      try {
        this.catalog = await getAppCatalog()
        // 无开发面板权限时强制回到企业应用模式（A1 角色差异化）
        if (this.mode === 'dev' && this.devSections.length === 0) this.mode = 'app'
        // 刷新回现场（2026-09-09·二）：mode 与选中智能体是内存态，刷新即丢——目录就绪后
        // 从 sessionStorage 恢复（首次拉取才跑；登录后 fetchCatalog 即首次）
        this.restorePersistedContext()
      } catch (e) {
        this.error = e instanceof Error ? e.message : '目录加载失败'
        throw e
      } finally {
        this.loading = false
      }
    },

    /** 恢复持久化面板模式（带 dev 权限守卫）。2026-09-09 拍板统一刷新语义：刷新=登录
     *  落地态——仅侧栏菜单/面板模式回归，应用条目与会话不自动恢复（主区品牌默认页）。 */
    restorePersistedContext(): void {
      const saved = readPersistedPanelMode()
      if (saved === null) return
      if (saved === 'dev' && this.devSections.length === 0) this.mode = 'app'
      else this.mode = saved
    },

    setMode(mode: PanelMode): void {
      this.mode = mode
      persistPanelMode(mode)
    },

    toggleCategory(code: string): void {
      const next = !this.expanded[code]
      this.expanded[code] = next
      // 第 6 期（设计稿 P07）：展开分类=主区落该分类「横幅 + 卡片墙」浏览页，收起=回品牌默认页
      this.browseCategory = next ? code : null
    },

    /** 应用态分组整组收缩切换（AI大脑/业务分类组头） */
    toggleGroup(key: string): void {
      this.groupExpanded[key] = !this.groupExpanded[key]
    },

    /** 开发面板分组折叠切换（缺省视为收缩；首次点击置展开） */
    toggleDevSection(section: number): void {
      const key = String(section)
      this.devExpanded[key] = this.devExpanded[key] !== true
    },

    toggleSys(): void {
      this.sysOpen = !this.sysOpen
    },

    /**
     * 选中智能体：置当前徽标 + 引导词回填输入框（光标置尾由 InputCard 处理）。
     * 迭代 6（PRD 5.3）：应用条目带预置提示词时不回填输入框——欢迎语按覆盖渲染为欢迎态文本，
     * chips 点击=直接发送；无预置提示词的存量条目维持引导词回填旧行为（零漂移）。
     * 迭代 11：绑定技能的条目对话框默认预填「@code+简单使用说明」（优先于引导词回填）。
     * 迭代 11：切换条目（前一条目存在且不同）时对话框针对性刷新——chips 条目清掉上一条目残留，
     * 同条目重复点击不动（防误清用户已编辑内容）。
     */
    selectAgent(entry: CatalogEntry): void {
      const prev = this.currentAgent
      this.currentAgent = {
        entryId: entry.entry_id,
        agentCode: entry.agent_code,
        name: entry.name,
        welcomePrompt: entry.welcome_prompt ?? '',
        presetPrompts: [...entry.preset_prompts],
        iconSvg: entry.icon_svg,
        toolsEnabled: entry.tools_enabled,
        chatInputEnabled: entry.chat_input_enabled !== false,
        skills: (entry.skills ?? []).map((s) => ({ ...s })),
        webapp: entry.webapp ?? null,
      }
      if (entry.preset_prompts.length === 0) {
        const skillPrefill = skillPrefillText(entry.skills ?? [])
        this.fillInput(skillPrefill !== '' ? skillPrefill : (entry.welcome_prompt ?? ''))
      } else if (prev !== null && prev.entryId !== entry.entry_id) {
        this.fillInput('')
      }
    },

    /** 回填输入框（快捷操作 action.text / 智能体引导词共用通道） */
    fillInput(text: string): void {
      this.fillText = text
      this.fillSeq += 1
    },

    /**
     * 会话续聊时同步当前智能体徽标（名称实时取会话详情 join 的元数据，禁快照）；
     * entryId=0 表示非目录来源（不回填引导词、不高亮目录树条目）。
     * 输入区「选择智能体」浮层选中亦走此通道（entryId=0 独立对话态，同 /chat/new 语义）。
     */
    setCurrentAgentBrief(brief: { agentCode: string; name: string }): void {
      this.currentAgent = {
        entryId: 0,
        agentCode: brief.agentCode,
        name: brief.name,
        welcomePrompt: '',
        presetPrompts: [],
        iconSvg: null,
        toolsEnabled: true,
        chatInputEnabled: true,
        skills: [],
        webapp: null,
      }
    },

    /** 登出 / 会话过期时清空全部目录态 */
    reset(): void {
      persistPanelMode(null)
      this.catalog = null
      this.loading = false
      this.error = null
      this.mode = 'app'
      this.currentAgent = null
      this.expanded = {}
      this.groupExpanded = { 'ai-brain': true, biz: false }
      this.devExpanded = {}
      this.sysOpen = false
      this.fillSeq = 0
      this.fillText = ''
      this.fillConsumed = 0
    },
  },
})
