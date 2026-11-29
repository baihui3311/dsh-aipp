/**
 * Markdown 渲染封装（D2-10）：markdown-it + DOMPurify。
 * LLM 输出不可信，渲染输出一律经 DOMPurify.sanitize 后再 v-html（共享约定 14）。
 * 代码块：自定义 fence 渲染（工具条 + 复制钮，复制交互由 MessageBubble 事件委托处理）；
 * 语法高亮本期不做（范围红线）。
 * 「复制」按钮文本为 UI 框架层常量（A2 扫描白名单豁免项，非目录元数据）。
 */
import MarkdownIt from 'markdown-it'
import DOMPurify from 'dompurify'

const md: MarkdownIt = new MarkdownIt({
  html: false, // 禁内联 HTML：XSS 防线第一层（第二层为 DOMPurify）
  linkify: true,
  breaks: true, // 单行换行即 <br>，贴合对话文本习惯
})

// 代码块自定义渲染：工具条（语言标签 + 复制钮）+ pre/code；按钮经 data-copy-code 供事件委托识别
md.renderer.rules.fence = (tokens, idx): string => {
  const token = tokens[idx]
  const info = token.info.trim()
  const lang = info.length > 0 ? md.utils.escapeHtml(info.split(/\s+/)[0]) : ''
  const code = md.utils.escapeHtml(token.content)
  return (
    `<div class="md-codeblock"><div class="md-codebar">` +
    `<span class="md-code-lang">${lang}</span>` +
    `<button type="button" class="md-code-copy" data-copy-code="1">复制</button>` +
    `</div><pre class="md-pre"><code>${code}</code></pre></div>`
  )
}

/** 渲染并消毒：返回值可直接 v-html */
export function renderMarkdown(text: string): string {
  const raw = md.render(text)
  return DOMPurify.sanitize(raw, { USE_PROFILES: { html: true } })
}
