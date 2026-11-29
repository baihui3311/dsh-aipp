/**
 * 管理后台接口封装（迭代 5，契约 7.2~7.5）：
 * - stats：GET /stats/usage（4 维度 estimated 分列）+ GET /system/status（简版监控）
 * - audit：GET /audit/logs（四维筛选分页）+ GET /audit/operators + GET /audit/logs/export（CSV）
 * - security：GET/PUT /security/policy + POST /sessions/purge（dry-run 预览/执行）
 * CSV 导出为非信封响应（text/csv），单独走 fetch/Blob 链路；mock 模式由 http.devMockTransport 桥
 * 返回 {csv, filename}（生产构建桥恒 null 不入包）。
 * 迭代 10 增量（任务分解-迭代10 §7.11 既有扩展）：UsageDim +channel（类型已落 types/index.ts，
 * UsageParams.dim 随之可传 'channel'；用量页通道筛选维度与分列实现归 T23，本文件零行为变更）。
 */
import { ApiError, BIZ, apiRequest, devMockTransport, tokenStore } from './http'
import type {
  AuditLogPage,
  AuditOperator,
  PurgeResult,
  SecurityPolicyIn,
  SecurityPolicyOut,
  SystemStatusOut,
  UsageDim,
  UsageOut,
} from '../types'

function toQuery(params: Record<string, string | number | undefined>): string {
  const search = new URLSearchParams()
  Object.entries(params).forEach(([key, value]) => {
    if (value !== undefined && value !== '') search.set(key, String(value))
  })
  const s = search.toString()
  return s ? `?${s}` : ''
}

// ---------- 用量统计与系统状态（stats:read，契约 7.2/7.5） ----------

export interface UsageParams {
  dim: UsageDim
  /** YYYY-MM-DD 闭区间；缺省服务端按近 7 天 */
  from?: string
  to?: string
}

/** GET /stats/usage（跨度 >90 天/起止倒置/dim 枚举外 → 40001） */
export function getUsage(params: UsageParams): Promise<UsageOut> {
  return apiRequest<UsageOut>(
    `/stats/usage${toQuery({ dim: params.dim, from: params.from, to: params.to })}`,
  )
}

/** GET /system/status（db/redis 任一 down 仍 200，监控页须可见故障，D5-10；
 *  迭代 7（契约 §7.6）：响应 +knowledge 区块「知识库与嵌入」（嵌入模型三态/平台分块总量/各库明细/队列），
 *  类型见 types/index.ts SystemStatusOut.knowledge，监控页区块见 SystemStatusView） */
export function getSystemStatus(): Promise<SystemStatusOut> {
  return apiRequest<SystemStatusOut>('/system/status')
}

// ---------- 审计查看（audit:read，契约 7.3） ----------

export interface AuditFilters {
  user_id?: number
  /** 精确（tool.invoke）或前缀组（auth.*） */
  action?: string
  from?: string
  to?: string
  keyword?: string
}

function auditQuery(filters: AuditFilters): string {
  return toQuery({
    user_id: filters.user_id,
    action: filters.action,
    from: filters.from,
    to: filters.to,
    keyword: filters.keyword,
  })
}

/** GET /audit/logs（size 枚举 20|50，枚举外 40001；created_at DESC + id DESC 稳定分页） */
export function getAuditLogs(filters: AuditFilters, page: number, size: number): Promise<AuditLogPage> {
  const base = auditQuery(filters)
  const sep = base === '' ? '?' : '&'
  return apiRequest<AuditLogPage>(`/audit/logs${base}${sep}page=${page}&size=${size}`)
}

/** GET /audit/operators（操作者下拉数据，D5-15） */
export function getAuditOperators(): Promise<{ items: AuditOperator[] }> {
  return apiRequest<{ items: AuditOperator[] }>('/audit/operators')
}

/** 触发浏览器下载（UTF-8 BOM 由服务端/mock 内容自带，Excel 中文不乱码，D5-14） */
function downloadCsv(csv: BlobPart, filename: string): void {
  const blob = new Blob([csv], { type: 'text/csv;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  document.body.appendChild(a)
  a.click()
  document.body.removeChild(a)
  URL.revokeObjectURL(url)
}

/**
 * GET /audit/logs/export（P1，D5-14）：同筛选先 COUNT >10000 → 40001「结果过多，请先收窄筛选」。
 * 真实模式为非信封 text/csv 响应：Content-Type 分支处理；错误时按 JSON 信封解析抛 ApiError。
 */
export async function exportAuditCsv(filters: AuditFilters): Promise<void> {
  const qs = auditQuery(filters)
  const mocked = await devMockTransport(`/audit/logs/export${qs}`, {
    method: 'GET',
    accessToken: tokenStore.access,
  })
  if (mocked !== null) {
    if (mocked.body.code !== 0) {
      throw new ApiError(mocked.body.code, mocked.body.message, mocked.status, mocked.body.data)
    }
    const data = mocked.body.data as { csv: string; filename: string }
    downloadCsv(data.csv, data.filename)
    return
  }
  let res: Response
  try {
    res = await fetch(`/api/v1/audit/logs/export${qs}`, {
      method: 'GET',
      headers: tokenStore.access ? { Authorization: `Bearer ${tokenStore.access}` } : {},
    })
  } catch {
    throw new ApiError(-1, '网络异常，请检查连接后重试', 0)
  }
  const contentType = res.headers.get('Content-Type') ?? ''
  if (res.ok && contentType.includes('text/csv')) {
    // 字节保真（B-1/T05 联调修复）：res.text() 按 UTF-8 解码会剥首一个 BOM，
    // 改用 arrayBuffer 原样落盘，服务端 BOM 不丢
    const buf = await res.arrayBuffer()
    const disposition = res.headers.get('Content-Disposition') ?? ''
    const match = /filename="?([^";]+)"?/.exec(disposition)
    downloadCsv(buf, match?.[1] ?? 'audit_export.csv')
    return
  }
  // 错误分支：JSON 信封（40001 超限 / 40301 无点 / 42901 限流）
  try {
    const body = (await res.json()) as { code?: number; message?: string }
    if (typeof body.code === 'number') {
      throw new ApiError(body.code, body.message ?? '', res.status)
    }
    throw new ApiError(BIZ.INTERNAL, '服务响应格式异常', res.status)
  } catch (e) {
    if (e instanceof ApiError) throw e
    throw new ApiError(BIZ.INTERNAL, '服务响应格式异常', res.status)
  }
}

// ---------- 策略与会话清理（policy:manage / session:purge，契约 7.4） ----------

/** GET /security/policy（单行；行缺失时服务端兜底默认对象，D5-3） */
export function getPolicy(): Promise<SecurityPolicyOut> {
  return apiRequest<SecurityPolicyOut>('/security/policy')
}

/** PUT /security/policy（全字段替换，范围与 CHECK 同域，越界 40001；保存即生效 + policy.update 审计） */
export function putPolicy(payload: SecurityPolicyIn): Promise<SecurityPolicyOut> {
  return apiRequest<SecurityPolicyOut>('/security/policy', { method: 'PUT', body: payload })
}

/** POST /sessions/purge（dry_run 缺省 true 安全默认；执行并发冲突 40903；两种模式均落 session.purge 审计） */
export function purgeSessions(dryRun: boolean): Promise<PurgeResult> {
  return apiRequest<PurgeResult>('/sessions/purge', { method: 'POST', body: { dry_run: dryRun } })
}
