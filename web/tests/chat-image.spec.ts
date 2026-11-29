import { describe, expect, it } from 'vitest'
import { IMAGE_MAX_EDGE, IMAGE_QUALITY, calcTargetSize, compressImage } from '../src/components/chat/chat-image'

describe('视觉：等比缩放目标尺寸（calcTargetSize）', () => {
  it('未超长边原样返回', () => {
    expect(calcTargetSize(1000, 500, IMAGE_MAX_EDGE)).toEqual([1000, 500])
    expect(calcTargetSize(1568, 1568, IMAGE_MAX_EDGE)).toEqual([1568, 1568])
  })

  it('横图超限：长边压到 1568，短边等比取整', () => {
    expect(calcTargetSize(3136, 1568, IMAGE_MAX_EDGE)).toEqual([1568, 784])
  })

  it('竖图超限：长边（高）压到 1568', () => {
    expect(calcTargetSize(1500, 3000, IMAGE_MAX_EDGE)).toEqual([784, 1568])
  })

  it('极端比例不产生 0 维（至少 1px）', () => {
    const [w, h] = calcTargetSize(10_000, 2, IMAGE_MAX_EDGE)
    expect(w).toBe(IMAGE_MAX_EDGE)
    expect(h).toBeGreaterThanOrEqual(1)
  })

  it('非法尺寸原样返回', () => {
    expect(calcTargetSize(0, 0, IMAGE_MAX_EDGE)).toEqual([0, 0])
  })
})

describe('视觉：压缩回退（compressImage，happy-dom 无解码/画布）', () => {
  it('GIF dataURL 原样透传（动图压缩会定格）', async () => {
    const gif = 'data:image/gif;base64,R0lGODlhAQABAAAAACw='
    await expect(compressImage(gif)).resolves.toBe(gif)
  })

  it('解码失败/画布不可用 → 原样返回（不阻断附件流）', async () => {
    const png = 'data:image/png;base64,AAAA'
    await expect(compressImage(png)).resolves.toBe(png)
  })
})

describe('视觉：输出参数', () => {
  it('上限与质量常量口径', () => {
    expect(IMAGE_MAX_EDGE).toBe(1568)
    expect(IMAGE_QUALITY).toBe(0.85)
  })
})
