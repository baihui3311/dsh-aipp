"""连接器端点（2026-09-18：腾讯文档扫码连接，参考 WorkBuddy 连接器体验）。

- POST /connectors/tencent-docs/start：发起扫码连接（mcp:manage 守门），
  返回腾讯文档 OAuth2.0 授权页 URL（自带微信扫码登录），前端 window.open；
- GET  /connectors/tencent-docs/callback：OAuth 回调（免鉴权——浏览器跳转
  无 JWT；防 CSRF 由 state 单次消费保障），换 token 落库后返回自包含结果页
  （千问风内联样式，零外部资源，attempt window.close）。

红线：结果页/日志/审计零凭证内容；授权失败文案脱敏（见 mcp_connector）。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from app.core.deps import get_db, require_perm
from app.schemas.common import ok
from app.services import mcp_connector

router = APIRouter(prefix="/connectors", tags=["connectors"])

_ConnPerm = require_perm("mcp:manage")

_PAGE_SHELL = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>腾讯文档连接结果</title>
<style>
  body {{ margin:0; min-height:100vh; display:flex; align-items:center; justify-content:center;
         background:#f6f7f9; font-family:"PingFang SC","Microsoft YaHei",system-ui,sans-serif; }}
  .card {{ width:360px; padding:36px 32px; background:#fff; border:1px solid #e5e7eb;
          border-radius:12px; text-align:center; box-shadow:0 1px 3px rgba(0,0,0,.04); }}
  .icon {{ width:48px; height:48px; margin:0 auto 16px; border-radius:50%;
          display:flex; align-items:center; justify-content:center; font-size:24px; color:#fff; }}
  .ok   .icon {{ background:#12b76a; }}
  .fail .icon {{ background:#d92d20; }}
  .title {{ font-size:16px; font-weight:600; color:#1d2939; margin-bottom:8px; }}
  .desc  {{ font-size:13px; color:#667085; line-height:1.6; word-break:break-all; }}
</style>
</head>
<body class="{cls}">
  <div class="card">
    <div class="icon">{icon}</div>
    <div class="title">{title}</div>
    <div class="desc">{desc}</div>
  </div>
  <script>setTimeout(function () {{ try {{ window.close(); }} catch (e) {{ }} }}, 4000);</script>
</body>
</html>"""


def _render_page(ok_flag: bool, title: str, desc: str) -> HTMLResponse:
    html = _PAGE_SHELL.format(
        cls="ok" if ok_flag else "fail",
        icon="✓" if ok_flag else "✕",
        title=title,
        desc=desc,
    )
    return HTMLResponse(html)


def _ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


@router.post("/tencent-docs/start", summary="发起腾讯文档扫码连接（返回授权页 URL，授权页含微信扫码登录）")
def start_tencent_docs(
    db: Session = Depends(get_db),
    user=Depends(_ConnPerm),
) -> dict:
    return ok(mcp_connector.start_connect(db, user.id, user.username))


@router.get(
    "/tencent-docs/callback",
    summary="OAuth 回调（免鉴权；state 单次防 CSRF；换 token 落库并自动探测+拉清单）",
    response_class=HTMLResponse,
)
def tencent_docs_callback(
    request: Request,
    code: str = "",
    state: str = "",
    db: Session = Depends(get_db),
) -> HTMLResponse:
    try:
        result = mcp_connector.handle_callback(db, code, state, _ip(request))
    except Exception as exc:  # noqa: BLE001 —— 结果页兜底：BizError 取脱敏文案，其余统一话术
        from app.core.errors import BizError

        if isinstance(exc, BizError):
            return _render_page(False, "连接未完成", exc.message)
        raise
    if result.get("reason"):
        return _render_page(
            False,
            "凭证已保存，但连通验证未通过",
            f"{result['reason']}。可回到 MCP 管理页点击「测试连通」重试。",
        )
    return _render_page(
        True,
        "腾讯文档已连接",
        f"授权成功，已拉取 {result.get('tool_count', 0)} 个可用工具，"
        "回到 M10 Agent 即可在对话中使用。",
    )
