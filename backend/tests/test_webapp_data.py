"""迭代 12（018）：网页数据文件 + 采集任务类型用例。

覆盖：
- render_data_file 纯函数：JSONP 赋值形态 / meta 四键 / ensure_ascii 全转义 /
  '</'→'<\\/'（JSON 合法转义，防破坏外层 <script>）
- webapp 三新端点：/options（本人收窄）/ /latest（版本水位+文件时间戳映射）/
  /files/{name}（全文 200、不存在 40401）；详情 files 摘要
- 采集任务创建/修改校验链：成功回显 collect 字段组 / collect_file 归一化 /
  非法文件名 40001 / 视图缺失 40001 / 他人 webapp 40001 / 无 datasource:read 40301 /
  无视图创建成功（view_id 选填）/ 无 datasource:read 但无视图创建不受限 /
  按数据源创建（datasource_id 选填回显、视图+数据源同选 40001、无权限 40301）/
  chat 混入 collect 字段 422 / collect 混入 chat 字段 422 / kind 不可变 40001
- 采集执行管线（monkeypatch execute_view_query）：success 全链（run 终态 tokens=NULL
  artifact_count=0、webapp_file 落库形态、webapp.updated_at touch、审计
  webapp.data_refresh、二次执行 upsert 单行）；权限退化 error 不触达查询；
  视图缺失 error 不落文件；无视图执行仅 touch 版本水位（不落文件、审计 row_count=0、
  不要求 datasource:read）；按数据源采集（逐视图文件名派生+审计聚合+单视图失败
  容忍+全部失败 error+无权限 error+无启用视图 error）

前置：webapp/datasource/datasource_view 直插（018 弱引用不建 FK，测试自管清理）；
job_task 直插同 test_task_executor 先例；webapp 行按标题标记清理。
"""
from __future__ import annotations

import asyncio
import json

import pytest
from sqlalchemy import text

from app.core.config import settings
from app.core.database import SessionLocal
from app.core.errors import BizCode, BizError
from app.services import task_executor, webapp_service

_TITLE_MARK = "网页数据测试"
_DS_CODE = "test-ds-webappdata"


def scalar(sql: str, **params):
    db = SessionLocal()
    try:
        return db.execute(text(sql), params).scalar()
    finally:
        db.close()


def rows(sql: str, **params) -> list:
    db = SessionLocal()
    try:
        return db.execute(text(sql), params).mappings().all()
    finally:
        db.close()


def _user_id(username: str) -> int:
    return int(scalar("SELECT id FROM dbo.sys_user WHERE username = :u", u=username))


def _make_webapp(username: str, *, title: str = f"{_TITLE_MARK}大屏") -> int:
    db = SessionLocal()
    try:
        result = db.execute(
            text(
                "SET NOCOUNT ON; "
                "INSERT INTO dbo.webapp (tenant_id, title, description, html, "
                "source_agent_code, source_artifact_id, created_by, created_at, updated_at) "
                "VALUES (1, :title, N'', N'<html></html>', N'general-agent', NULL, "
                "(SELECT id FROM dbo.sys_user WHERE username = :u), "
                "SYSUTCDATETIME(), SYSUTCDATETIME()); SELECT SCOPE_IDENTITY();"
            ),
            {"title": title, "u": username},
        )
        webapp_id = int(result.scalar())
        db.commit()
        return webapp_id
    finally:
        db.close()


def _drop_webapp(webapp_id: int) -> None:
    db = SessionLocal()
    try:
        db.execute(text("DELETE FROM dbo.webapp_file WHERE webapp_id = :w"), {"w": webapp_id})
        db.execute(
            text("DELETE FROM dbo.agent_webapp_binding WHERE webapp_id = :w"), {"w": webapp_id}
        )
        db.execute(text("DELETE FROM dbo.webapp WHERE id = :w"), {"w": webapp_id})
        db.execute(
            text("DELETE FROM dbo.audit_log WHERE action = N'webapp.data_refresh' "
                 "AND target = :t"),
            {"t": str(webapp_id)},
        )
        db.commit()
    finally:
        db.close()


def _make_ds_view() -> tuple:
    db = SessionLocal()
    try:
        db.execute(
            text("DELETE v FROM dbo.datasource_view v "
                 "JOIN dbo.datasource d ON d.id = v.datasource_id WHERE d.code = :c"),
            {"c": _DS_CODE},
        )
        db.execute(text("DELETE FROM dbo.datasource WHERE code = :c"), {"c": _DS_CODE})
        ds_id = int(db.execute(
            text(
                "SET NOCOUNT ON; "
                "INSERT INTO dbo.datasource (tenant_id, name, code, type, host, port, "
                "database_name, auth_type, conn_json_encrypted, readonly, status, "
                "created_at, updated_at) "
                "VALUES (1, N'测试采集数据源', :c, N'mssql', N'127.0.0.1', 1433, "
                "N'Master', N'sql', N'test-stub', 1, N'connected', "
                "SYSUTCDATETIME(), SYSUTCDATETIME()); SELECT SCOPE_IDENTITY();"
            ),
            {"c": _DS_CODE},
        ).scalar())
        view_id = int(db.execute(
            text(
                "SET NOCOUNT ON; "
                "INSERT INTO dbo.datasource_view (tenant_id, datasource_id, view_name, "
                "display_name, status, registered_at) "
                "VALUES (1, :ds, N'dbo.vw_test_collect', N'测试采集视图', N'active', "
                "SYSUTCDATETIME()); SELECT SCOPE_IDENTITY();"
            ),
            {"ds": ds_id},
        ).scalar())
        db.commit()
        return ds_id, view_id
    finally:
        db.close()


