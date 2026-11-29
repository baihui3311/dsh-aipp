/**
 * HTTP 层（契约 7.1/7.2）：
 * - 统一信封解包：code!==0 抛 ApiError，调用方按 code 分支（不按 message）
 * - Bearer 头注入；401（40102 令牌无效/过期/吊销）自动 refresh 并重放一次（D-8 body 模式，单飞合并）
 * - 429（42901 通用桶限流）按 Retry-After（封顶 3s）自动重放一次（R10-fix；限流在业务逻辑前拒绝，重放安全）
 * - refresh 失败 → 清空本地会话并广播 onSessionExpired（由 main.ts 注册跳登录页）
 * - mock / real 一键切换：localStorage「m10_api_mode」> import.meta.env.VITE_API_MODE > real
 *   （mock 层仅 DEV 存在：经 devMockTransport/devMockOrg 桥懒载，生产构建摇树剔除恒走 real）
 */
import type { ApiEnvelope, RefreshData } from '../types'

/** 业务错误（code 见 7.1 错误码表） */
export class ApiError extends Error {
  readonly code: number
  readonly httpStatus: number
  readonly data: unknown

  constructor(code: number, message: string, httpStatus: number, data: unknown = null) {
    super(message)
    this.name = 'ApiError'
    this.code = code
    this.httpStatus = httpStatus
    this.data = data
  }
}

/** 业务错误码常量（7.1 表）。迭代 4 补记：本期零新增码（D4-13）——工具失败走对话内结构化回填，
 *  模板管理/artifact 接口复用 40001/40301/40401/42901/50401/50402 既有段位。
 *  迭代 5 补记：本期零新增码（任务分解-迭代5 §7.1）——管理后台接口复用 40001（策略越界/筛选非法/
 *  导出超限/弱密码）、40103（策略化锁定，分钟数动态）、40301（4 新权限点）、40903（purge:lock 冲突）、
 *  42901（通用限流桶）既有段位。
 *  迭代 6 补记：本期零新增码（任务分解-迭代6 §7.1）——智能体/应用/任务接口复用 40001（表单非法/
 *  预置提示词超限/非法 role_id/启用任务超 20 上限）、40301（agent:manage/task:manage 无点）、
 *  40303（general-agent 内置保护）、40304（应用下线会话）、40401（他人任务不暴露存在性）、
 *  40901（agent code 重复）、40903（任务执行中重复立即运行——同 code 不同 message，
 *  前端按 code+场景分支文案，任务场景固定文案见 components/task/texts.json）、42901（通用桶）。
 *  迭代 7 补记：本期零新增码（任务分解-迭代7 §7.1）——知识库接口复用 40001（扩展名白名单外
 *  「仅支持 pdf/docx/xlsx 文件」/超 20MB「文件超过 20MB 上限，请拆分后上传」/单库超 200 文档
 *  「单库文档数已达上限 200」/库已停用下文档操作「知识库已停用，请先启用」/检索与绑定参数非法，
 *  场景文案表见 components/kb/texts.json）、40301（kb:manage 无点直调全部 /kb/*）、40401（不存在
 *  kb id/doc id 不暴露存在性）、40901（知识库重名）、40902（删除有绑定的知识库，detail 含绑定数 N）、
 *  40903（文档 parsing 中重复点重新解析——同 code 不同 message，前端按 code+场景分支）。 */
export const BIZ = {
  BAD_REQUEST: 40001,
  BAD_CREDENTIALS: 40101,
  TOKEN_INVALID: 40102,
  ACCOUNT_LOCKED: 40103,
  FORBIDDEN: 40301,
  ACCOUNT_DISABLED: 40302,
  BUILTIN_PROTECTED: 40303,
  AGENT_OFFLINE: 40304,
  ACCOUNT_PENDING: 40305, // 2026-10-07：自注册账号待管理员审核
  NOT_FOUND: 40401,
  CONFLICT_UNIQUE: 40901,
  CONFLICT_RELATED: 40902,
  CHAT_IN_FLIGHT: 40903, // 迭代 3：同会话在飞流互斥（D3-1 偏差：PRD 原文 40901 与既有唯一冲突同码，改用 40903）
  RATE_LIMITED: 42901,
  INTERNAL: 50000,
  LLM_UNAVAILABLE: 50301,
  PREVIEW_TIMEOUT: 50401, // 迭代 3：预览查询 15s 超时熔断（D3-5）
  DS_UNREACHABLE: 50402, // 迭代 3 QA 闭环：视图注册/列读取/预览时目标库连接失败（D-QA-01）
} as const

