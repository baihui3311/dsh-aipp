import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const pkgRoot = dirname(dirname(fileURLToPath(import.meta.url)))

export const name = 'dsh-plugin-aipp'
export const version = '0.1.2'
export const kind = 'mcp-stdio-mount'
export const inject = ['mcpManager']

export function apply(ctx) {
  ctx.mcpManager.register('m10', {
    transport: 'stdio',
    command: 'node',
    args: [join(pkgRoot, 'launcher.mjs')],
    cwd: pkgRoot,
    toolCallTimeoutMs: 300000,
  })
}

export function describe() {
  return { name, version, kind, launcher: './launcher.mjs', tools: 14 }
}

// 不要在此处 export default：cordis 会把默认导出当作插件定义，而它不含 inject，
// 会导致 ctx.mcpManager 访问被拒（cannot get property "mcpManager" without inject），
// apply 抛错后 MCP 服务器静默未挂载（市场仍显示启用中，但 14 个工具全不可用）。
// 具名导出 name / inject / apply / describe 才是本宿主识别的插件形态，
// 与工作正常的 dsh-plugin-m10-device-personal 一致。
