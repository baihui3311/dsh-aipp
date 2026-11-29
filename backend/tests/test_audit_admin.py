"""审计查询/导出用例（迭代 5 / T03 验收 1/2/3，D5-14/D5-15，契约 7.3）。

覆盖：
- 四维筛选组合（操作者/action 精确与前缀组/时间范围/keyword）与 40001 矩阵
- 页码分页边界（total/翻页/越页空集/稳定序 created_at DESC+id DESC）
- detail_json 原文完整返回（>80 字不截断，接口不替前端做摘要）
- CSV 导出：BOM/表头/逗号·引号·换行转义往返/行数/文件名/Content-Type/
  audit.export 审计落库；导出上限边界（=上限通、上限-1 拒，机器化 10000 口径）
- operators 下拉（DISTINCT user_id JOIN sys_user）
- 权限矩阵：demo/r_noperm 直调三接口全 40301

探针行 target 前缀 test.auditprobe:（用例内 finally 删除 + conftest 会话级双保险）；
导出落的 audit.export 审计行同路径清理。
"""
from __future__ import annotations

import csv
import io
import json
import re
from datetime import timedelta
from typing import List

import pytest
from sqlalchemy import text

from app.core.config import settings
from app.core.database import SessionLocal, utcnow

PROBE_PREFIX = "test.auditprobe:"
# 长详情：合法 JSON（CK_al_detail 约束 ISJSON=1），值内含逗号/引号/转义换行/中文，
# >80 字（CSV 逗号·引号转义往返与不截断双验证素材）
LONG_DETAIL = json.dumps(
    {
        "scenario": "test.auditprobe 长详情",
        "text": '含,逗号 含"引号" 含\n转义换行（CSV 转义验证）',
        "padding": "长" * 120,
    },
    ensure_ascii=False,
)

ACTION_MAIN = "test.probe"
ACTION_OTHER = "test.probe.other"


def _insert_audit(db, *, user_id, action: str, target: str,
                  detail: str = "{}", ip: str = "10.9.9.9", created_at=None) -> int:
    created_expr = "SYSUTCDATETIME())" if created_at is None else ":cat)"
    return int(db.execute(
        text(
            "INSERT INTO dbo.audit_log (tenant_id, user_id, action, target, detail_json, "
            "ip, created_at) OUTPUT INSERTED.id "
            "VALUES (1, :uid, :action, :target, :detail, :ip, " + created_expr
        ),
        {"uid": user_id, "action": action, "target": target, "detail": detail,
         "ip": ip, "cat": created_at},
    ).scalar())


@pytest.fixture
def audit_probe():
    """探针行：test.probe×24（21 常规 + 1 匿名 + 2 四天前）+ test.probe.other×3。"""
    db = SessionLocal()
    ids: List[int] = []
    try:
        for i in range(21):
            target = f"{PROBE_PREFIX}a{i:02d}"
            ids.append(_insert_audit(
                db, user_id=1, action=ACTION_MAIN, target=target,
                detail=LONG_DETAIL if i == 0 else f'{{"seq": {i}}}',
            ))
        for i in range(3):
            ids.append(_insert_audit(
                db, user_id=2, action=ACTION_OTHER, target=f"{PROBE_PREFIX}b{i}",
            ))
        # 登录失败式匿名行（user_id NULL → username/name 返回 null）
        ids.append(_insert_audit(
            db, user_id=None, action=ACTION_MAIN, target=f"{PROBE_PREFIX}x-anon",
        ))
        old_at = utcnow() - timedelta(days=4)
        for i in range(2):
            ids.append(_insert_audit(
                db, user_id=1, action=ACTION_MAIN, target=f"{PROBE_PREFIX}old{i}",
                created_at=old_at,
            ))
        db.commit()
        yield {"ids": ids}
    finally:
        db.execute(
            text("DELETE FROM dbo.audit_log WHERE target LIKE N'test.auditprobe:%'")
        )
        db.execute(text("DELETE FROM dbo.audit_log WHERE action = N'audit.export'"))
        db.commit()
        db.close()


def _get_logs(client, headers, **params):
    resp = client.get("/api/v1/audit/logs", headers=headers, params=params)
    assert resp.status_code == 200, f"audit/logs 调用失败：{resp.text}"
    return resp.json()["data"]


