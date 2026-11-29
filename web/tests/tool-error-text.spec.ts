import { describe, expect, it } from 'vitest'
import { BIZ } from '../src/api/http'
import { failureBriefOf, toolErrorText, toolFailureText } from '../src/stores/chat'
import type { ToolCallError } from '../src/types'

/**
 * 工具失败文案（GLM 大屏批次）：企业场景禁止「查询未完成」这类零信息提示，
 * 必须回答「哪个对象失败 / 为什么 / 哪条语句」——三者由服务端 message/target/statement 承载。
 */
const serverError = {
  code: BIZ.NOT_FOUND,
  message:
    '数据源 NBSLM2021 中不存在名为 dbo.T_PRD_MOENTRY_L 的表或视图（登录账号无权限时同样不可见）。' +
    '请先用 list_tables 带关键词确认表名，或直接改用已注册视图',
  target: 'NBSLM2021 · dbo.T_PRD_MOENTRY_L',
  statement: 'SELECT TOP (2) * FROM [dbo].[T_PRD_MOENTRY_L]',
} satisfies ToolCallError

describe('工具失败文案：服务端 message 优先', () => {
  it('有 message 时原样展示（含失败对象名与原因，不再按 code 拼通用文案）', () => {
    expect(toolFailureText(serverError)).toBe(serverError.message)
  })

  it('标题行一句话原因取首句（展开详情仍给全文）', () => {
    const brief = failureBriefOf(serverError)
    expect(brief).toContain('dbo.T_PRD_MOENTRY_L')
    expect(brief).not.toContain('list_tables')
  })

  it('message 为空串/空白视为缺失，回落按 code 兜底', () => {
    expect(toolFailureText({ ...serverError, message: '   ' })).toBe(
      toolErrorText(BIZ.NOT_FOUND),
    )
  })

  it('旧会话回放无 message：按 code 兜底且兜底文案自身可解释（不含「查询未完成」）', () => {
    const legacy: ToolCallError[] = [
      { code: BIZ.FORBIDDEN, message: '' },
      { code: BIZ.NOT_FOUND, message: '' },
      { code: BIZ.RATE_LIMITED, message: '' },
      { code: BIZ.PREVIEW_TIMEOUT, message: '' },
      { code: BIZ.DS_UNREACHABLE, message: '' },
      { code: BIZ.INTERNAL, message: '' },
    ]
    for (const error of legacy) {
      const text = toolFailureText(error)
      expect(text).not.toContain('查询未完成')
      expect(text.length).toBeGreaterThan(0)
    }
    expect(toolFailureText({ code: BIZ.NOT_FOUND, message: '' })).toContain('不存在')
    expect(toolFailureText(null)).not.toContain('查询未完成')
  })
})
