/**
 * 迭代 10 mock 模块：MCP 服务（契约 §7.7，实现归 T21；数据与 009 种子口径对齐）。
 * 覆盖路由：GET /mcp-servers、POST /mcp-servers、PUT /mcp-servers/{id}、DELETE /mcp-servers/{id}、
 * POST /mcp-servers/{id}/test、GET /mcp-servers/{id}/tools、POST /connectors/tencent-docs/start。
 * 约定：命中返回 MockResult；未命中返回 null 交下一模块（注册点见 ./index 迭代 10 分发循环）。
 * 注意：凭证零回显（仅 has_auth 布尔）；test 覆盖成功/失败双态（50402 失败语义走 body ok:false）。
 * 场景开关：localStorage「m10_mock_mcp_test」= ok|timeout|unreachable|protocol_error|auth_failed（默认 ok）。
 * 鉴权口径：mock/index.ts 封盘且鉴权助手未导出，本模块自包含——仅校验 accessToken 存在（缺失 40102）；
 * catalog-seed 用户本无 mcp:manage 权限点，不复刻权限点校验（否则 mock 闭环必断）。
 */
import type { McpServerItem, McpServerStatus, McpTestOut, McpToolsOut } from '../../types'
import type { MockInit, MockResult } from './index'
import seed from './data/iter10-mcp-seed.json'

const CODE_PATTERN = /^[a-z0-9-]{2,50}$/
const REASON_KEYS = ['timeout', 'unreachable', 'protocol_error', 'auth_failed'] as const
type ReasonKey = (typeof REASON_KEYS)[number]

// 进程内可变状态（test/编辑回写等价后端行为）
const servers: McpServerItem[] = seed.servers.map((s) => ({
  id: s.id,
  code: s.code,
  name: s.name,
  endpoint: s.endpoint,
  status: s.status as McpServerStatus,
  last_test_at: s.last_test_at,
  last_error: s.last_error,
  has_auth: s.has_auth,
  visibility: null,
}))
let nextId = servers.reduce((max, s) => Math.max(max, s.id), 0) + 1

function ok<T>(data: T): MockResult {
  return { status: 200, body: { code: 0, message: 'ok', data } }
}

function fail(status: number, code: number, message: string): MockResult {
  return { status, body: { code, message, data: null } }
}

function reasonText(key: ReasonKey): string {
  const t = seed.texts
  if (key === 'timeout') return t.reason_timeout
  if (key === 'unreachable') return t.reason_unreachable
  if (key === 'protocol_error') return t.reason_protocol_error
  return t.reason_auth_failed
}

function testScenario(): ReasonKey | 'ok' {
  const raw = window.localStorage.getItem('m10_mock_mcp_test') ?? 'ok'
  return (REASON_KEYS as readonly string[]).includes(raw) ? (raw as ReasonKey) : 'ok'
}

export function handleIter10Mcp(
  method: string,
  purePath: string,
  query: URLSearchParams,
  init: MockInit,
): MockResult | null {
  void query
  // POST /connectors/tencent-docs/start：扫码连接发起（mock 返回占位授权页 URL，仅验链路形状）
  if (method === 'POST' && purePath === '/connectors/tencent-docs/start') {
    if (!init.accessToken) return fail(401, 40102, seed.texts.unauthorized)
    return ok({
      authorize_url:
        'https://docs.qq.com/oauth/v2/authorize?client_id=mock&response_type=code&scope=all&new_login=1&state=mock',
    })
  }
  const mItem = purePath.match(/^\/mcp-servers\/(\d+)(\/test|\/tools)?$/)
  if (purePath !== '/mcp-servers' && !mItem) return null
  if (!init.accessToken) return fail(401, 40102, seed.texts.unauthorized)

  // GET /mcp-servers：列表（凭证零回显，仅 has_auth）
  if (method === 'GET' && purePath === '/mcp-servers') return ok(servers.map((s) => ({ ...s })))

  // POST /mcp-servers：新建（code 域校验/重码 40901；初始 status=unconfigured）
  if (method === 'POST' && purePath === '/mcp-servers') {
    const body = (init.body ?? {}) as Partial<{
      code: string
      name: string
      endpoint: string
      auth: Record<string, unknown>
      visibility: { user_ids?: number[] } | null
    }>
    if (
      !body.code ||
      !CODE_PATTERN.test(body.code) ||
      !body.name ||
      !body.endpoint ||
      !/^https?:\/\//.test(body.endpoint)
    ) {
      return fail(400, 40001, seed.texts.bad_request)
    }
    if (servers.some((s) => s.code === body.code)) return fail(409, 40901, seed.texts.code_taken)
    const item: McpServerItem = {
      id: nextId++,
      code: body.code,
      name: body.name,
      visibility: body.visibility ?? null,
      endpoint: body.endpoint,
      status: 'unconfigured',
      last_test_at: null,
      last_error: null,
      has_auth: body.auth != null,
    }
    servers.push(item)
    return ok({ ...item })
  }

  if (mItem) {
    const id = Number(mItem[1])
    const sub = mItem[2] ?? ''
    const server = servers.find((s) => s.id === id)
    if (!server) return fail(404, 40401, seed.texts.not_found)

    // PUT /mcp-servers/{id}：auth 三态（缺省=不变 / null=清除 / 对象=重置）；
    // endpoint 或 auth 变更复位 status=unconfigured（等价后端语义）
    if (method === 'PUT' && sub === '') {
      const body = (init.body ?? {}) as {
        name?: string
        endpoint?: string
        auth?: Record<string, unknown> | null
      }
      let touched = false
      if (typeof body.name === 'string' && body.name) server.name = body.name
      if (typeof body.endpoint === 'string' && body.endpoint) {
        if (!/^https?:\/\//.test(body.endpoint)) return fail(400, 40001, seed.texts.bad_request)
        if (body.endpoint !== server.endpoint) {
          server.endpoint = body.endpoint
          touched = true
        }
      }
      if ('auth' in body) {
        server.has_auth = body.auth != null
        touched = true
      }
      if (touched) {
        server.status = 'unconfigured'
        server.last_test_at = null
        server.last_error = null
      }
      return ok({ ...server })
    }

    // DELETE /mcp-servers/{id}
    if (method === 'DELETE' && sub === '') {
      servers.splice(servers.indexOf(server), 1)
      return ok({ deleted: true })
    }

    // POST /mcp-servers/{id}/test：成功/失败双态，回写 status/last_test_at/last_error
    if (method === 'POST' && sub === '/test') {
      const scenario = testScenario()
      server.last_test_at = new Date().toISOString()
      if (scenario === 'ok') {
        server.status = 'connected'
        server.last_error = null
        return ok<McpTestOut>({ ok: true })
      }
      const reason = reasonText(scenario)
      server.status = 'error'
      server.last_error = reason
      return ok<McpTestOut>({ ok: false, reason })
    }

    // GET /mcp-servers/{id}/tools：未连通 → 40001（脱敏 reason 内联）
    if (method === 'GET' && sub === '/tools') {
      if (server.status !== 'connected') {
        return fail(
          400,
          40001,
          `${seed.texts.tools_fail_prefix}${seed.texts.reason_unreachable}`,
        )
      }
      return ok<McpToolsOut>({ tools: seed.tools.map((t) => ({ ...t })) })
    }
  }

  return null
}
