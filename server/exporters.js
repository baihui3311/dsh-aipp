// 报告导出（report_export 的 xlsx/docx/pptx 分支，阶段 5）：纯 JS 库，随包分发。
// 全部落盘 work/exports 返回绝对路径（与 Python report_export 出参同形）。
import { mkdirSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

function esc(s) { return String(s == null ? '' : s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;') }

async function exportHtml(title, columns, rows, file) {
  const th = columns.map((c) => `<th>${esc(c.name || c)}</th>`).join('')
  const tr = rows.map((r) => '<tr>' + r.map((v) => `<td>${esc(String(v ?? ''))}</td>`).join('') + '</tr>').join('')
  writeFileSync(file, `<!DOCTYPE html><html><head><meta charset="utf-8"><title>${esc(title)}</title><style>table{border-collapse:collapse}th,td{border:1px solid #ccc;padding:6px 10px}</style></head><body><h2>${esc(title)}</h2><table><thead><tr>${th}</tr></thead><tbody>${tr}</tbody></table></body></html>`)
}

async function exportXlsx(title, columns, rows, file) {
  const ExcelJS = (await import('exceljs')).default
  const wb = new ExcelJS.Workbook()
  const ws = wb.addWorksheet(String(title).slice(0, 30) || 'sheet1')
  ws.addRow(columns.map((c) => c.name || c))
  for (const r of rows) ws.addRow(r)
  await wb.xlsx.writeFile(file)
}

async function exportDocx(title, columns, rows, file) {
  const docx = await import('docx')
  const { Document, Packer, Paragraph, HeadingLevel, Table, TableRow, TableCell, WidthType } = docx
  const header = new TableRow({ children: columns.map((c) => new TableCell({ children: [new Paragraph({ text: String(c.name || c), bold: true })] })) })
  const body = rows.map((r) => new TableRow({ children: r.map((v) => new TableCell({ children: [new Paragraph({ text: String(v ?? '') })] })) }))
  const doc = new Document({
    sections: [{
      children: [
        new Paragraph({ text: String(title), heading: HeadingLevel.HEADING_1 }),
        new Table({ rows: [header, ...body], width: { size: 100, type: WidthType.PERCENTAGE } }),
      ],
    }],
  })
  writeFileSync(file, await Packer.toBuffer(doc))
}

async function exportPptx(title, columns, rows, file) {
  const PptxGenJS = (await import('pptxgenjs')).default
  const pptx = new PptxGenJS()
  const rowsAll = [columns.map((c) => String(c.name || c)), ...rows.map((r) => r.map((v) => String(v ?? '')))]
  const slide = pptx.addSlide()
  slide.addText(String(title), { x: 0.5, y: 0.3, fontSize: 20, bold: true })
  slide.addTable(rowsAll, { x: 0.5, y: 1.1, fontSize: 10, border: { pt: 0.5, color: 'CCCCCC' } })
  await pptx.writeFile({ fileName: file })
}

export async function exportReport(fmt, title, columns, rows, workDir) {
  mkdirSync(workDir, { recursive: true })
  const safe = String(title || 'report').replace(/[\\/:*?"<>|]/g, '_')
  const file = join(workDir, `${safe}-${Date.now()}.${fmt}`)
  if (fmt === 'html') await exportHtml(title, columns, rows, file)
  else if (fmt === 'xlsx') await exportXlsx(title, columns, rows, file)
  else if (fmt === 'docx') await exportDocx(title, columns, rows, file)
  else if (fmt === 'pptx') await exportPptx(title, columns, rows, file)
  else { const e = new Error(`不支持的导出格式：${fmt}`); e.http = 400; throw e }
  return { file, fmt, rows: rows.length }
}
