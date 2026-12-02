import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const pkgRoot = dirname(dirname(fileURLToPath(import.meta.url)))

export const name = 'dsh-plugin-aipp'
export const version = '0.1.1'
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

export default { name, version, kind, apply, describe }