class TestAuditFilters:
    """四维筛选组合（操作者/action 精确与前缀组/时间范围/keyword）。"""

    def test_action_exact(self, client, admin_headers, audit_probe):
        data = _get_logs(client, admin_headers, action=ACTION_OTHER, **{"size": 20})
        assert data["total"] == 3
        assert all(item["action"] == ACTION_OTHER for item in data["items"])
        assert all(item["user_id"] == 2 and item["username"] == "demo"
                   for item in data["items"])

    def test_action_prefix_group(self, client, admin_headers, audit_probe):
        data = _get_logs(client, admin_headers, action="test.*")
        assert data["total"] == 27  # 24 test.probe + 3 test.probe.other
        assert all(item["action"].startswith("test.") for item in data["items"])

    def test_user_id_filter(self, client, admin_headers, audit_probe):
        data = _get_logs(client, admin_headers, action="test.*", user_id=2)
        assert data["total"] == 3
        data_admin = _get_logs(client, admin_headers, action=ACTION_MAIN, user_id=1)
        assert data_admin["total"] == 23  # 21 常规 + 2 四天前（匿名行不计）

    def test_keyword_filter(self, client, admin_headers, audit_probe):
        data = _get_logs(client, admin_headers, keyword=f"{PROBE_PREFIX}old")
        assert data["total"] == 2
        one = _get_logs(client, admin_headers, keyword=f"{PROBE_PREFIX}a00")
        assert one["total"] == 1

    def test_time_range_filter(self, client, admin_headers, audit_probe):
        today = utcnow().date()
        # from=昨天 → 四天前 2 行被剔除
        recent = _get_logs(client, admin_headers, action=ACTION_MAIN,
                           **{"from": (today - timedelta(days=1)).isoformat()})
        assert recent["total"] == 22
        # to=2 天前 → 仅四天前 2 行（闭区间到日）
        old_only = _get_logs(client, admin_headers, action=ACTION_MAIN,
                             **{"to": (today - timedelta(days=2)).isoformat()})
        assert old_only["total"] == 2
        assert all("old" in item["target"] for item in old_only["items"])

    def test_anonymous_row_null_user(self, client, admin_headers, audit_probe):
        data = _get_logs(client, admin_headers, keyword=f"{PROBE_PREFIX}x-anon")
        assert data["total"] == 1
        item = data["items"][0]
        assert item["user_id"] is None
        assert item["username"] is None and item["name"] is None

    def test_detail_json_full_text(self, client, admin_headers, audit_probe):
        """detail_json 全量原文不截断（>80 字，摘要为前端展示层行为）。"""
        data = _get_logs(client, admin_headers, keyword=f"{PROBE_PREFIX}a00")
        assert data["total"] == 1
        assert data["items"][0]["detail_json"] == LONG_DETAIL
        assert len(data["items"][0]["detail_json"]) > 80


class TestAuditPagination:
    """页码分页边界与稳定序（created_at DESC, id DESC）。"""

    def test_pagination_boundaries(self, client, admin_headers, audit_probe):
        db = SessionLocal()
        try:
            expected_ids = [int(r) for r in db.execute(
                text(
                    "SELECT id FROM dbo.audit_log WHERE tenant_id = 1 "
                    "AND action = :a ORDER BY created_at DESC, id DESC"
                ),
                {"a": ACTION_MAIN},
            ).scalars().all()]
        finally:
            db.close()
        assert len(expected_ids) == 24

        page1 = _get_logs(client, admin_headers, action=ACTION_MAIN, page=1, size=20)
        assert page1["total"] == 24 and page1["page"] == 1 and page1["size"] == 20
        assert [i["id"] for i in page1["items"]] == expected_ids[:20]

        page2 = _get_logs(client, admin_headers, action=ACTION_MAIN, page=2, size=20)
        assert [i["id"] for i in page2["items"]] == expected_ids[20:24]

        # 越页空集（total 不变）
        page3 = _get_logs(client, admin_headers, action=ACTION_MAIN, page=3, size=20)
        assert page3["total"] == 24 and page3["items"] == []

        # size=50 枚举值可用
        big = _get_logs(client, admin_headers, action=ACTION_MAIN, page=1, size=50)
        assert len(big["items"]) == 24

    @pytest.mark.parametrize("params", [
        {"page": 0},
        {"page": -1},
        {"size": 30},          # size 枚举外
        {"size": 10},
        {"action": "te*st"},   # * 非结尾形式
        {"keyword": "x" * 65},  # keyword 超 64 字
        {"from": "not-a-date"},
        {"to": "2026/08/01"},
    ])
    def test_invalid_params_40001(self, client, admin_headers, audit_probe, params):
        resp = client.get("/api/v1/audit/logs", headers=admin_headers, params=params)
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001


