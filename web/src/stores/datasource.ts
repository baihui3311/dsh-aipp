/**
 * DS 管理 store（任务分解-迭代3.md 8.T04；契约 7.2/7.3 + PRD 5.1~5.3）。
 *
 * 状态机：
 *   列表 fetchList（纯读缓存列，2026-10-16 起取消逐行懒心跳）→ 状态徽标读服务端回写列，
 *   连接测试只在用户主动点「测试连接」时经 testRow 单点发起（D3-11/R3-12 的心跳形态已下线）
 *   抽屉 create/edit 双态；密码编辑态留空=保持不变、非空=整体重置（D5，永不回显）
 *   视图 注册/注销/从库扫描；预览 AbortController 取消 + 50401/42901 错误卡片
 *
 * 错误文案经 dsErrorText/dsReasonText 按 code 分支（禁按 message，PRD 5.4 全量枚举）；
 * 文案集中在 components/datasource/texts.json（JSON 不在 *.vue/*.ts 硬编码扫描范围，
 * 与 mock 数据 JSON 同豁免口径，smoke_test.py 白名单注释由 T05 补记）。
 */
import { defineStore } from 'pinia'
import { ApiError, isAbortError } from '../api/http'
import * as dsApi from '../api/datasources'
import texts from '../components/datasource/texts.json'
import type {
  DatasourceCreateIn,
  DatasourceItem,
  DatasourceUpdateIn,
  DsPreviewOut,
  DsScanViewsOut,
  DsTableItem,
  DsTableRegItem,
  DsTestOut,
  DsViewItem,
  DsViewRegisterIn,
  SqlTemplate,
  TemplateCreateIn,
  TemplateTestOut,
  TemplateUpdateIn,
} from '../types'

const ERROR_TEXTS = texts.errors as Record<string, string>
const REASON_TEXTS = texts.reason as Record<string, string>

/** 错误文案（PRD 5.4 全量枚举，UI 框架层常量，按 code 分支禁按 message） */
export function dsErrorText(code: number): string {
  return ERROR_TEXTS[String(code)] ?? ERROR_TEXTS.fallback
}

/** 连接测试三分类原因文案（200 + reason_code，不走错误码，D3-4） */
export function dsReasonText(reason: string | null): string {
  if (reason === null) return ''
  return REASON_TEXTS[reason] ?? ''
}

export type PreviewLimit = 20 | 50 | 100

interface DatasourceState {
  /** 列表态 */
  items: DatasourceItem[]
  loading: boolean
  loaded: boolean
  /** 首接口失败业务码（40301 越权直达 → 统一错误面板；null=正常） */
  loadErrorCode: number | null
  /** 懒心跳/手动测试进行中（逐行转圈） */
  testingIds: number[]
  /** 最近一次测试结果（成功耗时/失败三分类，卡片内联展示） */
  lastResults: Record<number, DsTestOut>
  /** 抽屉态 */
  drawerOpen: boolean
  drawerMode: 'create' | 'edit'
  editing: DatasourceItem | null
  /** 视图面板态（展开中的 DS id；null=全部收起） */
  viewsForId: number | null
  views: DsViewItem[]
  viewsLoading: boolean
  includeHistory: boolean
  /** 表清单态（2026-09-10 表直查页签；随 viewsForId 展开加载） */
  tables: DsTableItem[]
  tablesLoading: boolean
  /** 数据表页签模式（2026-09-10 局部注册）：all=全库清单；local=已注册表白名单 */
  tablesMode: 'all' | 'local'
  tableRegs: DsTableRegItem[]
  tableRegsLoading: boolean
  /** 预览弹窗态（previewTableName 非 null=表直查模式，previewView 为 null） */
  previewOpen: boolean
  previewDsId: number | null
  previewView: DsViewItem | null
  previewTableName: string | null
  previewLimit: PreviewLimit
  previewLoading: boolean
  previewData: DsPreviewOut | null
  previewErrorCode: number | null
  /** SQL 模板态（迭代 4 PRD 5.3；面板 Tab 与视图并列，随 viewsForId 展开加载） */
  templates: SqlTemplate[]
  templatesLoading: boolean
  tplDrawerOpen: boolean
  tplDrawerMode: 'create' | 'edit'
  tplEditing: SqlTemplate | null
}

/** 预览中止通道（模块级非响应式；同时刻仅一条预览请求） */
let previewCtl: AbortController | null = null

