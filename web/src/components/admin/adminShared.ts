/**
 * 管理后台共享（迭代 5）：文案入口 + 错误文案按 code 分支（禁按 message，PRD 5.4 枚举）。
 * 仅密码策略类 40001 允许行内展示服务端 message（契约 7.1：文案含当前策略动态描述，D5-2）。
 */
import texts from './texts.json'

export const adminTexts = texts

/** 统一错误文案（按 code 分支；未知码走 fallback） */
export function adminErrorText(code: number): string {
  const map = texts.errors as Record<string, string>
  return map[String(code)] ?? texts.errors.fallback
}

/** 密码策略描述句（由策略字段动态拼装，与后端 validate_password 文案同口径，D5-2/共享约定 31） */
export function describePwdPolicy(policy: {
  pwd_min_length: number
  pwd_require_upper: boolean
  pwd_require_lower: boolean
  pwd_require_digit: boolean
}): string {
  const u = texts.users
  const parts: string[] = []
  if (policy.pwd_require_upper) parts.push(u.pwd_rule_upper)
  if (policy.pwd_require_lower) parts.push(u.pwd_rule_lower)
  if (policy.pwd_require_digit) parts.push(u.pwd_rule_digit)
  const lengthRule = u.pwd_rule_length.replace('{n}', String(policy.pwd_min_length))
  return parts.length > 0 ? `${lengthRule}，${u.pwd_rule_need}${parts.join(u.pwd_rule_join)}` : lengthRule
}

/** 审计「结果」列友好文案映射（PRD R5-10；按 action + detail_json reason 分支） */
export function loginResultText(action: string, detailJson: string): string {
  const a = texts.audit
  if (action === 'auth.login') return a.result_login
  if (action === 'auth.logout') return a.result_logout
  if (action === 'auth.login_failed') {
    // 锁定期失败：detail_json reason=locked（应用层约定字段；解析失败按密码错误兜底）
    try {
      const detail = JSON.parse(detailJson) as { reason?: unknown }
      if (detail.reason === 'locked') return a.result_locked
    } catch {
      // detail 非 JSON 时按默认分支
    }
    return a.result_login_failed
  }
  return a.result_fallback
}

/** 审计 action code → 中文名（枚举见 texts.action_groups；未收录的 code 原样展示） */
export function actionNameOf(code: string): string {
  for (const group of texts.action_groups) {
    for (const item of group.items) {
      if (item.code === code) return item.name
    }
  }
  return code
}
