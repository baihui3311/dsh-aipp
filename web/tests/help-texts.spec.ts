/**
 * 帮助中心文案结构测试（纯函数/数据，同 tests 先例不挂载组件）：
 * 分区齐全、条目成对非空，防止 texts.json 被改坏导致抽屉渲染缺块。
 */
import { describe, expect, it } from 'vitest'
import texts from '../src/components/help/texts.json'

describe('帮助中心文案结构', () => {
  it('抽屉标题与关闭按钮非空', () => {
    expect(texts.drawer.title).toBe('帮助中心')
    expect(texts.drawer.close.length).toBeGreaterThan(0)
  })

  it('五大分区齐全且标题非空', () => {
    for (const key of ['quick', 'ops', 'faq', 'trouble', 'about'] as const) {
      expect(texts[key].title.length).toBeGreaterThan(0)
    }
  })

  it('快速上手步骤完整（标题+说明）', () => {
    expect(texts.quick.steps.length).toBeGreaterThanOrEqual(3)
    for (const s of texts.quick.steps) {
      expect(s.title.length).toBeGreaterThan(0)
      expect(s.desc.length).toBeGreaterThan(5)
    }
  })

  it('速查与故障行均为成对条目', () => {
    expect(texts.ops.rows.length).toBeGreaterThanOrEqual(4)
    expect(texts.trouble.rows.length).toBeGreaterThanOrEqual(4)
    for (const r of texts.ops.rows) {
      expect(r.op.length).toBeGreaterThan(0)
      expect(r.desc.length).toBeGreaterThan(5)
    }
    for (const r of texts.trouble.rows) {
      expect(r.symptom.length).toBeGreaterThan(0)
      expect(r.fix.length).toBeGreaterThan(5)
    }
  })

  it('FAQ 问答成对且答案具体', () => {
    expect(texts.faq.items.length).toBeGreaterThanOrEqual(4)
    for (const item of texts.faq.items) {
      expect(item.q.endsWith('？')).toBe(true)
      expect(item.a.length).toBeGreaterThan(10)
    }
  })

  it('关于区至少三行说明', () => {
    expect(texts.about.lines.length).toBeGreaterThanOrEqual(3)
    for (const l of texts.about.lines) {
      expect(l.length).toBeGreaterThan(5)
    }
  })
})
