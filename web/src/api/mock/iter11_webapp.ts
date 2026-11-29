/**
 * 迭代 11 mock 模块：网页小程序（011 种子口径：webapp 表 + webapp:manage 权限点 + dev-webapps 菜单）。
 * 覆盖路由：GET /webapps、POST /webapps、GET /webapps/{id}、PUT /webapps/{id}、DELETE /webapps/{id}。
 * 约定：命中返回 MockResult；未命中返回 null 交下一模块（注册点见 ./index 迭代 10 分发循环）。
 * 镜像后端语义（webapp_service.py）：发布=快照（mock 以 artifact_id 合成 html 快照，409 冲突不模拟）；
 * 仅 kind='report' 类来源可发布（mock 对 artifact_id<=0 拒绝 40001）；40401 不存在；
 * 列表按 id 倒序 + keyword/agent_code 过滤；PUT description null=不改、空串=清空。
 * 鉴权口径：同 iter10_channel——仅校验 accessToken 存在（缺失 40102）；权限点校验交真实模式，
 * mock admin 经 catalog-seed 补授 webapp:manage 保证发布按钮可见（mock 数据口径）。
 */
import type { Page, WebAppDetail, WebAppItem } from '../../types'
import type { MockInit, MockResult } from './index'

interface WebAppRow {
  id: number
  title: string
  description: string | null
  source_agent_code: string | null
  source_artifact_id: number | null
  html: string
  created_at: string
  updated_at: string
}

const rows: WebAppRow[] = []
let idSeq = 1

function ok<T>(data: T): MockResult {
  return { status: 200, body: { code: 0, message: 'ok', data } }
}

function fail(status: number, code: number, message: string): MockResult {
  return { status, body: { code, message, data: null } }
}

function requireAuth(init: MockInit): MockResult | null {
  if (!init.accessToken) return fail(401, 40102, '登录状态已失效，请重新登录')
  return null
}

function toItem(row: WebAppRow): WebAppItem {
  return {
    id: row.id,
    title: row.title,
    description: row.description,
    source_agent_code: row.source_agent_code,
    source_artifact_id: row.source_artifact_id,
    created_at: row.created_at,
    updated_at: row.updated_at,
  }
}

function nowIso(): string {
  return new Date().toISOString().replace(/\.\d{3}Z$/, 'Z')
}

/** mock 发布：以 artifact_id 合成快照 html（真实模式由后端从 artifact.meta_json.html 落库） */
function mockHtml(title: string, artifactId: number): string {
  return [
    '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">',
    '<title>' + title + '</title>',
    '<style>body{font-family:system-ui,sans-serif;margin:40px;color:#1d2939}',
    'h1{font-size:22px}.meta{color:#667085;font-size:13px}</style></head><body>',
    '<h1>' + title + '</h1>',
    '<p class="meta">网页小程序快照（mock 模式 · artifact #' + artifactId + '）</p>',
    '</body></html>',
  ].join('')
}

export function mockWebappRefs(ids: number[]): { id: number; title: string }[] {
  const refs: { id: number; title: string }[] = []
  for (const id of ids) {
    const row = rows.find((r) => r.id === id)
    if (row) refs.push({ id: row.id, title: row.title })
  }
  return refs
}

/** 校验智能体绑定 webapp_ids：存在性（mock 与真实后端 40001 同码）；返回去重保序列表 */
export function mockValidateWebappIds(ids: unknown): number[] | null {
  if (!Array.isArray(ids)) return null
  const out: number[] = []
  for (const raw of ids) {
    const id = Number(raw)
    if (!Number.isInteger(id) || id < 1) return null
    if (!rows.some((r) => r.id === id)) return null
    if (!out.includes(id)) out.push(id)
  }
  return out
}

export async function handleIter11Webapp(
  method: string,
  purePath: string,
  query: URLSearchParams,
  init: MockInit,
): Promise<MockResult | null> {
  if (purePath !== '/webapps' && !purePath.startsWith('/webapps/')) return null
  const authErr = requireAuth(init)
  if (authErr !== null) return authErr

  // GET /webapps：分页列表
  if (purePath === '/webapps' && method === 'GET') {
    const keyword = (query.get('keyword') ?? '').trim().toLowerCase()
    const agentCode = (query.get('agent_code') ?? '').trim()
    const page = Math.max(1, Number(query.get('page') ?? '1') || 1)
    const size = Math.min(100, Math.max(1, Number(query.get('size') ?? '20') || 20))
    let pool = [...rows]
    if (keyword !== '') {
      pool = pool.filter((r) => r.title.toLowerCase().includes(keyword))
    }
    if (agentCode !== '') {
      pool = pool.filter((r) => r.source_agent_code === agentCode)
    }
    pool = [...pool].sort((a, b) => b.id - a.id)
    const data: Page<WebAppItem> = {
      items: pool.slice((page - 1) * size, page * size).map(toItem),
      total: pool.length,
      page,
      size,
    }
    return ok(data)
  }

  // POST /webapps：发布
  if (purePath === '/webapps' && method === 'POST') {
    const body = (init.body ?? {}) as { artifact_id?: number; title?: string; description?: string }
    const artifactId = Number(body.artifact_id ?? 0)
    if (!Number.isInteger(artifactId) || artifactId <= 0) {
      return fail(400, 40001, '仅 HTML 报告产物可发布为网页小程序')
    }
    const title = (body.title ?? '').trim() || `网页小程序 #${artifactId}`
    const ts = nowIso()
    const row: WebAppRow = {
      id: idSeq++,
      title: title.slice(0, 200),
      description: (body.description ?? '').trim() === '' ? null : (body.description ?? '').trim().slice(0, 500),
      source_agent_code: null,
      source_artifact_id: artifactId,
      html: mockHtml(title, artifactId),
      created_at: ts,
      updated_at: ts,
    }
    rows.push(row)
    return ok(toItem(row))
  }

  const m = purePath.match(/^\/webapps\/(\d+)$/)
  if (m) {
    const id = Number(m[1])
    const row = rows.find((r) => r.id === id)

    // GET /webapps/{id}：详情（含 html；mock 无数据文件，files 恒空）
    if (method === 'GET') {
      if (!row) return fail(404, 40401, '网页小程序不存在或已被删除')
      const data: WebAppDetail = { ...toItem(row), html: row.html, files: [] }
      return ok(data)
    }

    // PUT /webapps/{id}：改名/描述
    if (method === 'PUT') {
      if (!row) return fail(404, 40401, '网页小程序不存在或已被删除')
      const body = (init.body ?? {}) as { title?: string | null; description?: string | null }
      if (typeof body.title === 'string' && body.title.trim() !== '') {
        row.title = body.title.trim().slice(0, 200)
      }
      if (typeof body.description === 'string') {
        const desc = body.description.trim()
        row.description = desc === '' ? null : desc.slice(0, 500)
      }
      row.updated_at = nowIso()
      return ok(toItem(row))
    }

    // DELETE /webapps/{id}：删除
    if (method === 'DELETE') {
      if (!row) return fail(404, 40401, '网页小程序不存在或已被删除')
      rows.splice(rows.indexOf(row), 1)
      return ok({ deleted: true })
    }
  }

  return null
}
