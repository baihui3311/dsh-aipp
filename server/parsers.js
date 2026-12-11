// Office/PDF 解析（doc_read 的 pdf/docx/xlsx 分支，阶段 5）：纯 JS 库，随包分发。
// 输出统一纯文本形态（doc_read 的 offset/limit 分页在其上游切片）。

export async function parsePdf(buf) {
  // pdf-parse 2.x：PDFParse 类（getText() 返回 { text }）；旧 1.x 为函数调用
  const mod = await import('pdf-parse')
  if (typeof mod.default === 'function') {
    const out = await mod.default(buf)
    return out.text || ''
  }
  const parser = new mod.PDFParse({ data: buf })
  try {
    const out = await parser.getText()
    return (out && out.text) || ''
  } finally {
    await parser.destroy().catch(() => {})
  }
}

export async function parseDocx(buf) {
  const mammoth = (await import('mammoth')).default || (await import('mammoth'))
  const out = await mammoth.extractRawText({ buffer: buf })
  return out.value || ''
}

export async function parseXlsx(buf) {
  const XLSX = await import('xlsx')
  const wb = XLSX.read(buf, { type: 'buffer' })
  const lines = []
  for (const name of wb.SheetNames) {
    const csv = XLSX.utils.sheet_to_csv(wb.Sheets[name])
    if (csv.trim()) lines.push(`# 工作表 ${name}\n${csv}`)
  }
  return lines.join('\n\n')
}

export async function parseAny(ext, buf) {
  if (ext === 'pdf') return parsePdf(buf)
  if (ext === 'docx') return parseDocx(buf)
  if (ext === 'xlsx') return parseXlsx(buf)
  const e = new Error(`不支持的解析格式：${ext}`); e.http = 400; throw e
}
