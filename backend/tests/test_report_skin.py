# -*- coding: utf-8 -*-
"""报告统一皮肤（2026-10-15 第 16 期，P05/P12 右栏数据窗体收敛·方案①）。

覆盖：浅色报告注入（标记/标题覆盖/表格令牌/缺 viewport 兜底/幂等）、深色大屏
豁免（body 内联深背景原样返回）、无 head 残片兜底、create_report html 分支
真实落库带皮肤（md 分支不经皮肤）。
"""

from app.services import report_skin

_LIGHT_REPORT = """<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<title>成本异常报告</title>
<style>h1 { background: linear-gradient(90deg,#157eec,#0d4f97); }</style>
</head>
<body>
<h1>成本异常 TOP10</h1>
<div class="kpi-grid" style="display:grid;grid-template-columns:repeat(2,1fr)">
  <div class="kpi">6,940</div><div class="kpi">353</div><div class="kpi">1,284.6</div>
</div>
<table><thead><tr><th>异常规则</th></tr></thead><tbody><tr><td>完工未结转</td></tr></tbody></table>
</body>
</html>"""

_DARK_BOARD = """<!DOCTYPE html>
<html>
<head><meta charset="utf-8"><title>采购大屏</title></head>
<body style="background:#171717;color:#ececec">
<h1 style="color:#ffffff">采购进度监控</h1>
<table><tr><th>物料</th></tr></table>
</body>
</html>"""


class TestApplySkin:
    def test_light_report_injected_after_head(self):
        out = report_skin.apply_skin(_LIGHT_REPORT)
        assert report_skin.SKIN_MARKER in out
        # 注入点在 <head> 之后、模型自有样式之前（!important 压内联与后置样式）
        assert out.index(report_skin.SKIN_MARKER) < out.index("成本异常报告")
        assert "color: #0d0d0d !important" in out  # 标题近黑（覆盖渐变底）
        assert "background: #f7f7f8 !important" in out  # 表头灰底令牌
        # 缺 viewport 兜底补一枚
        assert 'name="viewport"' in out

    def test_idempotent(self):
        once = report_skin.apply_skin(_LIGHT_REPORT)
        assert report_skin.apply_skin(once) == once

    def test_dark_board_untouched(self):
        assert report_skin.apply_skin(_DARK_BOARD) == _DARK_BOARD

    def test_light_board_keeps_own_viewport(self):
        doc = _LIGHT_REPORT.replace(
            "<title>", '<meta name="viewport" content="width=device-width, initial-scale=1"><title>'
        )
        out = report_skin.apply_skin(doc)
        assert out.count('name="viewport"') == 1

    def test_fragment_without_html_tag(self):
        out = report_skin.apply_skin("<h1>残片</h1><table><tr><th>a</th></tr></table>")
        assert report_skin.SKIN_MARKER in out
        assert out.startswith("<style")

    def test_empty_passthrough(self):
        assert report_skin.apply_skin("") == ""


class TestCreateReportSkin:
    def test_html_branch_applies_skin_md_not(self, monkeypatch):
        """落库前装配点验证：html 分支过 apply_skin，md 分支原样。
        artifact.session_id 有 chat_session FK，共享库上造行再删得不偿失——
        装配点一行代码，桩替换 Artifact/Session 足够。"""
        from app.services import artifact_service

        seen: dict = {}

        def fake_apply(h):
            seen["html"] = h
            return "SKINNED::" + (h or "")

        monkeypatch.setattr(artifact_service.report_skin, "apply_skin", fake_apply)

        class _FakeArtifact:
            id = 424242

            def __init__(self, **kw):
                self.kw = kw

        class _FakeDB:
            def add(self, _o):
                pass

            def commit(self):
                pass

        monkeypatch.setattr(artifact_service, "Artifact", _FakeArtifact)
        out = artifact_service.create_report(
            _FakeDB(), user_id=1, session_id=1, title="t", html=_LIGHT_REPORT,
        )
        assert out == 424242 and seen["html"] == _LIGHT_REPORT
        artifact_service.create_report(
            _FakeDB(), user_id=1, session_id=1, title="t", md="# 纯文档",
        )
        # md 分支未再触发 apply_skin（html 参数为 None，见实现分支）
        assert seen["html"] == _LIGHT_REPORT