export const useDatasourceStore = defineStore('datasource', {
  state: (): DatasourceState => ({
    items: [],
    loading: false,
    loaded: false,
    loadErrorCode: null,
    testingIds: [],
    lastResults: {},
    drawerOpen: false,
    drawerMode: 'create',
    editing: null,
    viewsForId: null,
    views: [],
    viewsLoading: false,
    includeHistory: false,
    tables: [],
    tablesLoading: false,
    tablesMode: 'all',
    tableRegs: [],
    tableRegsLoading: false,
    previewOpen: false,
    previewDsId: null,
    previewView: null,
    previewTableName: null,
    previewLimit: 20,
    previewLoading: false,
    previewData: null,
    previewErrorCode: null,
    templates: [],
    templatesLoading: false,
    tplDrawerOpen: false,
    tplDrawerMode: 'create',
    tplEditing: null,
  }),
  actions: {
    /** 授权面板增删后回读详情，刷新卡片 grant_count（迭代 13；失败静默不影响面板） */
    async refreshGrantCount(dsId: number): Promise<void> {
      try {
        const detail = await dsApi.getDatasource(dsId)
        const item = this.items.find((x) => x.id === dsId)
        if (item) item.grant_count = detail.grant_count
      } catch {
        // 刷新失败不阻塞授权面板操作
      }
    },
    /**
     * 列表加载（纯读缓存列）。
     *
     * 2026-10-16 流水页目录改版：取消 D3-11 的「进页逐行懒心跳」。原实现是 for 循环里
     * 对每一行 fire-and-forget 一个 testRow——7 条数据源就是 1 列表 + 7 测试 = 每页 8 个
     * 请求，与事故 #47（快速切页打爆 Redis 滑动窗口桶 → 整站报错）同一形态。
     * 状态徽标改为读服务端已回写的 status / last_test_at，测试只在用户主动点
     * 「测试连接」（列表 RowMenu 或详情 hero）时才发，即 testRow 单点调用。
     */
    async fetchList(): Promise<void> {
      this.loading = true
      this.loadErrorCode = null
      try {
        const data = await dsApi.listDatasources()
        this.items = data.items
        this.loaded = true
      } catch (e) {
        this.loadErrorCode = e instanceof ApiError ? e.code : -1
      } finally {
        this.loading = false
      }
    },

    /** 连接测试（三态：testingIds 转圈 → lastResults 成功耗时/失败三分类；错误码抛给调用方 toast） */
    async testRow(id: number): Promise<void> {
      if (this.testingIds.includes(id)) return
      this.testingIds.push(id)
      try {
        const r = await dsApi.testDatasource(id)
        this.lastResults[id] = r
        const item = this.items.find((x) => x.id === id)
        if (item) {
          // 镜像服务端懒心跳回写（R3-12）：成功 connected / 失败 error
          item.status = r.success ? 'connected' : 'error'
          item.last_test_at = new Date().toISOString()
          item.last_test_reason = r.success ? 'ok' : r.reason_code
        }
      } finally {
        this.testingIds = this.testingIds.filter((x) => x !== id)
      }
    },

    // ---------- 抽屉（新建/编辑） ----------

    openCreate(): void {
      this.drawerMode = 'create'
      this.editing = null
      this.drawerOpen = true
    },

    openEdit(item: DatasourceItem): void {
      this.drawerMode = 'edit'
      this.editing = item
      this.drawerOpen = true
    },

    closeDrawer(): void {
      this.drawerOpen = false
      this.editing = null
    },

    /** 新建保存：成功插入列表头（错误抛给抽屉内联/toast） */
    async saveCreate(payload: DatasourceCreateIn): Promise<void> {
      const item = await dsApi.createDatasource(payload)
      this.items = [item, ...this.items]
    },

    /** 编辑保存：成功原位替换（响应为最新口径；配置变更已被服务端复位 untested） */
    async saveEdit(id: number, payload: DatasourceUpdateIn): Promise<void> {
      const item = await dsApi.updateDatasource(id, payload)
      const idx = this.items.findIndex((x) => x.id === id)
      if (idx >= 0) this.items.splice(idx, 1, item)
      if (this.editing?.id === id) this.editing = item
    },

    /** 删除（级联删除其下视图注册行，D3-8；错误抛给调用方 toast） */
    async remove(id: number): Promise<void> {
      await dsApi.deleteDatasource(id)
      this.items = this.items.filter((x) => x.id !== id)
      if (this.viewsForId === id) this.closeViews()
      if (this.previewDsId === id) this.closePreview()
    },

    // ---------- 视图面板 ----------

    /** 展开/收起视图面板（同卡再点收起；展开即拉取已注册列表、模板列表与表清单） */
    async toggleViews(id: number): Promise<void> {
      if (this.viewsForId === id) {
        this.closeViews()
        return
      }
      this.viewsForId = id
      this.views = []
      this.templates = []
      this.tables = []
      this.tableRegs = []
      this.tablesMode = 'all'
      // 表清单不进 Promise.all：失败不得拖垮视图面板（数据表页签 onMounted 自拉取）
      await Promise.all([this.fetchViews(), this.fetchTemplates()])
    },

    closeViews(): void {
      this.viewsForId = null
      this.views = []
      this.includeHistory = false
      this.templates = []
      this.tables = []
      this.tableRegs = []
      this.tablesMode = 'all'
      this.closeTplDrawer()
    },

    /** 表清单加载（实连目标库 sys.tables；失败抛给面板 toast） */
    async fetchTables(): Promise<void> {
      if (this.viewsForId === null) return
      this.tablesLoading = true
      try {
        const data = await dsApi.listTables(this.viewsForId)
        this.tables = data.tables
      } finally {
        this.tablesLoading = false
      }
    },

    /** 局部注册清单加载（数据表页签「局部」模式；失败抛给面板 toast） */
    async fetchTableRegs(): Promise<void> {
      if (this.viewsForId === null) return
      this.tableRegsLoading = true
      try {
        this.tableRegs = await dsApi.listTableRegs(this.viewsForId)
      } finally {
        this.tableRegsLoading = false
      }
    },

    /** 切换全部/局部模式；首次切局部时拉取注册清单 */
    async setTablesMode(mode: 'all' | 'local'): Promise<void> {
      if (this.tablesMode === mode) return
      this.tablesMode = mode
      if (mode === 'local' && this.tableRegs.length === 0 && !this.tableRegsLoading) {
        await this.fetchTableRegs()
      }
    },

    /** 保存局部注册（PUT 全量替换；成功后原位更新注册清单） */
    async saveTableRegs(tableNames: string[]): Promise<void> {
      if (this.viewsForId === null) return
      this.tableRegs = await dsApi.saveTableRegs(this.viewsForId, tableNames)
    },

    async fetchViews(): Promise<void> {
      if (this.viewsForId === null) return
      this.viewsLoading = true
      try {
        const data = await dsApi.listViews(this.viewsForId, this.includeHistory)
        this.views = data.items
      } finally {
        this.viewsLoading = false
      }
    },

    /** 切换「显示已注销」（?include_unregistered=1 含历史，供审计对照） */
    async toggleHistory(): Promise<void> {
      this.includeHistory = !this.includeHistory
      await this.fetchViews()
    },

    /** 注册视图：成功插入列表头并同步卡片视图计数（错误抛给注册弹窗内联展示） */
    async register(payload: DsViewRegisterIn): Promise<void> {
      if (this.viewsForId === null) return
      const view = await dsApi.registerView(this.viewsForId, payload)
      this.views = [view, ...this.views]
      const item = this.items.find((x) => x.id === this.viewsForId)
      if (item) item.view_count += 1
    },

    /** 注销（软删）：默认列表移除该行；含历史模式原位标记 unregistered */
    async unregister(vid: number): Promise<void> {
      if (this.viewsForId === null) return
      await dsApi.unregisterView(this.viewsForId, vid)
      if (this.includeHistory) {
        const target = this.views.find((x) => x.id === vid)
        if (target) target.status = 'unregistered'
      } else {
        this.views = this.views.filter((x) => x.id !== vid)
      }
      const item = this.items.find((x) => x.id === this.viewsForId)
      if (item && item.view_count > 0) item.view_count -= 1
    },

    /** 从库扫描（R3-15；scan_error=true 不阻塞手工录入） */
    async scanLibraryViews(): Promise<DsScanViewsOut> {
      if (this.viewsForId === null) return { view_names: [] }
      return dsApi.scanViews(this.viewsForId)
    },

    // ---------- 预览弹窗 ----------

    /** 打开预览（默认 20 行立即查询） */
    openPreview(dsId: number, view: DsViewItem): void {
      this.previewDsId = dsId
      this.previewView = view
      this.previewTableName = null
      this.previewLimit = 20
      this.previewData = null
      this.previewErrorCode = null
      this.previewOpen = true
      void this.runPreview()
    },

    /** 打开表直查预览（免注册视图直读表；复用预览弹窗，表名模式） */
    openTablePreview(dsId: number, table: string): void {
      this.previewDsId = dsId
      this.previewView = null
      this.previewTableName = table
      this.previewLimit = 20
      this.previewData = null
      this.previewErrorCode = null
      this.previewOpen = true
      void this.runPreview()
    },

    /** 执行预览：新请求发起前中止旧请求；abort/取消静默，错误码进错误卡片 */
    async runPreview(limit?: PreviewLimit): Promise<void> {
      if (this.previewDsId === null || (this.previewView === null && this.previewTableName === null)) return
      if (limit !== undefined) this.previewLimit = limit
      previewCtl?.abort()
      const ctl = (previewCtl = new AbortController())
      this.previewLoading = true
      this.previewErrorCode = null
      this.previewData = null
      try {
        const data =
          this.previewTableName !== null
            ? await dsApi.previewTable(this.previewDsId, this.previewTableName, this.previewLimit, ctl.signal)
            : await dsApi.previewView(this.previewDsId, this.previewView!.id, this.previewLimit, ctl.signal)
        if (previewCtl === ctl) this.previewData = data
      } catch (e) {
        if (isAbortError(e)) return // 用户取消：静默（弹窗保持，可重新查询）
        if (previewCtl === ctl) {
          this.previewErrorCode = e instanceof ApiError ? e.code : -1
        }
      } finally {
        if (previewCtl === ctl) {
          this.previewLoading = false
          previewCtl = null
        }
      }
    },

    /** 「取消」按钮：中止在途请求（abort 语义，PRD 5.3） */
    cancelPreview(): void {
      previewCtl?.abort()
    },

    closePreview(): void {
      this.cancelPreview()
      this.previewOpen = false
      this.previewDsId = null
      this.previewView = null
      this.previewTableName = null
      this.previewData = null
      this.previewErrorCode = null
    },

    // ---------- SQL 模板（迭代 4 PRD 5.3；契约 7.5，挂 datasource:manage） ----------

    /** 模板列表加载（含全状态，启停管理需要见 disabled 行） */
    async fetchTemplates(): Promise<void> {
      if (this.viewsForId === null) return
      this.templatesLoading = true
      try {
        const data = await dsApi.listTemplates(this.viewsForId)
        this.templates = data.items
      } finally {
        this.templatesLoading = false
      }
    },

    openTplCreate(): void {
      this.tplDrawerMode = 'create'
      this.tplEditing = null
      this.tplDrawerOpen = true
    },

    openTplEdit(tpl: SqlTemplate): void {
      this.tplDrawerMode = 'edit'
      this.tplEditing = tpl
      this.tplDrawerOpen = true
    },

    closeTplDrawer(): void {
      this.tplDrawerOpen = false
      this.tplEditing = null
    },

    /** 注册保存：成功插入列表头（注册五道关 40001 明细抛给抽屉内联展示） */
    async saveTplCreate(payload: TemplateCreateIn): Promise<void> {
      if (this.viewsForId === null) return
      const tpl = await dsApi.createTemplate(this.viewsForId, payload)
      this.templates = [tpl, ...this.templates]
    },

    /** 编辑保存：成功原位替换（sql_text/params 变更已被服务端重跑五道关） */
    async saveTplEdit(tid: number, payload: TemplateUpdateIn): Promise<void> {
      if (this.viewsForId === null) return
      const tpl = await dsApi.updateTemplate(this.viewsForId, tid, payload)
      const idx = this.templates.findIndex((x) => x.id === tid)
      if (idx >= 0) this.templates.splice(idx, 1, tpl)
      if (this.tplEditing?.id === tid) this.tplEditing = tpl
    },

    /** 启停（软状态位；停用后 run_template 工具清单不再含该模板） */
    async toggleTplStatus(tpl: SqlTemplate): Promise<void> {
      if (this.viewsForId === null) return
      const next = tpl.status === 'active' ? 'disabled' : 'active'
      const updated = await dsApi.updateTemplate(this.viewsForId, tpl.id, { status: next })
      const idx = this.templates.findIndex((x) => x.id === tpl.id)
      if (idx >= 0) this.templates.splice(idx, 1, updated)
    },

    /** 删除（物理删除，D4-15；错误抛给调用方 toast） */
    async removeTemplate(tid: number): Promise<void> {
      if (this.viewsForId === null) return
      await dsApi.deleteTemplate(this.viewsForId, tid)
      this.templates = this.templates.filter((x) => x.id !== tid)
      if (this.tplEditing?.id === tid) this.closeTplDrawer()
    },

    /** 测试执行（同一管线全量护栏；40001 参数明细/42901 限流/50401 熔断抛给抽屉内联） */
    async testTemplate(tid: number, params: Record<string, unknown>): Promise<TemplateTestOut> {
      if (this.viewsForId === null) throw new ApiError(-1, 'no datasource selected', 0)
      return dsApi.testTemplate(this.viewsForId, tid, params)
    },

    /** 登出/换号时清空全部 DS 态（防串号） */
    reset(): void {
      this.cancelPreview()
      this.$reset()
    },
  },
})
