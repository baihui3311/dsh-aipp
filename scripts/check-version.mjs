#!/usr/bin/env node
/**
 * 发布前版本一致性断言（prepublishOnly 钩子）
 *
 * 背景：0.1.13 / 0.1.18 / 0.1.19 / 0.1.20 四次出现「版本回声漂移」——
 *   package.json 已升版，但 server/index.js 的 `export const version` 仍是旧值，
 *   导致宿主读到的插件版本与实际包版本不一致（市场页显示旧版、诊断信息误判）。
 *
 * 本脚本在任何 publish 动作前强制校验，不一致直接非零退出，中断发布。
 */
import { readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = dirname(dirname(fileURLToPath(import.meta.url)))

function fail(msg) {
  console.error('\n✗ 发布前校验失败：' + msg + '\n')
  process.exit(1)
}

// 1) package.json 版本
const pkg = JSON.parse(readFileSync(join(root, 'package.json'), 'utf8'))
const pkgVersion = pkg.version
if (!pkgVersion) fail('package.json 缺少 version 字段')

// 2) server/index.js 版本回声
const serverSrc = readFileSync(join(root, 'server', 'index.js'), 'utf8')
const m = serverSrc.match(/export\s+const\s+version\s*=\s*['"]([^'"]+)['"]/)
if (!m) fail("server/index.js 未找到 `export const version = '...'` 版本回声")
const echoVersion = m[1]

if (pkgVersion !== echoVersion) {
  fail(
    `版本回声漂移：package.json = ${pkgVersion}，server/index.js = ${echoVersion}\n` +
      `  修复：把 server/index.js 第 7 行改为 export const version = '${pkgVersion}'\n` +
      `  提示：本次发布已中止，未产生任何 registry 副作用。`
  )
}

// 3) CHANGELOG 顶部落版本必须与 package.json 一致
const changelog = readFileSync(join(root, 'CHANGELOG.md'), 'utf8')
const cl = changelog.match(/^##\s+(\d+\.\d+\.\d+)/m)
if (!cl) fail('CHANGELOG.md 未找到形如 `## x.y.z` 的版本标题')
if (cl[1] !== pkgVersion) {
  fail(
    `CHANGELOG 版本不一致：顶部为 ${cl[1]}，package.json 为 ${pkgVersion}\n` +
      `  修复：在 CHANGELOG.md 顶部新增 \`## ${pkgVersion} - YYYY-MM-DD\` 条目。`
  )
}

console.log(
  `✓ 版本一致性通过：package.json = ${pkgVersion} / server/index.js = ${echoVersion} / CHANGELOG = ${cl[1]}`
)
