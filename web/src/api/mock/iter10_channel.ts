/**
 * 迭代 10 mock 模块：模型通道（契约 §7.11，实现归 T23；数据与 init_db ensure_default_model_channel 口径对齐）。
 * 覆盖路由：GET /model-channels、POST /model-channels、PUT /model-channels/{id}、
 * POST /model-channels/{id}/test、POST /model-channels/{id}/set-default、DELETE /model-channels/{id}。
 * 约定：命中返回 MockResult；未命中返回 null 交下一模块（注册点见 ./index 迭代 10 分发循环）。
 * 镜像后端语义（model_channel_service.py）：密钥零回显仅 has_key；api_key 缺省/null/空串=保持、非空=重置；
 * status 管理面仅 active/disabled（error 为测试回写系统态）；disabled 行测试不翻盘 status 仅写测试结果；
 * set-default 清旧置新唯一行；默认通道禁删 40001；被引用 40902。
 * 场景开关：localStorage「m10_mock_channel_test」= ok|timeout|unreachable|auth_failed|rate_limited（默认 ok）。
 * 鉴权口径：mock/index.ts 封盘且鉴权助手未导出，本模块自包含——仅校验 accessToken 存在（缺失 40102）；
 * catalog-seed 用户本无 model:manage 权限点，不复刻权限点校验（否则 mock 闭环必断）。
 * 偏差：referenced_agents 为种子静态镜像（智能体绑定存于封盘 mock/index.ts 运行态，跨模块不可达），
 * 40902 演示依赖种子行 qwen-backup（referenced_agents=2）。
 */
import type { ModelChannelItem, ModelChannelStatus, ModelChannelTestOut } from '../../types'
import type { MockInit, MockResult } from './index'
import seed from './data/iter10-channel-seed.json'

const CODE_PATTERN = /^[a-z0-9][a-z0-9-]{1,49}$/
// R-codex-fix B-2 调优参数钳制（与后端 schema 同域）
const STREAM_TIMEOUT_MIN = 1000
const STREAM_TIMEOUT_MAX = 600000
const RETRIES_MAX = 4
const REASON_KEYS = ['timeout', 'unreachable', 'auth_failed', 'rate_limited'] as const
type ReasonKey = (typeof REASON_KEYS)[number]

interface MockChannel extends ModelChannelItem {
  referenced_agents: number // mock 私有镜像字段，响应侧剔除
}

// 进程内可变状态（test/编辑回写等价后端行为）
const channels: MockChannel[] = seed.channels.map((c) => ({
  id: c.id,
  code: c.code,
  name: c.name,
  provider: c.provider,
  base_url: c.base_url,
  model_name: c.model_name,
  is_default: c.is_default,
  status: c.status as ModelChannelStatus,
  stream_idle_timeout_ms: c.stream_idle_timeout_ms,
  request_max_retries: c.request_max_retries,
  last_test_at: c.last_test_at,
  last_error: c.last_error,
  has_key: c.has_key,
  referenced_agents: c.referenced_agents,
}))
let nextId = channels.reduce((max, c) => Math.max(max, c.id), 0) + 1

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
  if (key === 'auth_failed') return t.reason_auth_failed
  return t.reason_rate_limited
}

function testScenario(): ReasonKey | 'ok' {
  const raw = window.localStorage.getItem('m10_mock_channel_test') ?? 'ok'
  return (REASON_KEYS as readonly string[]).includes(raw) ? (raw as ReasonKey) : 'ok'
}

/** 响应侧剥离 mock 私有镜像字段 */
function outOf(c: MockChannel): ModelChannelItem {
  const { referenced_agents: _ref, ...item } = c
  void _ref
  return { ...item }
}

function validBaseUrl(v: string): boolean {
  return v.startsWith('http://') || v.startsWith('https://')
}

/** 调优参数合法性：null/缺省=平台口径；数值须在域内（B-2） */
function validTuning(timeout: unknown, retries: unknown): boolean {
  const t = timeout as number | null | undefined
  const r = retries as number | null | undefined
  if (t !== undefined && t !== null && (!Number.isInteger(t) || t < STREAM_TIMEOUT_MIN || t > STREAM_TIMEOUT_MAX)) return false
  if (r !== undefined && r !== null && (!Number.isInteger(r) || r < 0 || r > RETRIES_MAX)) return false
  return true
}

