import { beforeEach, afterEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { useChatStore } from '../../src/stores/chat'
import { useCatalogStore } from '../../src/stores/catalog'
import { BIZ } from '../../src/api/http'
import type { AppCatalog, CatalogEntry } from '../../src/types'

/** 伪造目录条目（selectAgent 入参；后端 CatalogEntry 同构 snake_case） */
function fakeEntry(overrides: Partial<CatalogEntry> = {}): CatalogEntry {
  return {
    entry_id: 56,
    agent_code: 'k3-agent',
    name: 'K3 助手',
    welcome_prompt: '你好，请问有什么可以帮你？',
    preset_prompts: [],
    icon_svg: null,
    tools_enabled: true,
    skills: [],
    webapp: null,
    ...overrides,
  }
}

/** 伪造目录（restorePersistedContext 恢复数据源；单分类 + 可选开发面板） */
function fakeCatalog(entries: CatalogEntry[], withDevPanel = false): AppCatalog {
  return {
    user: { id: 1, name: '管理员', role_label: '管理员', avatar_text: '管' },
    app_panel: { categories: [{ code: 'c1', name: '采购类', icon_svg: null, sort: 1, group_code: null, entries }] },
    dev_panel: {
      sections: withDevPanel ? [{ section: 1, menus: [] }] : [],
    },
    sys_panel: { menus: [] },
    quick_actions: [],
    stats: { agents: entries.length, skills: null },
  }
}

describe('catalog store：智能体选择与回填信号', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
  })

  it('无预置提示词的条目：置徽标并回填引导词（旧行为零漂移）', () => {
    const catalog = useCatalogStore()
    catalog.selectAgent(fakeEntry())
    expect(catalog.currentAgent).toMatchObject({
      entryId: 56,
      agentCode: 'k3-agent',
      name: 'K3 助手',
      presetPrompts: [],
    })
    expect(catalog.fillText).toBe('你好，请问有什么可以帮你？')
    expect(catalog.fillSeq).toBe(1)
  })

  it('带预置提示词的条目（迭代 6 D6-13）：不回填输入框，chips 点击才发送', () => {
    const catalog = useCatalogStore()
    catalog.selectAgent(fakeEntry({ preset_prompts: ['查库存', '查订单'] }))
    expect(catalog.currentAgent?.presetPrompts).toEqual(['查库存', '查订单'])
    expect(catalog.fillText).toBe('')
    expect(catalog.fillSeq).toBe(0)
  })

  it('绑定技能的条目（迭代 11）：对话框默认预填「@code+简单使用说明」', () => {
    const catalog = useCatalogStore()
    catalog.selectAgent(
      fakeEntry({
        agent_code: 'proc-dash-agent',
        welcome_prompt: null,
        skills: [
          { code: 'procurement-dashboard', name: '采购进度监控大屏', description: '生成采购进度监控大屏网页' },
        ],
        webapp: { id: 18, title: '采购进度监控大屏' },
      }),
    )
    expect(catalog.fillText).toBe('@procurement-dashboard（采购进度监控大屏）：生成采购进度监控大屏网页')
    expect(catalog.currentAgent).toMatchObject({
      skills: [{ code: 'procurement-dashboard' }],
      webapp: { id: 18, title: '采购进度监控大屏' },
    })
  })

  it('切换条目（迭代 11）：技能条目切到 chips 条目清空残留输入（针对性刷新）', () => {
    const catalog = useCatalogStore()
    catalog.selectAgent(
      fakeEntry({
        entry_id: 2039,
        agent_code: 'proc-dash-agent',
        welcome_prompt: null,
        skills: [{ code: 'procurement-dashboard', name: 'procurement-dashboard', description: '大屏技能' }],
      }),
    )
    expect(catalog.fillText).toContain('@procurement-dashboard')
    catalog.selectAgent(
      fakeEntry({ entry_id: 587, agent_code: 'po-tracking-agent', preset_prompts: ['查订单进度'] }),
    )
    expect(catalog.fillText).toBe('')
    expect(catalog.fillSeq).toBe(2)
  })

  it('同条目重复选择：chips 条目不触发清空信号（防误清已编辑内容）', () => {
    const catalog = useCatalogStore()
    catalog.selectAgent(fakeEntry({ entry_id: 587, agent_code: 'po-tracking-agent', preset_prompts: ['查订单进度'] }))
    expect(catalog.fillSeq).toBe(0)
    catalog.selectAgent(fakeEntry({ entry_id: 587, agent_code: 'po-tracking-agent', preset_prompts: ['查订单进度'] }))
    expect(catalog.fillSeq).toBe(0)
  })

  it('setCurrentAgentBrief（续聊徽标）：entryId=0、不回填引导词', () => {
    const catalog = useCatalogStore()
    catalog.setCurrentAgentBrief({ agentCode: 'general-agent', name: '通用智能体' })
    expect(catalog.currentAgent).toMatchObject({
      entryId: 0,
      agentCode: 'general-agent',
      name: '通用智能体',
      welcomePrompt: '',
      presetPrompts: [],
      toolsEnabled: true,
    })
    expect(catalog.fillSeq).toBe(0)
  })

  it('reset 清空全部目录态', () => {
    const catalog = useCatalogStore()
    catalog.selectAgent(fakeEntry())
    catalog.reset()
    expect(catalog.catalog).toBeNull()
    expect(catalog.currentAgent).toBeNull()
    expect(catalog.mode).toBe('app')
  })
})