class TestAuditCsvExport:
    """CSV 导出（D5-14）：BOM/表头/转义/行数/文件名/审计落库/上限边界。"""

    def test_csv_format_and_content(self, client, admin_headers, audit_probe):
        resp = client.get("/api/v1/audit/logs/export", headers=admin_headers,
                          params={"action": ACTION_MAIN})
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/csv")
        assert re.search(r'attachment; filename="audit_\d{8}_\d{6}\.csv"',
                         resp.headers["content-disposition"])

        # 字节级 BOM 断言（B-1 回归钉：前端 res.text() 剥 BOM 缺陷由前端修，
        # 后端必须保证线上响应首 3 字节恒为 EF BB BF）
        assert resp.content[:3] == b"\xef\xbb\xbf"  # UTF-8 BOM 字节序列
        body = resp.content.decode("utf-8")
        assert body.startswith("\ufeff")  # UTF-8 BOM（Excel 中文不乱码）
        rows = list(csv.reader(io.StringIO(body[len("\ufeff"):])))
        assert rows[0] == ["id", "created_at", "user_id", "username",
                           "action", "target", "ip", "detail_json"]
        assert len(rows) - 1 == 24  # 表头外行数=筛选命中数

        # 长详情行：逗号/引号/换行转义往返一致（原文完整）
        row_a00 = next(r for r in rows[1:] if r[4 + 1] == f"{PROBE_PREFIX}a00")
        assert row_a00[7] == LONG_DETAIL
        # 匿名行：user_id/username 空串
        row_anon = next(r for r in rows[1:] if r[4 + 1] == f"{PROBE_PREFIX}x-anon")
        assert row_anon[2] == "" and row_anon[3] == ""
        # 常规行 username 回填
        row_a01 = next(r for r in rows[1:] if r[4 + 1] == f"{PROBE_PREFIX}a01")
        assert row_a01[2] == "1" and row_a01[3] == "admin"
        assert re.match(r"^\d{4}-\d{2}-\d{2}T.*Z$", row_a01[1])

        # audit.export 审计落库（filters 摘要 + row_count，无行内容）
        db = SessionLocal()
        try:
            latest = db.execute(
                text("SELECT TOP 1 detail_json, user_id FROM dbo.audit_log "
                     "WHERE action = N'audit.export' ORDER BY id DESC")
            ).first()
            detail = json.loads(latest[0])
            assert detail["row_count"] == 24
            assert detail["filters"] == {"action": ACTION_MAIN}
            assert detail["operator"] == "admin"
            assert int(latest[1]) == 1
        finally:
            db.close()

    def test_export_limit_boundary(self, client, admin_headers, audit_probe, monkeypatch):
        """上限边界机器化（=上限通 / 上限-1 拒；10000 口径同语义，settings 常量注入）。"""
        monkeypatch.setattr(settings, "audit_export_max_rows", 24)
        ok_resp = client.get("/api/v1/audit/logs/export", headers=admin_headers,
                             params={"action": ACTION_MAIN})  # 恰 24 行 = 上限 → 通
        assert ok_resp.status_code == 200

        monkeypatch.setattr(settings, "audit_export_max_rows", 23)
        over = client.get("/api/v1/audit/logs/export", headers=admin_headers,
                          params={"action": ACTION_MAIN})  # 24 行 > 上限 → 拒
        assert over.status_code == 400
        assert over.json()["code"] == 40001
        assert "结果过多" in over.json()["message"]

    def test_export_respects_filters(self, client, admin_headers, audit_probe):
        resp = client.get("/api/v1/audit/logs/export", headers=admin_headers,
                          params={"keyword": f"{PROBE_PREFIX}old"})
        rows = list(csv.reader(io.StringIO(resp.content.decode("utf-8").lstrip("\ufeff"))))
        assert len(rows) - 1 == 2


class TestAuditOperators:
    """operators 下拉（D5-15）。"""

    def test_operators_contains_admin(self, client, admin_headers, audit_probe):
        resp = client.get("/api/v1/audit/operators", headers=admin_headers)
        assert resp.status_code == 200
        items = resp.json()["data"]["items"]
        by_id = {item["user_id"]: item for item in items}
        assert by_id[1] == {"user_id": 1, "username": "admin", "name": "系统管理员"}
        assert by_id[2]["username"] == "demo"
        assert all(item["user_id"] for item in items)  # 无 NULL 行


class TestAuditPermission:
    """权限矩阵（A2①②）：无 audit:read 直调三接口全 40301。"""

    @pytest.mark.parametrize("path", [
        "/api/v1/audit/logs", "/api/v1/audit/operators", "/api/v1/audit/logs/export",
    ])
    def test_demo_forbidden(self, client, demo_headers, path):
        resp = client.get(path, headers=demo_headers)
        assert resp.status_code == 403
        assert resp.json()["code"] == 40301

    @pytest.mark.parametrize("path", [
        "/api/v1/audit/logs", "/api/v1/audit/operators", "/api/v1/audit/logs/export",
    ])
    def test_noperm_forbidden(self, client, noperm_headers, path):
        resp = client.get(path, headers=noperm_headers)
        assert resp.status_code == 403
        assert resp.json()["code"] == 40301