export function handleIter10Channel(
  method: string,
  purePath: string,
  query: URLSearchParams,
  init: MockInit,
): MockResult | null {
  void query
  const mItem = purePath.match(/^\/model-channels\/(\d+)(\/test|\/set-default)?$/)
  if (purePath !== '/model-channels' && !mItem) return null
  if (!init.accessToken) return fail(401, 40102, seed.texts.unauthorized)

  // GET /model-channels：列表（密钥零回显，仅 has_key）
  if (method === 'GET' && purePath === '/model-channels') return ok(channels.map(outOf))

  // POST /model-channels：新建（code 域校验/重码 40901；初始 status=active、is_default=false）
  if (method === 'POST' && purePath === '/model-channels') {
    const body = (init.body ?? {}) as Partial<{
      code: string
      name: string
      provider: string
      base_url: string
      model_name: string
      api_key: string
      stream_idle_timeout_ms: number | null
      request_max_retries: number | null
    }>
    if (
      !body.code ||
      !CODE_PATTERN.test(body.code) ||
      !body.name ||
      !body.provider ||
      !body.base_url ||
      !validBaseUrl(body.base_url) ||
      !body.model_name ||
      !body.api_key ||
      !validTuning(body.stream_idle_timeout_ms, body.request_max_retries)
    ) {
      return fail(400, 40001, seed.texts.bad_request)
    }
    if (channels.some((c) => c.code === body.code)) return fail(409, 40901, seed.texts.code_taken)
    const item: MockChannel = {
      id: nextId++,
      code: body.code,
      name: body.name,
      provider: body.provider,
      base_url: body.base_url,
      model_name: body.model_name,
      is_default: false,
      status: 'active',
      stream_idle_timeout_ms: body.stream_idle_timeout_ms ?? null,
      request_max_retries: body.request_max_retries ?? null,
      last_test_at: null,
      last_error: null,
      has_key: true,
      referenced_agents: 0,
    }
    channels.push(item)
    return ok(outOf(item))
  }

  if (mItem) {
    const id = Number(mItem[1])
    const sub = mItem[2] ?? ''
    const channel = channels.find((c) => c.id === id)
    if (!channel) return fail(404, 40401, seed.texts.not_found)

    // PUT /model-channels/{id}：api_key 缺省/null/空串=保持、非空=重置；status 仅 active/disabled；
    // 调优参数（B-2）缺省=保持、显式 null=重置平台口径、数值=设定
    if (method === 'PUT' && sub === '') {
      const body = (init.body ?? {}) as {
        name?: string | null
        base_url?: string | null
        model_name?: string | null
        api_key?: string | null
        status?: 'active' | 'disabled' | null
        stream_idle_timeout_ms?: number | null
        request_max_retries?: number | null
      }
      if (body.status !== undefined && body.status !== null && body.status !== 'active' && body.status !== 'disabled') {
        return fail(400, 40001, seed.texts.bad_request)
      }
      if (!validTuning(body.stream_idle_timeout_ms, body.request_max_retries)) {
        return fail(400, 40001, seed.texts.bad_request)
      }
      if (typeof body.name === 'string' && body.name) channel.name = body.name
      if (typeof body.base_url === 'string' && body.base_url) {
        if (!validBaseUrl(body.base_url)) return fail(400, 40001, seed.texts.bad_request)
        channel.base_url = body.base_url
      }
      if (typeof body.model_name === 'string' && body.model_name) channel.model_name = body.model_name
      if (body.status === 'active' || body.status === 'disabled') channel.status = body.status
      if (typeof body.api_key === 'string' && body.api_key) channel.has_key = true // 非空=重置（密文不落 mock）
      if (body.stream_idle_timeout_ms !== undefined) channel.stream_idle_timeout_ms = body.stream_idle_timeout_ms
      if (body.request_max_retries !== undefined) channel.request_max_retries = body.request_max_retries
      return ok(outOf(channel))
    }

    // DELETE /model-channels/{id}：默认通道禁删 40001；被 agent 引用 40902
    if (method === 'DELETE' && sub === '') {
      if (channel.is_default) return fail(400, 40001, seed.texts.default_delete_forbidden)
      if (channel.referenced_agents > 0) {
        return fail(
          409,
          40902,
          `${seed.texts.referenced_delete_prefix}${channel.referenced_agents}${seed.texts.referenced_delete_suffix}`,
        )
      }
      channels.splice(channels.indexOf(channel), 1)
      return ok({ deleted: true })
    }

    // POST /model-channels/{id}/test：成功/失败双态；disabled 行不翻盘 status 仅写测试结果
    if (method === 'POST' && sub === '/test') {
      const scenario = testScenario()
      channel.last_test_at = new Date().toISOString()
      if (scenario === 'ok') {
        if (channel.status !== 'disabled') channel.status = 'active'
        channel.last_error = null
        return ok<ModelChannelTestOut>({ ok: true, latency_ms: 120 + (id * 37) % 400 })
      }
      const reason = reasonText(scenario)
      if (channel.status !== 'disabled') channel.status = 'error'
      channel.last_error = reason
      return ok<ModelChannelTestOut>({ ok: false, reason })
    }

    // POST /model-channels/{id}/set-default：事务内清旧置新（默认唯一）
    if (method === 'POST' && sub === '/set-default') {
      for (const c of channels) c.is_default = c.id === channel.id
      return ok(outOf(channel))
    }
  }

  return null
}
