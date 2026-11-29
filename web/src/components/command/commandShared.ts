/**
 * 命令中心共享（迭代 10 T20）：文案 + 首接口错误码 → 文案分支（同 skillShared 先例）。
 */
import { BIZ } from '../../api/http'
import texts from './texts.json'

export const commandTexts = texts

export function commandErrorText(code: number): string {
  if (code === BIZ.FORBIDDEN) return commandTexts.errors.err_forbidden
  if (code === BIZ.NOT_FOUND) return commandTexts.errors.err_not_found
  if (code === BIZ.RATE_LIMITED) return commandTexts.errors.err_rate_limited
  if (code === -1) return commandTexts.errors.err_network
  return commandTexts.errors.err_fallback
}
