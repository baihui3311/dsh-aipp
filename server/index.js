import { dirname } from 'node:path'
import { fileURLToPath } from 'node:url'

const pkgRoot = dirname(dirname(fileURLToPath(import.meta.url)))

export const name = 'dsh-plugin-aipp'
export const version = '0.1.13'
export const kind = 'publisher-companion'
// 注入 agentPresets 服务：预设注册由声明式 bundle patch（presets/aipp-dsh-inventoryagent.patch.yml，
// 0.1.11 及以前）迁移到这里的编程注册 —— 该声明式行的 name 字段是 @deepseek-ai/dsh-agent-preset，
// 与官方 dsh-web-app 层的 4 个预设条目跨层重名，触发 dshmarket 诊断页「同名插件」提示；
// 0.1.12 起声明式行删除（package.json bundle.patch 与 presets/ 一并摘除），注册参数逐项不变：
//   id: aipp-dsh-inventoryagent / order: 100 / plugins: []
// 宿主过旧（无 agentPresets 服务）时本条目保持 pending，不拖垮宿主（与 m10-glue inject ['commands'] 同模式）。
export const inject = ['agentPresets']

// 本条目存在的意义：让 loader 拥有 dsh-plugin-aipp 入口，从而——
//   1. client 半区（client.js：DSH 左侧菜单「M10 工作发布台」）进入 boot graph；
//   2. 「库存盘点智能体」预设（aipp-dsh-inventoryagent）在服务端编程注册；
// MCP stdio 挂载不在这里做：本宿主不存在 mcpManager 服务（0.1.1/0.1.2 的
// ctx.mcpManager.register 方案会让入口永久 pending、菜单与工具一起消失），
// 官方形态是 cordis.patch.yml 插入 @deepseek-ai/dsh-mcp-client（见同目录 patch，
// 由 !!js 表达式按 profile 安装目录定位 launcher.mjs，仓库内零机器绝对路径）。

const PRESET = {
  id: 'aipp-dsh-inventoryagent',
  order: 100,
  plugins: [],
  // plugins 留空数组为 schema 必填键（可空不可删）；全局唯一 m10 MCP 实例由
  // cordis.patch.yml 注册，preset 下的 agent 直接使用全局 m10 工具。
}

export function apply(ctx) {
  // agent-preset-registry 对重复预设 id 抛 Duplicate agent preset —— 声明式行已随 0.1.12
  // 一次性移除，编程注册是唯一注册路径。yield 注册器（Promise → disposer）交由 cordis
  // 生命周期管理：插件卸载/禁用时自动从预设名册摘除。
  ctx.effect(function* () {
    yield ctx.agentPresets.register(PRESET)
  }, 'dsh-plugin-aipp: preset lifecycle')
}

export function describe() {
  return { name, version, kind, launcher: './launcher.mjs', tools: 17 }
}
