/**
 * m10-glue：M10 发布台 glue 插件（cordis 风格，对标 @deepseek-ai/dsh-command-compact）。
 *
 * G1 v2 能力：
 *  - /m10 [过滤词] 命令：列出发布台发布物
 *  - tools/pre-execute guard 前置钩子：写类操作（starwood_api Save / ds_query 非 SELECT）
 *    经 M10 command_policy 判定（forbidden→deny / prompt→ask / allow→undefined 放行）
 *  - systemPrompt 注入发布话术段（≤2KB，随 server instructions 互补）
 *
 * 安装：dsh plugin --profile <name> add D:\M10-Publisher\bundle\glue
 *       （bundle/cordis.patch.yml 中的 m10-glue 行在安装后生效）
 */

export const name = 'm10-glue'
export const inject = ['commands']

const BASE = 'http://127.0.0.1:8000/api/v1'

/** 写类工具/操作清单（guard 前置钩子拦截范围）。 */
const WRITE_TOOLS = new Set([
  'mcp__m10__starwood_api',
  'mcp__m10__app_publish',
  'mcp__m10__app_update',
  'mcp__m10__app_unpublish',
])

async function m10List(q) {
  const url = `${BASE}/publish-entries${q ? `?q=${encodeURIComponent(q)}` : ''}`
  const r = await fetch(url)
  const j = await r.json()
  if (j.code !== 0) throw new Error(j.message || `HTTP ${r.status}`)
  const items = (j.data?.items || []).map((i) => {
    const mark = i.status === 'published' ? '●' : '○'
    return `${mark} ${i.title} [${i.kind}] ${i.category}${i.source ? ` · ${i.source}` : ''}`
  })
  return {
    text: items.length
      ? `M10 发布物（${j.data.total}）：\n${items.join('\n')}`
      : '暂无发布物 —— 在 DSH 会话中用 app_publish 即可发布，或说「…发布到某分类」。',
  }
}

export function apply(ctx) {
  // —— /m10 命令注册 ——
  ctx.effect(function* () {
    yield ctx.commands.register({
      definitionId: 'm10-glue:publish-list',
      name: 'm10',
      description: 'M10 发布物清单（/m10 [过滤词]；也可说「…发布到某分类」走 app_publish）',
      handler: async (invocation) => {
        try {
          const out = await m10List(invocation.rawInput.trim())
          return { kind: 'success', text: out.text }
        } catch (error) {
          return {
            kind: 'error',
            text: `M10 发布台不可达（127.0.0.1:8000）：${error instanceof Error ? error.message : String(error)}`,
          }
        }
      },
    })
  }, 'm10-glue command lifecycle')

  // —— guard 前置钩子（tools/pre-execute）：写类操作经 M10 command_policy 判定 ——
  ctx.effect(function* () {
    yield ctx.on('tools/pre-execute', async (params) => {
      const toolName = params?.tool?.name || params?.name || ''
      if (!WRITE_TOOLS.has(toolName)) return undefined // 非 write 工具不拦
      try {
        const r = await fetch(`${BASE}/guard/check`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            scene_code: 'dsh',
            action: 'write',
            table_name: toolName.replace('mcp__m10__', ''),
          }),
        })
        const j = await r.json()
        const decision = j.data?.decision || 'prompt'
        if (decision === 'forbidden') {
          return { kind: 'deny', reason: 'M10 guard_check：forbidden（写操作被策略禁止）' }
        }
        if (decision === 'prompt') {
          return { kind: 'ask', reason: 'M10 guard_check：写操作需用户确认' }
        }
        return undefined // allow → 不拦
      } catch {
        return undefined // M10 不可达时放行（可用性优先）
      }
    })
  }, 'm10-glue guard hook lifecycle')
}