describe('catalog store：刷新回登录落地态·面板模式持久化（2026-09-09·三）', () => {
  const MODE_KEY = 'm10.catalog.mode'

  beforeEach(() => {
    setActivePinia(createPinia())
    sessionStorage.removeItem(MODE_KEY)
  })

  it('setMode 写键；reset 清键；selectAgent/brief 不写键（刷新不恢复选中）', () => {
    const catalog = useCatalogStore()
    catalog.selectAgent(fakeEntry())
    expect(sessionStorage.getItem(MODE_KEY)).toBeNull()
    catalog.setCurrentAgentBrief({ agentCode: 'general-agent', name: '通用智能体' })
    expect(sessionStorage.getItem(MODE_KEY)).toBeNull()
    catalog.setMode('dev')
    expect(sessionStorage.getItem(MODE_KEY)).toBe('dev')
    catalog.reset()
    expect(sessionStorage.getItem(MODE_KEY)).toBeNull()
  })

  it('restorePersistedContext：只恢复面板模式，应用态/开发态均不恢复选中（主区回品牌默认页）', () => {
    sessionStorage.setItem(MODE_KEY, 'dev')
    const catalog = useCatalogStore()
    catalog.catalog = fakeCatalog([fakeEntry()], true)
    catalog.restorePersistedContext()
    expect(catalog.mode).toBe('dev')
    expect(catalog.currentAgent).toBeNull()

    sessionStorage.setItem(MODE_KEY, 'app')
    catalog.restorePersistedContext()
    expect(catalog.mode).toBe('app')
    expect(catalog.currentAgent).toBeNull()
  })

  it('restorePersistedContext：dev 无权限强制 app；坏值静默跳过', () => {
    sessionStorage.setItem(MODE_KEY, 'dev')
    const catalog = useCatalogStore()
    // devSections 空（无开发面板权限）→ 强制 app
    catalog.catalog = fakeCatalog([fakeEntry()])
    catalog.restorePersistedContext()
    expect(catalog.mode).toBe('app')

    sessionStorage.setItem(MODE_KEY, 'garbage')
    catalog.catalog = fakeCatalog([fakeEntry()], true)
    catalog.setMode('dev')
    catalog.restorePersistedContext()
    expect(catalog.mode).toBe('dev')
  })
})

describe('catalog store：开发面板分组折叠（2026-09-08，默认收缩）', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
  })

  it('缺省视为收缩；首次点击置展开，再点收起', () => {
    const catalog = useCatalogStore()
    expect(catalog.devExpanded['1']).toBeUndefined()
    catalog.toggleDevSection(1)
    expect(catalog.devExpanded['1']).toBe(true)
    catalog.toggleDevSection(1)
    expect(catalog.devExpanded['1']).toBe(false)
  })

  it('分组互不影响；reset 清空展开态', () => {
    const catalog = useCatalogStore()
    catalog.toggleDevSection(2)
    expect(catalog.devExpanded['2']).toBe(true)
    expect(catalog.devExpanded['1']).toBeUndefined()
    expect(catalog.devExpanded['3']).toBeUndefined()
    catalog.reset()
    expect(catalog.devExpanded).toEqual({})
  })
})