def _drop_ds_view(ds_id: int) -> None:
    db = SessionLocal()
    try:
        db.execute(text("DELETE FROM dbo.datasource_view WHERE datasource_id = :d"), {"d": ds_id})
        db.execute(text("DELETE FROM dbo.datasource WHERE id = :d"), {"d": ds_id})
        db.commit()
    finally:
        db.close()


def _add_view(ds_id: int, view_name: str, display_name: str) -> int:
    db = SessionLocal()
    try:
        view_id = int(db.execute(
            text(
                "SET NOCOUNT ON; "
                "INSERT INTO dbo.datasource_view (tenant_id, datasource_id, view_name, "
                "display_name, status, registered_at) "
                "VALUES (1, :ds, :vn, :dn, N'active', SYSUTCDATETIME()); "
                "SELECT SCOPE_IDENTITY();"
            ),
            {"ds": ds_id, "vn": view_name, "dn": display_name},
        ).scalar())
        db.commit()
        return view_id
    finally:
        db.close()


def _make_collect_task(owner: int, *, webapp_id: int, view_id: int = None,
                       datasource_id: int = None, collect_file: str = None,
                       name: str = "测试采集任务",
                       schedule_type: str = "interval_hours",
                       schedule_json: dict = None) -> int:
    schedule_json = schedule_json if schedule_json is not None else {"hours": 4}
    db = SessionLocal()
    try:
        result = db.execute(
            text(
                "SET NOCOUNT ON; "
                "INSERT INTO dbo.job_task (tenant_id, name, task_kind, agent_code, "
                "app_entry_id, input_text, webapp_id, view_id, datasource_id, "
                "collect_file, schedule_type, schedule_json, enabled, owner_user_id, "
                "created_at, updated_at) "
                "VALUES (1, :name, N'collect', NULL, NULL, NULL, :wid, :vid, :dsid, "
                ":cfile, :stype, :sjson, 1, :owner, SYSUTCDATETIME(), SYSUTCDATETIME()); "
                "SELECT SCOPE_IDENTITY();"
            ),
            {"name": name, "wid": webapp_id, "vid": view_id, "dsid": datasource_id,
             "cfile": collect_file, "stype": schedule_type,
             "sjson": json.dumps(schedule_json, ensure_ascii=False), "owner": owner},
        )
        task_id = int(result.scalar())
        db.commit()
        return task_id
    finally:
        db.close()


def _drop_task(task_id: int) -> None:
    db = SessionLocal()
    try:
        # 采集留痕会话（精确 id 清理，先于 task_run 删除取 id）
        sids = [
            int(r) for r in db.execute(
                text("SELECT session_id FROM dbo.task_run "
                     "WHERE job_task_id = :tid AND session_id IS NOT NULL"),
                {"tid": task_id}).scalars()
        ]
        for sid in sids:
            db.execute(text("DELETE FROM dbo.chat_message WHERE session_id = :s"), {"s": sid})
            db.execute(text("DELETE FROM dbo.chat_session WHERE id = :s"), {"s": sid})
        db.execute(text("DELETE FROM dbo.task_run WHERE job_task_id = :tid"), {"tid": task_id})
        db.execute(text("DELETE FROM dbo.job_task WHERE id = :tid"), {"tid": task_id})
        db.execute(
            text("DELETE FROM dbo.audit_log WHERE target = :t"), {"t": f"task:{task_id}"}
        )
        db.commit()
    finally:
        db.close()


def _session_texts(session_id: int) -> list:
    return [
        (r["role"], r["text"]) for r in rows(
            "SELECT role, JSON_VALUE(content_json, '$.text') AS text "
            "FROM dbo.chat_message WHERE session_id = :s ORDER BY seq", s=session_id)
    ]


def _latest_run(task_id: int) -> dict:
    return rows(
        "SELECT TOP 1 * FROM dbo.task_run WHERE job_task_id = :tid ORDER BY id DESC",
        tid=task_id)[0]


def _webapp_file_row(webapp_id: int, name: str = "data.js") -> dict:
    return rows(
        "SELECT * FROM dbo.webapp_file WHERE webapp_id = :w AND name = :n",
        w=webapp_id, n=name)[0]


@pytest.fixture
def collect_env(taskds_token):
    """webapp（归属 test.taskds）+ 数据源/视图直插；teardown 全清（含采集审计行）。"""
    webapp_id = _make_webapp("test.taskds")
    ds_id, view_id = _make_ds_view()
    yield {
        "owner": _user_id("test.taskds"),
        "webapp_id": webapp_id,
        "ds_id": ds_id,
        "view_id": view_id,
    }
    _drop_webapp(webapp_id)
    _drop_ds_view(ds_id)


# ---------------------------------------------------------------------------
# 1. render_data_file 纯函数（三方契约形态）
# ---------------------------------------------------------------------------

def test_render_data_file_shape_and_escape():
    """JSONP 赋值形态 + meta 四键 + ensure_ascii 全转义 + '</' 改 '<\\/'。"""
    content = webapp_service.render_data_file(
        "data.js",
        view_name="dbo.vw_test_collect",
        columns=[{"name": "收料单号"}],
        rows=[["PO-001"], ["<b>中文</b>"], ["</script>alert(1)"]],
        truncated=True,
        updated_at="2026-09-10T08:00:00Z",
    )
    lines = content.splitlines()
    assert lines[0] == "window.M10_DATA_FILES = window.M10_DATA_FILES || {};"
    assert lines[1].startswith('window.M10_DATA_FILES["data.js"] = ')

    payload = json.loads(lines[1].split(" = ", 1)[1].rstrip(";"))
    assert payload["meta"] == {
        "updatedAt": "2026-09-10T08:00:00Z",
        "view": "dbo.vw_test_collect",
        "truncated": True,
    }
    assert payload["columns"] == [{"name": "收料单号"}]
    assert payload["row_count"] == 3

    # ensure_ascii：JSON 文本内无原生中文/高位字符（GBK 链路与编码漂移免疫）
    assert "中文" not in content
    assert "\\u4e2d\\u6587" in content
    # '</' 全部改写为 '<\/'（合法 JSON 转义），外层 <script> 不可被内容闭合
    assert "</" not in content
    assert "<\\/script>" in content


