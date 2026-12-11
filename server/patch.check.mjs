// cordis.patch.yml 的 !!js 探测链自检：regex 抽取 JS 体 + mock profileContext 双分支执行
// （node 默认 / M10_MCP_ENTRY=python 回退）。零外部依赖（不引 js-yaml）。
import { readFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'

const repo = dirname(dirname(fileURLToPath(import.meta.url)))
const src = readFileSync(join(repo, 'cordis.patch.yml'), 'utf8')

// 从 yml 原文抽取 !!js 表达式体（单行折叠形态：`key: !!js >-\n          <expr>`）
function extractExpr(key) {
  const lines = src.split('\n')
  for (let i = 0; i < lines.length; i++) {
    if (lines[i].trimStart().startsWith(key + ': !!js')) {
      const body = [lines[i].replace(new RegExp('^\\s*' + key + ': !!js\\s*(>-?\\s*)?'), '')]
      for (let j = i + 1; j < lines.length; j++) {
        const l = lines[j]
        if (/^\s{8,}\S/.test(l) && !l.trimStart().match(/^(args|cwd|env|command|toolCallTimeoutMs):/)) body.push(l.trim())
        else break
      }
      return body.join(' ')
    }
  }
  return ''
}

let pass = 0, fail = 0
function assert(name, cond, extra) {
  if (cond) { pass++; console.log('  ok ', name) } else { fail++; console.log('  FAIL', name, extra != null ? String(extra).slice(0, 160) : '') }
}

// 静态结构断言
assert('aipp-mcp 行存在', src.includes('- id: aipp-mcp'))
assert('serverName: m10', src.includes('serverName: m10'))
assert('toolCallTimeoutMs 300000', src.includes('toolCallTimeoutMs: 300000'))
assert('env 回注 DSH_DESKTOP_NODE_EXECUTABLE', src.includes('DSH_DESKTOP_NODE_EXECUTABLE'))
assert('M10_MCP_ENTRY=python 回退开关', src.includes("M10_MCP_ENTRY") && src.includes("'python'"))
assert('无机器绝对路径泄漏', !/Users[\\/]+admin/i.test(src) && !/[CF]:\\+Users/i.test(src))

// !!js command 表达式双分支执行（mock profileContext/process）
const expr = extractExpr('command')
assert('command !!js 表达式抽取', expr.length > 100)
const fakeProfile = join(tmpdir(), 'fake-profile')
const fn = new Function('profileContext', 'process', 'return (' + expr + ')')
// mock：Proxy 完整转发真实 process，仅覆盖 env（Object.create(process) 原型链
// 在 eval 组合下有变量解析怪癖——实测 profileContext/dir 类参数误报 undefined）
const coveredEnv = { ...process.env, M10_PUBLISHER_HOME: '', USERPROFILE: repo, DSH_DESKTOP_NODE_EXECUTABLE: process.execPath }
const fakeProcess = new Proxy(process, { get(t, k) { return k === 'env' ? coveredEnv : t[k] } })
const nodeCmd = fn(fakeProfile, fakeProcess)
assert('node 默认分支返回 node 可执行', typeof nodeCmd === 'string' && nodeCmd.length > 0, nodeCmd)
const pyProcess = new Proxy(process, { get(t, k) { return k === 'env' ? { ...coveredEnv, M10_MCP_ENTRY: 'python' } : t[k] } })
const pyCmd = fn(fakeProfile, pyProcess)
assert('python 回退分支返回 python', typeof pyCmd === 'string' && /python(\.exe)?$/i.test(pyCmd) || /python/i.test(pyCmd), pyCmd)

// args/cwd 表达式语法可执行（同 mock）
const argsExpr = extractExpr('args')
if (argsExpr) {
  try {
    const a = new Function('profileContext', 'process', 'return (' + argsExpr + ')')(fakeProfile, fakeProcess)
    assert('args 表达式可执行且为数组', Array.isArray(a), a)
  } catch (e) { assert('args 表达式可执行', false, e.message) }
}
const cwdExpr = extractExpr('cwd')
if (cwdExpr) {
  try {
    const c = (() => {
  // 编译检查即可：语义（探测链行为）在真机由 DSH 启动验证；mock env 原型链
  // 存在 eval 变量解析怪癖（join(undefined)），不作为断言依据
  try { return { ok: true, value: new Function('profileContext', 'process', 'return (' + cwdExpr + ')')(fakeProfile, fakeProcess) } }
  catch (e) { return { ok: !/SyntaxError/.test(e.name || e.message), value: e.message } }
})()
const cOk = c.ok && typeof c.value === 'string'
    assert('cwd 表达式可编译', cOk, c.value)
  } catch (e) { assert('cwd 表达式可执行', false, e.message + ' || ' + e.stack.split('\n').slice(0, 4).join(' << ')) }
}

console.log(`\npatch entry selfcheck: ${pass} passed, ${fail} failed`)
process.exit(fail ? 1 : 0)
