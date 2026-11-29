# -*- coding: utf-8 -*-
"""报告统一皮肤（2026-10-15 第 16 期，设计稿 P05/P12 右栏数据窗体收敛·方案①）。

背景：save_report 产出的是模型自带内联样式的整页 HTML，B/S 侧皮肤 CSS 令牌进不去，
实测偏差集中在——主标题蓝色渐变（设计=近黑纯色）、表格无灰底且列名是原始英文字段、
KPI 栅格 2 列（设计=3 列）、正文字号/行高漂移。

方案：模型只产数据骨架，保存时由服务端向 <head> 注入一段「平台皮肤」<style>，
对高频偏差属性做窄域 !important 覆盖；不重构 DOM、不动图表脚本。
两条注入纪律：
- **深色大屏不注入**：body/html 内联背景为深色（#0~#2f / rgb 0~49）的大屏是独立
  设计语言（采购大屏等），强行浅色会毁掉它——检测命中即原样返回；
- **幂等**：已含 `m10-report-skin` 标记的文档（重复保存/回灌）不二次注入。
布局类覆盖全部包在 `@media (min-width: 769px)` 里，避免压掉模型的窄屏降列媒体查询
（【交付守则】手机看板条款）。

注入点唯一：artifact_service.create_report(html=...)——save_report 工具与
rescue 兜底提取两条产报告路径都汇到这里。
"""

import re

SKIN_MARKER = "m10-report-skin"

# 深色大屏判定：body/html 开标签及其 style 内联背景出现深色值
_DARK_BG_RE = re.compile(
    r"#(?:0[0-9a-f]|1[0-9a-f]|2[0-9a-f])[0-9a-f]{2,5}\b"
    r"|rgba?\(\s*(?:[0-9]|[1-4][0-9])\s*[,)]",
    re.IGNORECASE,
)
_BODY_TAG_RE = re.compile(r"<body\b[^>]*>", re.IGNORECASE)
_HTML_TAG_RE = re.compile(r"<html\b[^>]*>", re.IGNORECASE)
_HEAD_OPEN_RE = re.compile(r"<head\b[^>]*>", re.IGNORECASE)
_HTML_OPEN_RE = re.compile(r"<html\b[^>]*>", re.IGNORECASE)
_VIEWPORT_RE = re.compile(r"<meta[^>]+name=[\"']viewport[\"']", re.IGNORECASE)

# 平台皮肤（P12 令牌）：排版与表格全局覆盖；栅格/卡片圆角仅桌面宽度生效
_SKIN_CSS = """<style id="m10-report-skin">
/* M10 平台报告皮肤（保存时注入，勿删）：排版/表格/标题按平台设计令牌统一 */
body {
  font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', 'PingFang SC',
    'Microsoft YaHei', 'Helvetica Neue', Arial, sans-serif !important;
  font-size: 15.5px !important;
  line-height: 1.75 !important;
}
h1, h2, h3, h4 {
  color: #0d0d0d !important;
  background: none !important;
  background-image: none !important;
  -webkit-background-clip: border-box !important;
  -webkit-text-fill-color: #0d0d0d !important;
  font-weight: 650 !important;
}
table {
  border-collapse: collapse !important;
  width: 100% !important;
}
thead th, th {
  background: #f7f7f8 !important;
  color: #5d5d5d !important;
  font-size: 12.5px !important;
  font-weight: 550 !important;
  text-align: left !important;
  padding: 8px 12px !important;
}
td {
  font-size: 13px !important;
  color: #0d0d0d !important;
  border-bottom: 1px solid #ececec !important;
  padding: 8px 12px !important;
}
@media (min-width: 769px) {
  [class*="kpi" i][style*="repeat(2"],
  [class*="kpi" i][style*="repeat(1"] {
    grid-template-columns: repeat(3, minmax(0, 1fr)) !important;
  }
  [class*="kpi" i] {
    border-radius: 14px !important;
  }
}
</style>"""

_VIEWPORT_META = (
    '<meta name="viewport" content="width=device-width, initial-scale=1">'
)


def _is_dark_board(html: str) -> bool:
    """body/html 开标签（含内联 style）出现深色背景 → 判为深色大屏，不注入。"""
    for pattern in (_BODY_TAG_RE, _HTML_TAG_RE):
        m = pattern.search(html)
        if m and _DARK_BG_RE.search(m.group(0)):
            return True
    return False


def apply_skin(html: str) -> str:
    """向模型产出的报告 HTML 注入平台皮肤；md 报告不经过本函数（调用方分支）。"""
    if not html or SKIN_MARKER in html:
        return html
    if _is_dark_board(html):
        return html
    skin = _SKIN_CSS
    # 缺 viewport（【交付守则】要求模型带，兜底补一枚）与皮肤一起注入
    if not _VIEWPORT_RE.search(html):
        skin += _VIEWPORT_META
    m = _HEAD_OPEN_RE.search(html)
    if m:
        return html[: m.end()] + skin + html[m.end():]
    m = _HTML_OPEN_RE.search(html)
    if m:
        return html[: m.end()] + "<head>" + skin + "</head>" + html[m.end():]
    # 连 <html> 都没有的残片：style 块合法出现在片段顶部（doctype 不受影响，
    # 因为本分支前提是没有 html 标签，多数也没有 doctype）
    return skin + html