# ---------------------------------------------------------------------------
# 2. webapp 三新端点（options / latest / files/{name}）
# ---------------------------------------------------------------------------

def test_webapp_latest_files_and_options(client, admin_headers, demo_headers):
    """latest=版本水位+文件时间戳映射；files 全文 200/40401；options 本人收窄。"""
    webapp_id = _make_webapp("admin")
    db = SessionLocal()
    try:
        webapp_service.upsert_webapp_file(
            db, webapp_id, "data.js",
            "window.M10_DATA_FILES = window.M10_DATA_FILES || {};\n"
            'window.M10_DATA_FILES["data.js"] = {"meta": {}};\n',
        )
        db.commit()
    finally:
        db.close()
    try:
        latest = client.get(f"/api/v1/webapps/{webapp_id}/latest", headers=admin_headers)
        assert latest.status_code == 200
        data = latest.json()["data"]
        assert data["id"] == webapp_id
        assert data["updated_at"]
        assert list(data["files"].keys()) == ["data.js"]
        assert data["files"]["data.js"]

        detail = client.get(f"/api/v1/webapps/{webapp_id}", headers=admin_headers)
        assert detail.status_code == 200
        assert detail.json()["data"]["files"] == [
            {"name": "data.js", "kind": "data",
             "updated_at": data["files"]["data.js"]}
        ]

        file_resp = client.get(
            f"/api/v1/webapps/{webapp_id}/files/data.js", headers=admin_headers)
        assert file_resp.status_code == 200
        assert file_resp.json()["data"]["content"].startswith("window.M10_DATA_FILES")
        assert file_resp.json()["data"]["kind"] == "data"

        missing = client.get(
            f"/api/v1/webapps/{webapp_id}/files/nope.js", headers=admin_headers)
        assert missing.status_code == 404
        assert missing.json()["code"] == 40401

        gone = client.get("/api/v1/webapps/99999999/latest", headers=admin_headers)
        assert gone.status_code == 404
        assert gone.json()["code"] == 40401

        # options 本人收窄：admin 只见自己的；demo（无 webapp）空列表
        mine = client.get("/api/v1/webapps/options", headers=admin_headers)
        assert mine.status_code == 200
        assert any(item["id"] == webapp_id for item in mine.json()["data"]["items"])
        others = client.get("/api/v1/webapps/options", headers=demo_headers)
        assert others.status_code == 200
        assert all(item["id"] != webapp_id for item in others.json()["data"]["items"])
    finally:
        _drop_webapp(webapp_id)


# ---------------------------------------------------------------------------
# 3. 采集任务创建/修改校验链（POST/PUT /tasks kind=collect）
# ---------------------------------------------------------------------------

def _collect_payload(env: dict, **overrides) -> dict:
    base = {
        "name": "测试采集任务",
        "kind": "collect",
        "webapp_id": env["webapp_id"],
        "view_id": env["view_id"],
        "schedule_type": "interval_hours",
        "schedule_json": {"hours": 4},
        "enabled": True,
    }
    base.update(overrides)
    return base


