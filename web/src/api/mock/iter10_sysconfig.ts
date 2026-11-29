/**
 * 迭代 10 mock 模块：系统设置（契约 §7.6，实现归 T21；数据与 009 种子口径对齐，含种子管控 4 键）。
 * 覆盖路由：GET /configs、PUT /configs/{group}/{key}、POST /configs、DELETE /configs/{group}/{key}。
 * 约定：命中返回 MockResult；未命中返回 null 交下一模块（注册点见 ./index 迭代 10 分发循环）。
 * 注意：种子管控 4 键（command.confirm_expire_hours/data_scope.enforce/skill.upload_max_mb/
 * skill.zip_max_entries）DELETE 须 40001；类型校验失败 40001（int/bool/json 解析）。
 * 鉴权口径：mock/index.ts 封盘且鉴权助手未导出，本模块自包含——仅校验 accessToken 存在（缺失 40102）；
 * catalog-seed 用户本无 config:manage 权限点，不复刻权限点校验（否则 mock 闭环必断）。
 */
import type { ConfigGroup, ConfigItem, ConfigValueType } from '../../types'
import type { MockInit, MockResult } from './index'
import seed from './data/iter10-sysconfig-seed.json'

interface ConfigRow extends ConfigItem {
  group_code: string
}

const VALUE_TYPES: readonly ConfigValueType[] = ['string', 'int', 'bool', 'json']
const BOOL_WORDS = ['true', '1', 'on', 'yes', 'false', '0', 'off', 'no']

// 进程内可变状态（写路径即时反映，等价后端写后即失效缓存热生效）
const rows: ConfigRow[] = seed.items.map((it) => ({
  group_code: it.group_code,
  cfg_key: it.cfg_key,
  cfg_value: it.cfg_value,
  value_type: it.value_type as ConfigValueType,
  description: it.description,
  updated_by: it.updated_by,
  updated_at: '2026-09-01T09:00:00+08:00',
}))

function ok<T>(data: T): MockResult {
  return { status: 200, body: { code: 0, message: 'ok', data } }
}

function fail(status: number, code: number, message: string): MockResult {
  return { status, body: { code, message, data: null } }
}

/** 类型校验镜像 sys_config_service._parse_value：解析失败返错误文案，通过返 null */
function validateValue(cfgValue: string, valueType: ConfigValueType): string | null {
  const t = seed.texts
  const mismatch = `${t.type_mismatch_prefix}${valueType}${t.type_mismatch_mid}${cfgValue}${t.type_mismatch_suffix}`
  if (valueType === 'string') return null
  if (valueType === 'int') {
    return /^[+-]?\d+$/.test(cfgValue.trim()) ? null : mismatch
  }
  if (valueType === 'bool') {
    return BOOL_WORDS.includes(cfgValue.trim().toLowerCase()) ? null : mismatch
  }
  try {
    JSON.parse(cfgValue)
    return null
  } catch {
    return mismatch
  }
}

function toItem(row: ConfigRow): ConfigItem {
  return {
    cfg_key: row.cfg_key,
    cfg_value: row.cfg_value,
    value_type: row.value_type,
    description: row.description,
    updated_by: row.updated_by,
    updated_at: row.updated_at,
  }
}

function listGroups(): ConfigGroup[] {
  const order: string[] = []
  const map = new Map<string, ConfigItem[]>()
  for (const row of rows) {
    if (!map.has(row.group_code)) {
      map.set(row.group_code, [])
      order.push(row.group_code)
    }
    map.get(row.group_code)!.push(toItem(row))
  }
  return order.map((g) => ({ group_code: g, items: map.get(g)! }))
}

export function handleIter10Sysconfig(
  method: string,
  purePath: string,
  query: URLSearchParams,
  init: MockInit,
): MockResult | null {
  void query
  const mItem = purePath.match(/^\/configs\/([^/]+)\/([^/]+)$/)
  if (purePath !== '/configs' && !mItem) return null
  if (!init.accessToken) return fail(401, 40102, seed.texts.unauthorized)

  // GET /configs：分组全量
  if (method === 'GET' && purePath === '/configs') return ok(listGroups())

  // POST /configs：新键创建（重键 40901；类型校验 40001）
  if (method === 'POST' && purePath === '/configs') {
    const body = (init.body ?? {}) as Partial<{
      group_code: string
      cfg_key: string
      cfg_value: string
      value_type: string
      description: string
    }>
    if (
      !body.group_code ||
      !body.cfg_key ||
      typeof body.cfg_value !== 'string' ||
      !VALUE_TYPES.includes(body.value_type as ConfigValueType)
    ) {
      return fail(400, 40001, seed.texts.bad_request)
    }
    const dup = rows.some((r) => r.group_code === body.group_code && r.cfg_key === body.cfg_key)
    if (dup) return fail(409, 40901, seed.texts.key_taken)
    const mismatch = validateValue(body.cfg_value, body.value_type as ConfigValueType)
    if (mismatch) return fail(400, 40001, mismatch)
    const row: ConfigRow = {
      group_code: body.group_code,
      cfg_key: body.cfg_key,
      cfg_value: body.cfg_value,
      value_type: body.value_type as ConfigValueType,
      description: body.description ?? null,
      updated_by: 1,
      updated_at: new Date().toISOString(),
    }
    rows.push(row)
    return ok(toItem(row))
  }

  if (mItem) {
    const group = decodeURIComponent(mItem[1])
    const key = decodeURIComponent(mItem[2])
    const row = rows.find((r) => r.group_code === group && r.cfg_key === key)

    // PUT /configs/{group}/{key}：改值（不存在 40401；类型校验 40001 误值不进库）
    if (method === 'PUT') {
      if (!row) return fail(404, 40401, seed.texts.not_found)
      const body = (init.body ?? {}) as Partial<{ cfg_value: string }>
      if (typeof body.cfg_value !== 'string') return fail(400, 40001, seed.texts.bad_request)
      const mismatch = validateValue(body.cfg_value, row.value_type)
      if (mismatch) return fail(400, 40001, mismatch)
      row.cfg_value = body.cfg_value
      row.updated_by = 1
      row.updated_at = new Date().toISOString()
      return ok(toItem(row))
    }

    // DELETE /configs/{group}/{key}：管控 4 键 40001；不存在 40401
    if (method === 'DELETE') {
      if ((seed.protected_keys as string[]).includes(key)) {
        return fail(400, 40001, `${seed.texts.protected_prefix}${key}${seed.texts.protected_suffix}`)
      }
      if (!row) return fail(404, 40401, seed.texts.not_found)
      rows.splice(rows.indexOf(row), 1)
      return ok({ deleted: true })
    }
  }

  return null
}
