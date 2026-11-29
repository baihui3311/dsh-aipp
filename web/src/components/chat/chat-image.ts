/**
 * 图片附件工具（2026-10-17 视觉输入）：File → dataURL → canvas 压缩。
 *
 * - fileToDataUrl：FileReader 包装（浏览器 File / 测试 Blob 替身均可）
 * - compressImage：长边超限等比缩至 maxEdge + JPEG 质量 0.85；GIF（动图会定格）
 *   与 canvas 不可用环境（happy-dom）原样返回；纯尺寸计算拆 calcTargetSize 便于单测
 */

/** 压缩后长边上限（GLM 视觉输入安全档，再大无识别收益纯烧 token） */
export const IMAGE_MAX_EDGE = 1568
/** JPEG 输出质量 */
export const IMAGE_QUALITY = 0.85

/** 等比缩放目标尺寸（仅超长边才缩；向上取整保清晰） */
export function calcTargetSize(w: number, h: number, maxEdge: number): [number, number] {
  const long = Math.max(w, h)
  if (long <= maxEdge || long <= 0) return [w, h]
  const ratio = maxEdge / long
  return [Math.max(1, Math.ceil(w * ratio)), Math.max(1, Math.ceil(h * ratio))]
}

export function fileToDataUrl(file: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result))
    reader.onerror = () => reject(reader.error ?? new Error('read failed'))
    reader.readAsDataURL(file)
  })
}

/** dataURL 是否 GIF（动图压缩会定格，原样透传） */
function isGifDataUrl(dataUrl: string): boolean {
  return /^data:image\/gif[;,]/i.test(dataUrl)
}

function loadImage(src: string): Promise<HTMLImageElement | null> {
  return new Promise((resolve) => {
    const img = new Image()
    img.onload = () => resolve(img)
    img.onerror = () => resolve(null)
    img.src = src
  })
}

/**
 * 压缩图片 dataURL：解码成功且 canvas 可用 → 长边缩放 + JPEG 重编码；
 * 否则（GIF/解码失败/canvas 不可用）原样返回。
 */
export async function compressImage(
  dataUrl: string,
  maxEdge = IMAGE_MAX_EDGE,
  quality = IMAGE_QUALITY,
): Promise<string> {
  if (isGifDataUrl(dataUrl)) return dataUrl
  const img = await loadImage(dataUrl)
  if (img === null || !img.naturalWidth || !img.naturalHeight) return dataUrl
  const [tw, th] = calcTargetSize(img.naturalWidth, img.naturalHeight, maxEdge)
  const canvas = document.createElement('canvas')
  canvas.width = tw
  canvas.height = th
  const ctx = canvas.getContext('2d')
  if (ctx === null) return dataUrl
  ctx.drawImage(img, 0, 0, tw, th)
  try {
    const out = canvas.toDataURL('image/jpeg', quality)
    return out.startsWith('data:image/jpeg') ? out : dataUrl
  } catch {
    return dataUrl
  }
}