describe('chat store：发送闸门（三态闸门 + 目标解析）', () => {
  let chat: ReturnType<typeof useChatStore>
  let driveSpy: ReturnType<typeof vi.spyOn>

  beforeEach(() => {
    setActivePinia(createPinia())
    chat = useChatStore()
    driveSpy = vi.spyOn(chat, 'driveStream').mockResolvedValue(undefined)
  })

  afterEach(() => {
    // chat-stream 引擎运行态（activeAssistant/localSeq）为模块级单例，逐例复位防串扰
    chat.discardActive()
    vi.restoreAllMocks()
  })

  it('无目标（新会话且无智能体上下文）：直接忽略，不进入 loading（2026-09-07 #64 回归面）', async () => {
    await chat.send('你好')
    expect(chat.messages).toHaveLength(0)
    expect(chat.phase).toBe('idle')
    expect(driveSpy).not.toHaveBeenCalled()
  })

  it('目录选中的应用条目：agentCode/entryId 透传，双消息入列并进入 loading', async () => {
    const catalog = useCatalogStore()
    catalog.selectAgent(fakeEntry({ entry_id: 56 }))
    await chat.send('  你好  ')
    expect(chat.phase).toBe('loading')
    expect(chat.messages.map((m) => m.role)).toEqual(['user', 'assistant'])
    expect(chat.messages[0].text).toBe('你好')
    expect(chat.activeAgentCode).toBe('k3-agent')
    expect(driveSpy).toHaveBeenCalledWith({
      sessionId: null,
      agentCode: 'k3-agent',
      entryId: 56,
      input: '你好',
      expertId: null,
      channelCode: null,
      permissionMode: null,
    })
  })

  it('entryId=0（非目录来源，如 /chat/new 绑定的通用智能体）：不透传 entryId', async () => {
    const catalog = useCatalogStore()
    catalog.setCurrentAgentBrief({ agentCode: 'general-agent', name: '通用智能体' })
    await chat.send('你好')
    expect(driveSpy).toHaveBeenCalledWith(
      expect.objectContaining({ agentCode: 'general-agent', entryId: null }),
    )
  })

  it('带附件发送（2026-09-07）：payload 透传 attachments，user 气泡带 {filename, chars} 元数据', async () => {
    const catalog = useCatalogStore()
    catalog.setCurrentAgentBrief({ agentCode: 'general-agent', name: '通用智能体' })
    await chat.send('看附件', [
      { filename: 'notes.txt', content: 'ABC' },
      { filename: 'src/a.py', content: 'print(1)' },
    ])
    expect(chat.messages[0].attachments).toEqual([
      { filename: 'notes.txt', chars: 3 },
      { filename: 'src/a.py', chars: 8 },
    ])
    expect(driveSpy).toHaveBeenCalledWith(
      expect.objectContaining({
        input: '看附件',
        attachments: [
          { filename: 'notes.txt', content: 'ABC' },
          { filename: 'src/a.py', content: 'print(1)' },
        ],
      }),
    )
  })

  it('续聊中（sessionId 已设）：agentCode/entryId 均不透传', async () => {
    chat.sessionId = 9229
    chat.activeAgentCode = 'k3-agent'
    await chat.send('继续')
    expect(driveSpy).toHaveBeenCalledWith(
      expect.objectContaining({ sessionId: 9229, agentCode: null, entryId: null }),
    )
  })

  it('phase 非 idle（busy）：拒绝重复发送', async () => {
    const catalog = useCatalogStore()
    catalog.setCurrentAgentBrief({ agentCode: 'general-agent', name: '通用智能体' })
    chat.phase = 'loading'
    await chat.send('你好')
    expect(driveSpy).not.toHaveBeenCalled()
  })

  it('sessionOffline（绑定智能体已下线）：拒绝发送（R2-11）', async () => {
    chat.sessionId = 1
    chat.sessionAgentStatus = 'offline'
    await chat.send('你好')
    expect(driveSpy).not.toHaveBeenCalled()
  })

  it('空输入 / 全空白：拒绝发送', async () => {
    const catalog = useCatalogStore()
    catalog.setCurrentAgentBrief({ agentCode: 'general-agent', name: '通用智能体' })
    await chat.send('   ')
    expect(driveSpy).not.toHaveBeenCalled()
  })

  it('超 4000 字：本地预检直接错误卡片（契约 7.2 → 40001），不出网络', async () => {
    const catalog = useCatalogStore()
    catalog.setCurrentAgentBrief({ agentCode: 'general-agent', name: '通用智能体' })
    await chat.send('a'.repeat(4001))
    expect(driveSpy).not.toHaveBeenCalled()
    expect(chat.messages[0].role).toBe('user')
    const last = chat.messages[chat.messages.length - 1]
    expect(last.status).toBe('error')
    expect(last.errorCode).toBe(BIZ.BAD_REQUEST)
    expect(chat.phase).toBe('idle')
  })

  it('startNew：清会话与专家态，回到新对话', () => {
    chat.sessionId = 1
    chat.activeAgentCode = 'k3-agent'
    chat.messages.push({
      localId: 1, id: 1, seq: 1, role: 'user', msgType: 'text', text: 'x', status: 'done',
      truncated: false, errorCode: null, model: null, tokensIn: null, tokensOut: null,
      latencyMs: null, toolCall: null, artifacts: [], confirm: null,
    })
    chat.pendingExpert = { id: 3, code: 'exp', name: '专家' }
    chat.startNew()
    expect(chat.sessionId).toBeNull()
    expect(chat.activeAgentCode).toBeNull()
    expect(chat.messages).toHaveLength(0)
    expect(chat.pendingExpert).toBeNull()
  })
})