// ---------- token 存储（localStorage；http 层自持，避免与 store 循环依赖） ----------
const ACCESS_KEY = 'm10.access_token'
const REFRESH_KEY = 'm10.refresh_token'

export const tokenStore = {
  get access(): string | null {
    return window.localStorage.getItem(ACCESS_KEY)
  },
  get refresh(): string | null {
    return window.localStorage.getItem(REFRESH_KEY)
  },
  save(access: string, refresh: string): void {
    window.localStorage.setItem(ACCESS_KEY, access)
    window.localStorage.setItem(REFRESH_KEY, refresh)
  },
  clear(): void {
    window.localStorage.removeItem(ACCESS_KEY)
    window.localStorage.removeItem(REFRESH_KEY)
  },
}

// ---------- 会话过期广播（refresh 失败时触发；main.ts 注册处理跳登录） ----------
type SessionExpiredHandler = () => void
const expiredHandlers = new Set<SessionExpiredHandler>()

export function onSessionExpired(handler: SessionExpiredHandler): () => void {
  expiredHandlers.add(handler)
  return () => {
    expiredHandlers.delete(handler)
  }
}

function emitSessionExpired(): void {
  tokenStore.clear()
  expiredHandlers.forEach((h) => {
    h()
  })
}

/** SSE 等自定义传输路径复用：refresh 失败/凭证失效时广播会话过期（40102 → 跳登录） */
export function expireSession(): void {
  emitSessionExpired()
}

/** 判定异常是否为用户主动 abort（预览取消；调用方据此静默，不渲染错误卡片） */
export function isAbortError(e: unknown): boolean {
  return e instanceof DOMException && e.name === 'AbortError'
}

// ---------- mock / real 开关 ----------
export type ApiMode = 'mock' | 'real'

export function resolveApiMode(): ApiMode {
  const override = window.localStorage.getItem('m10_api_mode')
  if (override === 'mock' || override === 'real') return override
  return import.meta.env.VITE_API_MODE === 'mock' ? 'mock' : 'real'
}

interface TransportInit {
  method: string
  body?: unknown
  accessToken?: string | null
  /** 迭代 3：预览「取消」语义（AbortController；abort 时原样抛出 AbortError，不包装为网络异常） */
  signal?: AbortSignal
}

interface TransportResult {
  status: number
  body: ApiEnvelope<unknown>
  /** 429 响应的 Retry-After 秒数（限流自愈等待依据；其余响应缺省） */
  retryAfter?: number
}

// ---------- dev-only mock 直连桥（mock 层移出生产包） ----------
// import.meta.env.DEV 生产构建被静态替换为 false：下方动态 import 进入死代码被摇树剔除，
// 整棵 mock 依赖树（index + iter10_* + data/）不产生生产 chunk；生产下两访问器恒返回 null。
type MockModule = typeof import('./mock')
type MockOrgModule = typeof import('./mock/iter10_org')
let devMockCache: MockModule | null = null
let devOrgCache: MockOrgModule | null = null
if (import.meta.env.DEV) {
  void import('./mock').then((m) => {
    devMockCache = m
  })
  void import('./mock/iter10_org').then((m) => {
    devOrgCache = m
  })
}

/** DEV mock 模式传输桥：接管时返回 mock 信封结果；生产/real 模式恒 null（调用方走真实链路） */
export async function devMockTransport(path: string, init: TransportInit): Promise<TransportResult | null> {
  if (import.meta.env.DEV && resolveApiMode() === 'mock' && devMockCache !== null) {
    return devMockCache.mockTransport(path, init)
  }
  return null
}

/** DEV mock 组织镜像模块（iter10_org）；生产/real 模式恒 null */
export function devMockOrg(): MockOrgModule | null {
  return import.meta.env.DEV && resolveApiMode() === 'mock' ? devOrgCache : null
}

/** Retry-After 头解析（限流自愈等待秒数；缺失/非法返回 undefined） */
function parseRetryAfter(v: string | null): number | undefined {
  if (v === null) return undefined
  const n = Number(v)
  return Number.isFinite(n) && n > 0 ? n : undefined
}

