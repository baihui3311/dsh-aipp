/**
 * 报告产物动作（2026-10-14 第 4 期画布轮：自 ReportArtifactCard 抽出，入口卡与画布头共用一份实现）
 * - 新窗口打开：blob URL 直开完整内容（60s 回收防泄漏；弹窗被拦截走 toast 提示）
 * - 下载：.html / .md，文件名安全化与后端 artifact_export._safe_stem 同口径
 * - 发布：POST /webapps（快照），闸口 webapp:manage 在后端，前端仅按权限决定按钮可见
 * - md 新窗口壳：渲染后正文 + 与对话内 md 一致的极简静态样式
 * 文案来自 texts.json（UI 框架层常量，A2 扫描白名单豁免项）。
 */
import { computed } from 'vue'
import { ApiError } from '../../api/http'
import { publishWebapp } from '../../api/webapp'
import { useAuthStore } from '../../stores/auth'
import { useToast } from '../../composables/useToast'
import { renderMarkdown } from '../../utils/markdown'
import texts from './texts.json'

export interface ReportBody {
  id: number
  title: string
  html: string
  md: string
  ready: boolean
}

function escapeHtml(s: string): string {
  return s.replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c] ?? c)
}

export function useReportActions(body: () => ReportBody) {
  const t = texts.report
  const auth = useAuthStore()
  const toast = useToast()

  const isMd = computed(() => body().md !== '')
  const mdPreviewHtml = computed(() => (isMd.value ? renderMarkdown(body().md) : ''))
  const hasBody = computed(() => body().html !== '' || isMd.value)

  /** 文件名 = {安全化标题}.html/.md */
  function safeStem(): string {
    const stem = (body().title || '报告').replace(/[\\/:*?"<>|\r\n\t]+/g, '_').replace(/^_+|_+$/g, '')
    return (stem || 'report').slice(0, 50)
  }

  /** md 新窗口壳（html 报告直接用原文） */
  function shellPayload(): string {
    const { html, md } = body()
    if (!isMd.value) return html
    return (
      '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">' +
      '<title>' + escapeHtml(body().title || 'MD 文档') + '</title><style>' +
      'body{font-family:"Microsoft YaHei","PingFang SC",-apple-system,sans-serif;max-width:860px;margin:0 auto;padding:32px 20px;line-height:1.75;color:#1d1d1f;font-size:15px}' +
      'h1,h2,h3,h4{line-height:1.4;margin:1.2em 0 .5em}p{margin:.6em 0}' +
      'table{border-collapse:collapse;width:100%;margin:1em 0}th,td{border:1px solid #e5e5ea;padding:6px 10px;text-align:left}th{background:#f5f5f7}' +
      'code{background:#ececf0;padding:1px 4px;border-radius:4px;font-family:Consolas,Menlo,monospace;font-size:.9em}' +
      'pre{background:#f6f6f8;border:1px solid #e5e5ea;border-radius:6px;padding:12px;overflow:auto}pre code{background:transparent;padding:0}' +
      'blockquote{border-left:3px solid #e5e5ea;margin:8px 0;padding:2px 12px;color:#4d4d52}' +
      'ul,ol{padding-left:1.5em}a{color:#1b5fd0}' +
      '</style></head><body>' + renderMarkdown(md) + '</body></html>'
    )
  }

  function openInNewWindow(): void {
    const payload = shellPayload()
    if (!payload) return
    const blob = new Blob([payload], { type: 'text/html;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const win = window.open(url, '_blank')
    if (!win) {
      URL.revokeObjectURL(url)
      toast.show(t.open_blocked, 'error')
      return
    }
    setTimeout(() => URL.revokeObjectURL(url), 60_000)
  }

  function download(): void {
    const { html, md } = body()
    const payload = isMd.value ? md : html
    if (!payload) return
    try {
      const blob = new Blob([payload], {
        type: isMd.value ? 'text/markdown;charset=utf-8' : 'text/html;charset=utf-8',
      })
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = `${safeStem()}.${isMd.value ? 'md' : 'html'}`
      document.body.appendChild(a)
      a.click()
      document.body.removeChild(a)
      URL.revokeObjectURL(url)
      toast.show(t.download_success, 'success')
    } catch (err) {
      toast.show(err instanceof ApiError ? err.message : t.download_failed, 'error')
    }
  }

  /** 发布按钮可见性：仅持 webapp:manage 且 HTML 报告就绪（md 无发布入口） */
  const canPublish = computed(
    () => auth.hasPerm('webapp:manage') && body().ready && body().html !== '',
  )

  async function publish(): Promise<void> {
    if (!body().html) return
    try {
      await publishWebapp({ artifact_id: body().id, title: body().title })
      toast.show(t.publish_success, 'success')
    } catch (e) {
      toast.show(e instanceof ApiError ? e.message : t.publish_failed, 'error')
    }
  }

  return { isMd, hasBody, mdPreviewHtml, safeStem, openInNewWindow, download, publish, canPublish }
}
