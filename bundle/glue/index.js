/**
 * m10-glue：M10 发布台 glue 插件（cordis 风格，对标 @deepseek-ai/dsh-command-compact）。
 * 当前能力（G1 v1）：
 *  - /m10 [过滤词] 命令：列出发布台发布物（读 127.0.0.1:8000 HTTP API）
 * 计划中（G1 v2）：tools/pre-execute guard 前置钩子、systemPrompt 发布话术段、settings 卡。
 * 安装：dsh plugin --profile <name> add D:\M10-Publisher\bundle\glue
 *       （bundle/cordis.patch.yml 中的 m10-glue 行在安装后生效）
 */

export const name = 'm10-glue'
export const inject = ['commands']

const BASE = 'http://127.0.0.1:8000/api/v1'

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
}
