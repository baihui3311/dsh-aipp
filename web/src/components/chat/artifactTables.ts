/**
 * 从 HTML 产物里还原静态表格（第 8 期画布「数据」态 / 第 11 期全屏看板页共用）。
 *
 * 报告与看板产物没有 artifact→行集 的接口，能拿到的只有产物自身 HTML，所以「数据」
 * 页签展示的是**报告内嵌表格**，不是数据库原始行——UI 上必须写明这一点。
 * 用 DOMParser 只解析不执行脚本（看板类报告的表格是内嵌 JS 画的，静态 HTML 里没有
 * `<table>` 元素，此时返回空数组，调用方据此不出现「数据」页签）。
 */
export interface DataTable {
  columns: string[]
  rows: string[][]
}

const MAX_TABLES = 8
const MAX_ROWS = 200

export function extractTables(html: string): DataTable[] {
  if (!html || !html.includes('<table')) return []
  try {
    const doc = new DOMParser().parseFromString(html, 'text/html')
    const out: DataTable[] = []
    for (const tb of [...doc.querySelectorAll('table')].slice(0, MAX_TABLES)) {
      const grid = [...tb.querySelectorAll('tr')]
        .slice(0, MAX_ROWS)
        .map((tr) => [...tr.querySelectorAll('th,td')].map((c) => (c.textContent ?? '').replace(/\s+/g, ' ').trim()))
        .filter((r) => r.length > 0)
      if (grid.length < 2) continue
      const width = Math.max(...grid.map((r) => r.length))
      const pad = (r: string[]): string[] => [...r, ...Array(Math.max(0, width - r.length)).fill('')]
      out.push({ columns: pad(grid[0]), rows: grid.slice(1).map(pad) })
    }
    return out
  } catch {
    return []
  }
}
