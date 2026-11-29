/**
 * 桌面客户端文件代理桥连接语义冒烟（2.1.64，Node 直跑，需实例在线）。
 *
 * 覆盖现场缺陷「连上即断死循环」的四条语义：
 *   ① 首连建桥；② 同用户 token 静默刷新**不拆桥**；③ 读空去抖（一次不拆、连续两次才拆）；
 *   ④ 换账号（身份键变化）重建桥。
 *
 * 用法：node desktop/tests/bridge_smoke.cjs --base http://127.0.0.1:8100
 * 需要两个可登录账号（默认 admin/Admin@123 与 demo/Demo@123，可用环境变量覆盖）。
 */
const bridge = require('../electron/bridge.cjs')

const argv = process.argv.slice(2)
const arg = (name, dflt) => {
  const i = argv.indexOf('--' + name)
  return i >= 0 && argv[i + 1] ? argv[i + 1] : dflt
}
const BASE = arg('base', 'http://127.0.0.1:8100')
const A_USER = process.env.M10_SMOKE_USER || 'admin'
const A_PASS = process.env.M10_SMOKE_PASS || 'Admin@123'
const B_USER = process.env.M10_SMOKE_USER2 || 'demo'
const B_PASS = process.env.M10_SMOKE_PASS2 || 'Demo@123'

const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
const t0 = Date.now()
const log = (...a) => console.log(`+${((Date.now() - t0) / 1000).toFixed(1)}s`, ...a)

async function login(username, password) {
  const res = await fetch(BASE + '/api/v1/auth/login', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ username, password }),
  })
  const j = await res.json()
  if (!j.data || !j.data.access_token) throw new Error(`登录失败 ${username}: ${JSON.stringify(j).slice(0, 160)}`)
  return j.data.access_token
}

async function connected(token) {
  const res = await fetch(BASE + '/api/v1/chat/local-bridge/status', {
    headers: { authorization: 'Bearer ' + token },
  })
  const j = await res.json()
  return Boolean(j && j.data && j.data.connected)
}

let failures = 0
function check(name, ok, extra) {
  log(`${ok ? 'PASS' : 'FAIL'} ${name}${extra ? ' — ' + extra : ''}`)
  if (!ok) failures += 1
}

;(async () => {
  const tokenA = await login(A_USER, A_PASS)
  const tokenA2 = await login(A_USER, A_PASS) // 同账号二次登录＝静默刷新等价场景
  const tokenB = await login(B_USER, B_PASS)
  log(`身份键 A=${bridge.identityOf(tokenA)} A2=${bridge.identityOf(tokenA2)} B=${bridge.identityOf(tokenB)}`)
  check('同账号二次登录身份键一致（token 原文不同）',
    bridge.identityOf(tokenA) === bridge.identityOf(tokenA2) && tokenA !== tokenA2)

  let current = tokenA
  const diags = []
  bridge.startBridge(BASE, () => current, async () => 'deny', (line) => diags.push(line))

  await sleep(6000)
  check('① 首连建桥', await connected(tokenA))

  // ② token 刷新（同一身份）不得拆桥
  current = tokenA2
  await sleep(6000)
  check('② 同用户 token 变化不拆桥', await connected(tokenA2),
    diags.some((d) => d.includes('identity_changed')) ? '仍出现拆桥记录' : '')

  // ③ 单次读空不拆桥
  current = ''
  await sleep(4500)
  const afterOneEmpty = await connected(tokenA2)
  current = ''
  await sleep(5000)
  const afterTwoEmpty = await connected(tokenA2)
  check('③a 偶发读空不拆桥', afterOneEmpty)
  check('③b 连续读空判定登出并拆桥', !afterTwoEmpty)

  // ④ 换账号：身份键变化 → 重建桥（新账号在线、旧账号不在线）
  current = tokenB
  await sleep(6000)
  check('④ 换账号重建桥', await connected(tokenB) && !(await connected(tokenA2)))

  bridge.stopBridge()
  await sleep(1500)
  log('诊断日志样本：')
  diags.slice(-6).forEach((d) => log('   ', d))
  console.log(failures ? `\n冒烟失败 ${failures} 项` : '\n冒烟全部通过')
  process.exit(failures ? 1 : 0)
})().catch((e) => { console.error('冒烟异常', e); process.exit(1) })