def test_collect_task_create_success_and_normalize(client, taskds_headers, collect_env):
    """collect 创建回显字段组（agent_code/input_text 置空）+ collect_file 归一化。"""
    resp = client.post(
        "/api/v1/tasks", json=_collect_payload(collect_env), headers=taskds_headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["kind"] == "collect"
    assert data["webapp_id"] == collect_env["webapp_id"]
    assert data["view_id"] == collect_env["view_id"]
    assert data["collect_file"] == "data.js"          # 留空 → 默认
    assert data["agent_code"] is None and data["app_entry_id"] is None
    assert data["next_run_at"]
    _drop_task(data["id"])

    resp2 = client.post(
        "/api/v1/tasks",
        json=_collect_payload(collect_env, collect_file="PO.JS", name="测试采集任务二"),
        headers=taskds_headers,
    )
    assert resp2.status_code == 200, resp2.text
    data2 = resp2.json()["data"]
    assert data2["collect_file"] == "po.js"           # 大写 → 归一小写
    _drop_task(data2["id"])


def test_collect_task_update_respec_targets(client, taskds_headers, collect_env):
    """collect 全量改：换视图/文件名重走校验链并归一化。"""
    created = client.post(
        "/api/v1/tasks", json=_collect_payload(collect_env), headers=taskds_headers
    ).json()["data"]
    try:
        updated = client.put(
            f"/api/v1/tasks/{created['id']}",
            json=_collect_payload(collect_env, collect_file="Sales2.JS"),
            headers=taskds_headers,
        )
        assert updated.status_code == 200, updated.text
        assert updated.json()["data"]["collect_file"] == "sales2.js"
    finally:
        _drop_task(created["id"])


def test_collect_task_create_no_perm_40301(client, taskmgr_headers):
    """task:manage 无 datasource:read → 403 PERMISSION_DENIED（数据授权链；
    webapp 须为本人发布，否则先撞归属 400，故本用例自建 taskmgr 归属 webapp）。"""
    webapp_id = _make_webapp("test.taskmgr", title=f"{_TITLE_MARK}无权限")
    ds_id, view_id = _make_ds_view()
    try:
        resp = client.post(
            "/api/v1/tasks",
            json=_collect_payload({"webapp_id": webapp_id, "view_id": view_id}),
            headers=taskmgr_headers,
        )
        assert resp.status_code == 403
        assert resp.json()["code"] == 40301
        assert "未开通数据查询权限" in resp.json()["message"]
    finally:
        _drop_webapp(webapp_id)
        _drop_ds_view(ds_id)


def test_collect_task_other_user_webapp_40001(client, taskds_headers):
    """他人（admin）发布的 webapp → 40001（created_by 收窄防内容污染面）。"""
    other_webapp = _make_webapp("admin", title=f"{_TITLE_MARK}他人")
    ds_id, view_id = _make_ds_view()
    try:
        resp = client.post(
            "/api/v1/tasks",
            json=_collect_payload({"webapp_id": other_webapp, "view_id": view_id}),
            headers=taskds_headers,
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001
        assert "网页小程序不存在或不属于当前用户" in resp.json()["message"]
    finally:
        _drop_webapp(other_webapp)
        _drop_ds_view(ds_id)


def test_collect_task_view_missing_40001(client, taskds_headers, collect_env):
    """视图不存在 / 未启用 → 40001。"""
    resp = client.post(
        "/api/v1/tasks",
        json=_collect_payload(collect_env, view_id=99999999),
        headers=taskds_headers,
    )
    assert resp.status_code == 400
    assert resp.json()["code"] == 40001
    assert "数据源视图不存在或未启用" in resp.json()["message"]

    db = SessionLocal()
    try:
        db.execute(
            text("UPDATE dbo.datasource_view SET status = N'unregistered' WHERE id = :v"),
            {"v": collect_env["view_id"]},
        )
        db.commit()
    finally:
        db.close()
    resp2 = client.post(
        "/api/v1/tasks", json=_collect_payload(collect_env), headers=taskds_headers)
    assert resp2.status_code == 400
    assert resp2.json()["code"] == 40001


def test_collect_task_no_view_success_and_optional_perm(client, taskds_headers,
                                                        taskmgr_headers, collect_env):
    """view_id 选填：不选创建/改回 None 均 200；无 datasource:read 账号
    （test.taskmgr，webapp 本人发布）不选视图创建不受数据查询权限约束。"""
    resp = client.post(
        "/api/v1/tasks",
        json=_collect_payload(collect_env, view_id=None, name="测试采集任务无视图"),
        headers=taskds_headers,
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["view_id"] is None
    assert data["collect_file"] == "data.js"
    assert data["next_run_at"]
    _drop_task(data["id"])

    # 带视图创建 → 改回无视图（视图变选填的双向切换）
    created = client.post(
        "/api/v1/tasks", json=_collect_payload(collect_env), headers=taskds_headers
    ).json()["data"]
    try:
        updated = client.put(
            f"/api/v1/tasks/{created['id']}",
            json=_collect_payload(collect_env, view_id=None),
            headers=taskds_headers,
        )
        assert updated.status_code == 200, updated.text
        assert updated.json()["data"]["view_id"] is None
    finally:
        _drop_task(created["id"])

    # 无 datasource:read 账号 + 无视图 → 不走数据查询权限闸
    webapp_id = _make_webapp("test.taskmgr", title=f"{_TITLE_MARK}无权限免视图")
    try:
        resp3 = client.post(
            "/api/v1/tasks",
            json=_collect_payload(
                {"webapp_id": webapp_id, "view_id": None}, name="测试采集任务免权限"),
            headers=taskmgr_headers,
        )
        assert resp3.status_code == 200, resp3.text
        assert resp3.json()["data"]["view_id"] is None
        _drop_task(resp3.json()["data"]["id"])
    finally:
        _drop_webapp(webapp_id)


def test_collect_task_datasource_mode_api(client, taskds_headers, taskmgr_headers,
                                          collect_env):
    """datasource_id 选填二选一（041）：仅选数据源创建回显（view_id=None）；
    视图+数据源同选 40001；数据源模式改回视图模式 datasource_id 清空；无权限账号
    （test.taskmgr 无 datasource:read/无 021 授权）选数据源 40301。"""
    resp = client.post(
        "/api/v1/tasks",
        json=_collect_payload(
            collect_env, view_id=None, datasource_id=collect_env["ds_id"],
            name="测试采集任务按数据源"),
        headers=taskds_headers,
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["view_id"] is None
    assert data["datasource_id"] == collect_env["ds_id"]
    assert data["collect_file"] == "data.js"
    assert data["next_run_at"]
    _drop_task(data["id"])

    # 视图+数据源同选 → 40001（二选一互斥）
    resp2 = client.post(
        "/api/v1/tasks",
        json=_collect_payload(
            collect_env, datasource_id=collect_env["ds_id"], name="测试采集任务冲突"),
        headers=taskds_headers,
    )
    assert resp2.status_code == 400
    assert resp2.json()["code"] == 40001
    assert "二选一" in resp2.json()["message"]

    # 数据源模式 → 改回视图模式：datasource_id 清空、view_id 回填
    created = client.post(
        "/api/v1/tasks",
        json=_collect_payload(
            collect_env, view_id=None, datasource_id=collect_env["ds_id"]),
        headers=taskds_headers,
    ).json()["data"]
    try:
        updated = client.put(
            f"/api/v1/tasks/{created['id']}",
            json=_collect_payload(collect_env, datasource_id=None),
            headers=taskds_headers,
        )
        assert updated.status_code == 200, updated.text
        out = updated.json()["data"]
        assert out["view_id"] == collect_env["view_id"]
        assert out["datasource_id"] is None
    finally:
        _drop_task(created["id"])

    # 无 datasource:read 且无授权 → 选数据源 40301（与「无视图创建不受限」对照）
    webapp_id = _make_webapp("test.taskmgr", title=f"{_TITLE_MARK}数据源模式无权限")
    try:
        resp3 = client.post(
            "/api/v1/tasks",
            json=_collect_payload(
                {"webapp_id": webapp_id, "view_id": None}, view_id=None,
                datasource_id=collect_env["ds_id"], name="测试采集任务源无权限"),
            headers=taskmgr_headers,
        )
        assert resp3.status_code == 403
        assert resp3.json()["code"] == 40301
    finally:
        _drop_webapp(webapp_id)


def test_collect_task_bad_file_40001(client, taskds_headers, collect_env):
    """collect_file 不过白名单（路径分隔符/非 .js 后缀）→ 40001。"""
    for bad in ("A/b.js", "data", "..\\evil.js"):
        resp = client.post(
            "/api/v1/tasks",
            json=_collect_payload(collect_env, collect_file=bad),
            headers=taskds_headers,
        )
        assert resp.status_code == 400, f"{bad} 应 400"
        assert resp.json()["code"] == 40001


def test_cross_kind_fields_rejected_by_schema(client, taskds_headers):
    """schema 交叉校验：chat 带 webapp_id / collect 带 input_text、app_entry_id →
    40001（pydantic 统一映射约定，非 422）。"""
    chat_mixed = {
        "name": "测试对话任务", "kind": "chat", "app_entry_id": 1, "input_text": "x",
        "webapp_id": 1, "schedule_type": "daily", "schedule_json": {"time": "08:00"},
    }
    resp = client.post("/api/v1/tasks", json=chat_mixed, headers=taskds_headers)
    assert resp.status_code == 400
    assert resp.json()["code"] == 40001

    collect_mixed = {
        "name": "测试采集任务", "kind": "collect", "webapp_id": 1, "view_id": 1,
        "input_text": "x", "schedule_type": "daily", "schedule_json": {"time": "08:00"},
    }
    resp2 = client.post("/api/v1/tasks", json=collect_mixed, headers=taskds_headers)
    assert resp2.status_code == 400
    assert resp2.json()["code"] == 40001


def test_task_kind_immutable_40001(client, taskds_headers, collect_env):
    """跨类型改名 → 40001「任务类型不可修改，请新建对应类型任务」。"""
    created = client.post(
        "/api/v1/tasks", json=_collect_payload(collect_env), headers=taskds_headers
    ).json()["data"]
    try:
        resp = client.put(
            f"/api/v1/tasks/{created['id']}",
            json={
                "name": "改名对话任务", "kind": "chat", "app_entry_id": 1,
                "input_text": "x", "schedule_type": "daily",
                "schedule_json": {"time": "08:00"},
            },
            headers=taskds_headers,
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001
        assert "任务类型不可修改" in resp.json()["message"]
    finally:
        _drop_task(created["id"])


# ---------------------------------------------------------------------------
# 4. 采集执行管线（monkeypatch execute_view_query，不触真实数据源）
# ---------------------------------------------------------------------------

def _backdate_webapp(webapp_id: int) -> None:
    """updated_at 显式回拨一天，使 touch 断言不受毫秒分辨率影响。"""
    db = SessionLocal()
    try:
        db.execute(
            text("UPDATE dbo.webapp SET updated_at = DATEADD(DAY, -1, SYSUTCDATETIME()) "
                 "WHERE id = :w"),
            {"w": webapp_id},
        )
        db.commit()
    finally:
        db.close()


def test_collect_execute_success_upsert_and_audit(collect_env, monkeypatch):
    """schedule 触发采集全链：run success（tokens=NULL/artifact_count=0）→
    webapp_file 落库（JSONP 形态）→ webapp.updated_at touch → 审计 webapp.data_refresh
    → 二次执行 upsert 单行。"""
    calls = []

    async def fake_view_query(db, ds_id, view_id, *, limit, for_tool):
        calls.append({"ds": ds_id, "view": view_id, "limit": limit, "for_tool": for_tool})
        return {
            "columns": [{"name": "收料单号"}],
            "rows": [["PO-001"], ["<b>中文</b>"]],
            "row_count": 2,
            "truncated": False,
        }

    monkeypatch.setattr(task_executor, "execute_view_query", fake_view_query)
    _backdate_webapp(collect_env["webapp_id"])
    task_id = _make_collect_task(
        collect_env["owner"], webapp_id=collect_env["webapp_id"],
        view_id=collect_env["view_id"])
    try:
        result = asyncio.run(task_executor.execute_task(task_id, "schedule"))
        assert result["status"] == "success"

        run = _latest_run(task_id)
        assert run["status"] == "success" and run["trigger"] == "schedule"
        assert run["tokens_in"] is None and run["tokens_out"] is None
        assert run["artifact_count"] == 0
        assert run["session_id"] is not None
        assert run["latency_ms"] is not None and run["finished_at"] is not None

        # 留痕会话（2026-09-23）：source=task + user 指令 + assistant 数据更新报告
        assert scalar(
            "SELECT source FROM dbo.chat_session WHERE id = :s",
            s=run["session_id"]) == "task"
        texts = _session_texts(run["session_id"])
        assert [r for r, _ in texts] == ["user", "assistant"]
        assert "【定时采集】" in texts[0][1] and "指定视图" in texts[0][1]
        assert "数据更新报告" in texts[1][1] and "更新时间" in texts[1][1]
        assert "更新内容" in texts[1][1] and "data.js" in texts[1][1]
        assert "来源视图" in texts[1][1] and "2 行" in texts[1][1]

        # 公共核心以预览同上限收口（top_n=min(limit, ds_preview_max_rows) 的入参侧）
        assert calls == [{
            "ds": collect_env["ds_id"], "view": collect_env["view_id"],
            "limit": settings.ds_preview_max_rows, "for_tool": True,
        }]

        file_row = _webapp_file_row(collect_env["webapp_id"])
        assert file_row["kind"] == "data"
        assert file_row["content"].startswith(
            "window.M10_DATA_FILES = window.M10_DATA_FILES || {};\n"
            'window.M10_DATA_FILES["data.js"] = ')
        assert "PO-001" in file_row["content"]
        assert "\\u4e2d\\u6587" in file_row["content"]      # ensure_ascii 落库形态

        # touch：webapp.updated_at 由回拨点前进（版本水位升格）
        webapp_ts = scalar("SELECT updated_at FROM dbo.webapp WHERE id = :w",
                           w=collect_env["webapp_id"])
        assert webapp_ts is not None and webapp_ts > run["started_at"]

        assert int(scalar(
            "SELECT COUNT(*) FROM dbo.audit_log "
            "WHERE action = N'webapp.data_refresh' AND target = :t",
            t=str(collect_env["webapp_id"]))) == 1

        # 二次执行：upsert 同名单行 + updated_at 前进
        file_ts1 = file_row["updated_at"]
        result2 = asyncio.run(task_executor.execute_task(task_id, "schedule"))
        assert result2["status"] == "success"
        file_ts2 = _webapp_file_row(collect_env["webapp_id"])["updated_at"]
        assert int(scalar(
            "SELECT COUNT(*) FROM dbo.webapp_file WHERE webapp_id = :w",
            w=collect_env["webapp_id"])) == 1
        assert file_ts2 >= file_ts1
        assert int(scalar(
            "SELECT COUNT(*) FROM dbo.task_run WHERE job_task_id = :tid "
            "AND status = N'success'", tid=task_id)) == 2
    finally:
        _drop_task(task_id)


def test_collect_execute_permission_revoked(collect_env, monkeypatch):
    """owner 实时无 datasource:read（test.taskmgr）→ error run + 不触达查询 + 不落文件。"""

    async def forbidden_view_query(*args, **kwargs):
        raise AssertionError("无权限不应触达视图查询")

    monkeypatch.setattr(task_executor, "execute_view_query", forbidden_view_query)
    task_id = _make_collect_task(
        _user_id("test.taskmgr"),
        webapp_id=collect_env["webapp_id"], view_id=collect_env["view_id"])
    try:
        result = asyncio.run(task_executor.execute_task(task_id, "schedule"))
        assert result["status"] == "error"
        run = _latest_run(task_id)
        assert "未开通数据查询权限" in run["error_summary"]
        assert run["artifact_count"] is None
        assert run["tokens_in"] is None and run["tokens_out"] is None
        assert int(scalar(
            "SELECT COUNT(*) FROM dbo.webapp_file WHERE webapp_id = :w",
            w=collect_env["webapp_id"])) == 0
    finally:
        _drop_task(task_id)


def test_collect_execute_view_missing(collect_env, monkeypatch):
    """视图被物理删除（018 弱引用悬挂）→ error run 404 语义 + 不落文件不审计。"""

    async def forbidden_view_query(*args, **kwargs):
        raise AssertionError("视图缺失不应触达视图查询")

    monkeypatch.setattr(task_executor, "execute_view_query", forbidden_view_query)
    db = SessionLocal()
    try:
        db.execute(text("DELETE FROM dbo.datasource_view WHERE id = :v"),
                   {"v": collect_env["view_id"]})
        db.commit()
    finally:
        db.close()
    task_id = _make_collect_task(
        collect_env["owner"],
        webapp_id=collect_env["webapp_id"], view_id=collect_env["view_id"])
    try:
        result = asyncio.run(task_executor.execute_task(task_id, "schedule"))
        assert result["status"] == "error"
        run = _latest_run(task_id)
        assert "数据源视图不存在或未启用" in run["error_summary"]
        assert int(scalar(
            "SELECT COUNT(*) FROM dbo.webapp_file WHERE webapp_id = :w",
            w=collect_env["webapp_id"])) == 0
        assert int(scalar(
            "SELECT COUNT(*) FROM dbo.audit_log WHERE action = N'webapp.data_refresh' "
            "AND target = :t", t=str(collect_env["webapp_id"]))) == 0
    finally:
        _drop_task(task_id)


def test_collect_execute_no_view_touch_only(collect_env, monkeypatch):
    """无视图采集执行：仅 touch 版本水位（不触达查询、不落文件、审计 row_count=0），
    owner 无 datasource:read 也不受权限闸约束。"""

    async def forbidden_view_query(*args, **kwargs):
        raise AssertionError("无视图任务不应触达视图查询")

    monkeypatch.setattr(task_executor, "execute_view_query", forbidden_view_query)
    _backdate_webapp(collect_env["webapp_id"])
    task_id = _make_collect_task(collect_env["owner"], webapp_id=collect_env["webapp_id"],
                                 view_id=None)
    try:
        result = asyncio.run(task_executor.execute_task(task_id, "schedule"))
        assert result["status"] == "success"

        run = _latest_run(task_id)
        assert run["status"] == "success" and run["trigger"] == "schedule"
        assert run["artifact_count"] == 0
        assert run["tokens_in"] is None and run["tokens_out"] is None
        assert run["session_id"] is not None
        assert run["latency_ms"] is not None and run["finished_at"] is not None

        # touch-only 亦留痕：assistant 报告「更新内容：无」
        texts = _session_texts(run["session_id"])
        assert "仅刷新小程序版本水位" in texts[0][1]
        assert "数据更新报告" in texts[1][1] and "更新内容：无" in texts[1][1]

        # 不落任何数据文件
        assert int(scalar(
            "SELECT COUNT(*) FROM dbo.webapp_file WHERE webapp_id = :w",
            w=collect_env["webapp_id"])) == 0

        # touch：webapp.updated_at 由回拨点前进
        webapp_ts = scalar("SELECT updated_at FROM dbo.webapp WHERE id = :w",
                           w=collect_env["webapp_id"])
        assert webapp_ts is not None and webapp_ts > run["started_at"]

        # 审计仍写 webapp.data_refresh，detail 标记无视图（row_count=0/file=None）
        audit_rows = rows(
            "SELECT detail_json FROM dbo.audit_log WHERE action = N'webapp.data_refresh' "
            "AND target = :t", t=str(collect_env["webapp_id"]))
        assert len(audit_rows) == 1
        detail = json.loads(audit_rows[0]["detail_json"]) if isinstance(
            audit_rows[0]["detail_json"], str) else audit_rows[0]["detail_json"]
        assert detail["row_count"] == 0
        assert detail["file"] is None and detail["view"] is None
    finally:
        _drop_task(task_id)


def test_collect_execute_no_view_owner_without_read_perm(collect_env, monkeypatch):
    """无视图执行不要求 datasource:read：test.taskmgr（无该权限）仍 success。"""

    async def forbidden_view_query(*args, **kwargs):
        raise AssertionError("无视图任务不应触达视图查询")

    monkeypatch.setattr(task_executor, "execute_view_query", forbidden_view_query)
    webapp_id = _make_webapp("test.taskmgr", title=f"{_TITLE_MARK}免权限执行")
    task_id = _make_collect_task(
        _user_id("test.taskmgr"), webapp_id=webapp_id, view_id=None)
    try:
        result = asyncio.run(task_executor.execute_task(task_id, "schedule"))
        assert result["status"] == "success"
        run = _latest_run(task_id)
        assert run["status"] == "success"
        assert int(scalar(
            "SELECT COUNT(*) FROM dbo.webapp_file WHERE webapp_id = :w",
            w=webapp_id)) == 0
    finally:
        _drop_task(task_id)
        _drop_webapp(webapp_id)


def test_collect_execute_datasource_mode(collect_env, monkeypatch):
    """按数据源采集全链（041）：逐视图查询→文件名按视图名派生落库（同名末段
    去重 _2 后缀）→ 审计聚合（mode=datasource/views 明细/row_count 合计）→
    run success。"""
    view2_id = _add_view(collect_env["ds_id"], "dbo2.vw_test_collect", "同名末段视图")
    calls = []

    async def fake_view_query(db, ds_id, vid, **kwargs):
        calls.append({"ds": ds_id, "view": vid})
        return {
            "columns": [{"name": "指标"}],
            "rows": [["V1"], ["V1-2"]] if vid == collect_env["view_id"] else [["V2"]],
            "row_count": 2 if vid == collect_env["view_id"] else 1,
            "truncated": False,
        }

    monkeypatch.setattr(task_executor, "execute_view_query", fake_view_query)
    _backdate_webapp(collect_env["webapp_id"])
    task_id = _make_collect_task(
        collect_env["owner"], webapp_id=collect_env["webapp_id"],
        view_id=None, datasource_id=collect_env["ds_id"])
    try:
        result = asyncio.run(task_executor.execute_task(task_id, "schedule"))
        assert result["status"] == "success"

        run = _latest_run(task_id)
        assert run["status"] == "success" and run["artifact_count"] == 0
        assert run["tokens_in"] is None and run["tokens_out"] is None
        # 视图按 id 升序逐个查询（公共核心入参同定点采集）
        assert calls == [
            {"ds": collect_env["ds_id"], "view": collect_env["view_id"]},
            {"ds": collect_env["ds_id"], "view": view2_id},
        ]

        # 文件名派生：dbo.vw_test_collect→vw_test_collect.js；dbo2 同末段→_2 去重
        file_names = {r["name"] for r in rows(
            "SELECT name FROM dbo.webapp_file WHERE webapp_id = :w",
            w=collect_env["webapp_id"])}
        assert file_names == {"vw_test_collect.js", "vw_test_collect_2.js"}
        row1 = _webapp_file_row(collect_env["webapp_id"], "vw_test_collect.js")
        assert "V1-2" in row1["content"]
        row2 = _webapp_file_row(collect_env["webapp_id"], "vw_test_collect_2.js")
        assert "V2" in row2["content"]

        # touch + 审计聚合明细
        webapp_ts = scalar("SELECT updated_at FROM dbo.webapp WHERE id = :w",
                           w=collect_env["webapp_id"])
        assert webapp_ts is not None and webapp_ts > run["started_at"]
        audit_rows = rows(
            "SELECT detail_json FROM dbo.audit_log WHERE action = N'webapp.data_refresh' "
            "AND target = :t", t=str(collect_env["webapp_id"]))
        assert len(audit_rows) == 1
        detail = json.loads(audit_rows[0]["detail_json"]) if isinstance(
            audit_rows[0]["detail_json"], str) else audit_rows[0]["detail_json"]
        assert detail["mode"] == "datasource"
        assert detail["row_count"] == 3
        assert detail["truncated"] is False
        assert len(detail["views"]) == 2
        assert {v["file"] for v in detail["views"]} == file_names
        assert detail["failed"] == []
    finally:
        _drop_task(task_id)


def test_collect_execute_datasource_partial_failure(collect_env, monkeypatch):
    """按数据源采集单视图失败容忍：第二视图查询 BizError → run 仍 success、
    成功视图照常落库、审计 failed 明细带错误、row_count=成功合计。"""
    view2_id = _add_view(collect_env["ds_id"], "dbo.vw_collect_fail", "失败视图")

    async def fake_view_query(db, ds_id, vid, **kwargs):
        if vid == view2_id:
            raise BizError(BizCode.PREVIEW_TIMEOUT, "查询超过 15 秒已自动中止", 504)
        return {"columns": [{"name": "指标"}], "rows": [["OK"]],
                "row_count": 1, "truncated": False}

    monkeypatch.setattr(task_executor, "execute_view_query", fake_view_query)
    task_id = _make_collect_task(
        collect_env["owner"], webapp_id=collect_env["webapp_id"],
        view_id=None, datasource_id=collect_env["ds_id"])
    try:
        result = asyncio.run(task_executor.execute_task(task_id, "schedule"))
        assert result["status"] == "success"
        assert int(scalar(
            "SELECT COUNT(*) FROM dbo.webapp_file WHERE webapp_id = :w",
            w=collect_env["webapp_id"])) == 1
        audit_rows = rows(
            "SELECT detail_json FROM dbo.audit_log WHERE action = N'webapp.data_refresh' "
            "AND target = :t", t=str(collect_env["webapp_id"]))
        detail = json.loads(audit_rows[0]["detail_json"]) if isinstance(
            audit_rows[0]["detail_json"], str) else audit_rows[0]["detail_json"]
        assert detail["row_count"] == 1
        assert len(detail["views"]) == 1
        assert len(detail["failed"]) == 1
        assert detail["failed"][0]["view"] == "dbo.vw_collect_fail"
        assert "15 秒" in detail["failed"][0]["error"]

        # 留痕报告：成功视图入「更新内容」、失败视图单列（数据更新报告，2026-09-23）
        run = _latest_run(task_id)
        assert run["session_id"] is not None
        texts = _session_texts(run["session_id"])
        assert "数据更新报告" in texts[1][1] and "更新内容：1 个数据文件" in texts[1][1]
        assert "失败视图：1 个" in texts[1][1]
        assert "dbo.vw_collect_fail" in texts[1][1] and "15 秒" in texts[1][1]
    finally:
        _drop_task(task_id)


def test_collect_execute_datasource_all_failed(collect_env, monkeypatch):
    """按数据源采集全部视图失败 → run error（error_summary=首个错误）、不落文件。"""

    async def failing_view_query(db, ds_id, vid, **kwargs):
        raise BizError(BizCode.INTERNAL_ERROR, "查询失败", 500)

    monkeypatch.setattr(task_executor, "execute_view_query", failing_view_query)
    task_id = _make_collect_task(
        collect_env["owner"], webapp_id=collect_env["webapp_id"],
        view_id=None, datasource_id=collect_env["ds_id"])
    try:
        result = asyncio.run(task_executor.execute_task(task_id, "schedule"))
        assert result["status"] == "error"
        run = _latest_run(task_id)
        assert "查询失败" in run["error_summary"]
        assert int(scalar(
            "SELECT COUNT(*) FROM dbo.webapp_file WHERE webapp_id = :w",
            w=collect_env["webapp_id"])) == 0
    finally:
        _drop_task(task_id)


def test_collect_execute_datasource_no_perm(collect_env, monkeypatch):
    """按数据源采集权限二次复核：test.taskmgr 无 datasource:read/无授权 →
    error run + 不触达查询 + 不落文件。"""

    async def forbidden_view_query(*args, **kwargs):
        raise AssertionError("无权限不应触达视图查询")

    monkeypatch.setattr(task_executor, "execute_view_query", forbidden_view_query)
    task_id = _make_collect_task(
        _user_id("test.taskmgr"), webapp_id=collect_env["webapp_id"],
        view_id=None, datasource_id=collect_env["ds_id"])
    try:
        result = asyncio.run(task_executor.execute_task(task_id, "schedule"))
        assert result["status"] == "error"
        run = _latest_run(task_id)
        assert "未开通数据查询权限" in run["error_summary"]
        assert int(scalar(
            "SELECT COUNT(*) FROM dbo.webapp_file WHERE webapp_id = :w",
            w=collect_env["webapp_id"])) == 0
    finally:
        _drop_task(task_id)


def test_collect_execute_datasource_no_active_views(collect_env, monkeypatch):
    """数据源无启用视图 → error run「数据源暂无已启用视图」+ 不落文件。"""

    async def forbidden_view_query(*args, **kwargs):
        raise AssertionError("无启用视图不应触达视图查询")

    monkeypatch.setattr(task_executor, "execute_view_query", forbidden_view_query)
    db = SessionLocal()
    try:
        db.execute(text("DELETE FROM dbo.datasource_view WHERE datasource_id = :d"),
                   {"d": collect_env["ds_id"]})
        db.commit()
    finally:
        db.close()
    task_id = _make_collect_task(
        collect_env["owner"], webapp_id=collect_env["webapp_id"],
        view_id=None, datasource_id=collect_env["ds_id"])
    try:
        result = asyncio.run(task_executor.execute_task(task_id, "schedule"))
        assert result["status"] == "error"
        run = _latest_run(task_id)
        assert "数据源暂无已启用视图" in run["error_summary"]
        assert int(scalar(
            "SELECT COUNT(*) FROM dbo.webapp_file WHERE webapp_id = :w",
            w=collect_env["webapp_id"])) == 0
    finally:
        _drop_task(task_id)
