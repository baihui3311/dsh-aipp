/**
 * 命令接口封装（迭代 10，契约 §7.5；列表挂 command:confirm，R10-07/R10-08）。
 * T17 空壳先行（D10-25⑧）：函数签名+类型一次落盘，实现归 T20（CommandCenterView + ConfirmCard）。
 * confirm/cancel 经 X-Confirm-Token 头（一次性确认票据，D10-17）——apiRequest 无自定义头通道，
 * 实现时需扩展 http 层或走独立 fetch（同 SSE/上传先例，T20 自行裁定，本骨架仅冻结签名）。
 * 错误码：40001 token 缺失/不匹配/场景未注册、40301 非发起人、40901 重复确认/已过期（按 code+路径分支）。
 *
 * T20 裁定（X-Confirm-Token 传输口径）：real 模式走独立 fetch 携带 X-Confirm-Token 头 +
 * 手工解信封（uploadSkill 先例，http.realTransport 固定 JSON 通道无自定义头通道）；
 * mock 模式头不可穿 mock 层，经 http.devMockTransport 桥 init.body 摘要 {confirm_token} 传递
 * （iter10_command.ts 空壳注释既定口径；生产构建桥恒 null 不入包）。
 */
import { ApiError, BIZ, apiRequest, devMockTransport, tokenStore } from './http'
import type {
  CommandCancelOut,
  CommandConfirmOut,
  CommandDetail,
  CommandItem,
  CommandListQuery,
  CommandPolicyRule,
  Page,
  PolicyRuleListQuery,
} from '../types'

/** GET /commands：分页列表（?status=&scene_code=&page=；draft_json 不回显于列表） */
export function listCommands(query: CommandListQuery): Promise<Page<CommandItem>> {
  const params = new URLSearchParams()
  if (query.status) params.set('status', query.status)
  if (query.scene_code && query.scene_code.trim() !== '') params.set('scene_code', query.scene_code.trim())
  params.set('page', String(query.page ?? 1))
  params.set('size', String(query.size ?? 20))
  return apiRequest<Page<CommandItem>>(`/commands?${params.toString()}`)
}

/** GET /commands/{id}：详情（draft 内 confirm_token 字段服务端剥离后返回） */
export function getCommandDetail(id: number): Promise<CommandDetail> {
  return apiRequest<CommandDetail>(`/commands/${id}`)
}

/**
 * confirm/cancel 共用传输（T20 裁定口径）：
 * - mock：devMockTransport 桥 body 摘要 {confirm_token}（头不可穿 mock 层）
 * - real：独立 fetch 携带 X-Confirm-Token 头，手工解信封（uploadSkill 先例；
 *   无 refresh 重放——票据一次性语义下重放无意义，40102 直抛由调用方 toast）
 */
async function postWithConfirmToken<T>(path: string, confirmToken: string): Promise<T> {
  const mocked = await devMockTransport(path, {
    method: 'POST',
    body: { confirm_token: confirmToken },
    accessToken: tokenStore.access,
  })
  if (mocked !== null) {
    if (mocked.body.code !== 0) {
      throw new ApiError(mocked.body.code, mocked.body.message, mocked.status, mocked.body.data)
    }
    return mocked.body.data as T
  }
  let res: Response
  try {
    res = await fetch(`/api/v1${path}`, {
      method: 'POST',
      headers: {
        ...(tokenStore.access ? { Authorization: `Bearer ${tokenStore.access}` } : {}),
        'X-Confirm-Token': confirmToken,
      },
    })
  } catch {
    throw new ApiError(-1, '网络异常，请检查连接后重试', 0)
  }
  let body: { code?: number; message?: string; data?: unknown }
  try {
    body = (await res.json()) as { code?: number; message?: string; data?: unknown }
  } catch {
    const message = res.status >= 500 ? '服务暂不可用，请稍后重试' : '服务响应格式异常'
    throw new ApiError(BIZ.INTERNAL, message, res.status)
  }
  if (typeof body.code !== 'number') {
    throw new ApiError(BIZ.INTERNAL, '服务响应格式异常', res.status)
  }
  if (body.code !== 0) {
    throw new ApiError(body.code, body.message ?? '', res.status, body.data ?? null)
  }
  return body.data as T
}

/**
 * POST /commands/{id}/confirm：确认执行（头 X-Confirm-Token；幂等——已处理直返首次结果不重放）。
 * remember='session'（codex 对照 C-3）：批准固化——落本会话 allow 规则，本会话内
 * 同类命令（同场景+同动作+同目标表）后续自动执行；global 档预留不做。
 */
export function confirmCommand(
  id: number,
  confirmToken: string,
  remember?: 'session',
): Promise<CommandConfirmOut> {
  return postWithConfirmToken<CommandConfirmOut>(
    `/commands/${id}/confirm${remember ? `?remember=${remember}` : ''}`,
    confirmToken,
  )
}

/** POST /commands/{id}/cancel：取消（头 X-Confirm-Token；仅发起人可取消） */
export function cancelCommand(id: number, confirmToken: string): Promise<CommandCancelOut> {
  return postWithConfirmToken<CommandCancelOut>(`/commands/${id}/cancel`, confirmToken)
}

// ---------- 确认策略规则管理（codex 对照 C-3；只读+删除，无手工新增端点） ----------

/** GET /commands/policy-rules：规则分页列表 */
export function listPolicyRules(query: PolicyRuleListQuery): Promise<Page<CommandPolicyRule>> {
  const params = new URLSearchParams()
  if (query.scene_code && query.scene_code.trim() !== '') params.set('scene_code', query.scene_code.trim())
  if (query.scope) params.set('scope', query.scope)
  params.set('page', String(query.page ?? 1))
  params.set('size', String(query.size ?? 20))
  return apiRequest<Page<CommandPolicyRule>>(`/commands/policy-rules?${params.toString()}`)
}

/** DELETE /commands/policy-rules/{id}：删规则（仅收窄自动化，安全方向；40401 不存在） */
export function deletePolicyRule(id: number): Promise<{ deleted: boolean }> {
  return apiRequest<{ deleted: boolean }>(`/commands/policy-rules/${id}`, { method: 'DELETE' })
}