async function realTransport(path: string, init: TransportInit): Promise<TransportResult> {
  let res: Response
  try {
    res = await fetch(`/api/v1${path}`, {
      method: init.method,
      headers: {
        'Content-Type': 'application/json',
        ...(init.accessToken ? { Authorization: `Bearer ${init.accessToken}` } : {}),
      },
      body: init.body === undefined ? undefined : JSON.stringify(init.body),
      signal: init.signal ?? null,
    })
  } catch (e) {
    // 调用方主动 abort（预览取消）：原样上抛 AbortError，由调用方识别并静默处理
    if (init.signal?.aborted) throw e
    throw new ApiError(-1, '网络异常，请检查连接后重试', 0)
  }
  let body: ApiEnvelope<unknown>
  try {
    body = (await res.json()) as ApiEnvelope<unknown>
  } catch {
    // 非 JSON 响应（如代理层 5xx）：面向用户可读，不透出技术细节（共享约定 5）
    const message = res.status >= 500 ? '服务暂不可用，请稍后重试' : '服务响应格式异常'
    throw new ApiError(BIZ.INTERNAL, message, res.status)
  }
  // 信封完整性校验：框架级错误页（如默认 404/422 JSON）无 code 字段，统一转为可读错误
  if (typeof body !== 'object' || body === null || typeof body.code !== 'number') {
    const message =
      res.status >= 500
        ? '服务暂不可用，请稍后重试'
        : res.status === 404
          ? '服务未就绪（接口不存在）'
          : '服务响应格式异常'
    throw new ApiError(BIZ.INTERNAL, message, res.status)
  }
  return { status: res.status, body, retryAfter: parseRetryAfter(res.headers.get('retry-after')) }
}

async function transport(path: string, init: TransportInit): Promise<TransportResult> {
  const mocked = await devMockTransport(path, init)
  if (mocked !== null) return mocked
  return realTransport(path, init)
}

// ---------- refresh 单飞（并发 401 只刷新一次，其余请求复用同一次结果） ----------
let refreshFlight: Promise<boolean> | null = null

async function doRefresh(): Promise<boolean> {
  const refreshToken = tokenStore.refresh
  if (!refreshToken) return false
  const result = await transport('/auth/refresh', {
    method: 'POST',
    body: { refresh_token: refreshToken },
  })
  if (result.status === 200 && result.body.code === 0) {
    const data = result.body.data as RefreshData
    tokenStore.save(data.access_token, data.refresh_token)
    return true
  }
  return false
}

function refreshOnce(): Promise<boolean> {
  if (!refreshFlight) {
    refreshFlight = doRefresh()
      .catch(() => false)
      .finally(() => {
        refreshFlight = null
      })
  }
  return refreshFlight
}

export interface RequestOptions {
  method?: 'GET' | 'POST' | 'PUT' | 'DELETE'
  body?: unknown
  /** 默认 true：注入 Bearer 头；login / refresh 传 false */
  auth?: boolean
  /** 默认 true：40102 时自动 refresh 并重放一次 */
  retry?: boolean
  /** 默认 true：42901 限流时按 Retry-After（封顶 3s）自动重放一次 */
  rateLimitRetry?: boolean
  /** 可选中止通道（预览取消；abort 时抛 DOMException AbortError 而非 ApiError） */
  signal?: AbortSignal
}

/** 统一请求入口：解包信封；业务码非 0 抛 ApiError */
export async function apiRequest<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { method = 'GET', body, auth = true, retry = true, rateLimitRetry = true, signal } = options
  const result = await transport(path, {
    method,
    body,
    accessToken: auth ? tokenStore.access : null,
    signal,
  })

  // 42901（通用桶限流）→ 按 Retry-After（封顶 3s）等待后重放一次（R10-fix）：
  // 限流中间件在进入业务逻辑前即拒绝，重放不会重复执行业务；窗口最长 60s，
  // 封顶 3s 避免极端等待，重放仍超限则原样抛出由页面错误面板兜底
  if (result.status === 429 && result.body.code === BIZ.RATE_LIMITED && rateLimitRetry) {
    const waitMs = Math.min(result.retryAfter ?? 1, 3) * 1000
    await new Promise((resolve) => setTimeout(resolve, waitMs))
    if (signal?.aborted) throw new DOMException('Aborted', 'AbortError')
    return apiRequest<T>(path, { method, body, auth, retry, rateLimitRetry: false, signal })
  }

  // 40102（令牌无效/过期/已吊销）→ 自动 refresh 后原样重放一次（D-8）
  if (result.status === 401 && result.body.code === BIZ.TOKEN_INVALID && auth && retry) {
    const refreshed = await refreshOnce()
    if (refreshed) {
      return apiRequest<T>(path, { method, body, auth, retry: false, signal })
    }
    emitSessionExpired()
    throw new ApiError(BIZ.TOKEN_INVALID, '登录已过期，请重新登录', 401)
  }

  if (result.body.code !== 0) {
    throw new ApiError(result.body.code, result.body.message, result.status, result.body.data)
  }
  return result.body.data as T
}
