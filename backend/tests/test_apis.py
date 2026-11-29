"""API 管理接口测试（迭代 13 / 020 DDL）。

覆盖：接入程序 CRUD + password 红线不回显；接口定义 CRUD + kdsvc path 守卫；
管理闸（api:manage）40301；执行双闸（api:invoke 点 + 接口级授权行，api:manage 豁免）；
参数模板渲染（对象元素字符串化 + {{占位符}} 替换）；星空种子数据存在。
星空 HTTP 调用一律 monkeypatch（单测不真连）。
"""
from __future__ import annotations

import json
from typing import Any, List, Optional

import pytest

from tests.conftest import _ensure_test_user_with_role, login

APIS_URL = "/api/v1/apis"

KD_PATH = "/k3cloud/Kingdee.BOS.WebApi.ServicesStub.DynamicFormService.ExecuteBillQuery.common.kdsvc"
PARAMS_JSON = json.dumps(
    [{"FormId": "BD_Material", "FieldKeys": "FMaterialId,FNumber,FName", "FilterString": "{{where}}", "TopRowCount": 50}],
    ensure_ascii=False,
)


# ---------------------------------------------------------------------------
# 夹具：API 管理用户矩阵（现场建角色/用户，幂等不污染种子）
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def apimgr_headers(client):
    _ensure_test_user_with_role(
        "r_testapimgr", "测试-API管理用户", ["menu:app", "agent:chat", "api:manage"],
        "test.apimgr", "测试API管理",
    )
    tok = login(client, "test.apimgr", "Test@1234")["access_token"]
    return {"Authorization": f"Bearer {tok}"}


@pytest.fixture(scope="module")
def apionly_headers(client):
    _ensure_test_user_with_role(
        "r_testapionly", "测试-仅API调用", ["menu:app", "agent:chat", "api:invoke"],
        "test.apionly", "测试仅API调用",
    )
    tok = login(client, "test.apionly", "Test@1234")["access_token"]
    return {"Authorization": f"Bearer {tok}"}


@pytest.fixture(scope="module")
def noapi_headers(client):
    _ensure_test_user_with_role(
        "r_testnoapi", "测试-无API权限", ["menu:app", "agent:chat"],
        "test.noapi", "测试无API权限",
    )
    tok = login(client, "test.noapi", "Test@1234")["access_token"]
    return {"Authorization": f"Bearer {tok}"}


def _make_connector(client, headers, code: str, name: str = "测试星空", password: Optional[str] = "K3@Pass123") -> dict:
    resp = client.post(
        f"{APIS_URL}/connectors",
        json={"name": name, "code": code, "base_url": "http://localhost/k3cloud",
              "acct_id": "acct-demo", "username": "integration", "password": password,
              "description": "测试接入"},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]


def _make_endpoint(client, headers, connector_id: int, name: str = "查物料列表", path: str = KD_PATH) -> dict:
    resp = client.post(
        f"{APIS_URL}/endpoints",
        json={"connector_id": connector_id, "name": name, "path": path,
              "params_json": PARAMS_JSON, "description": "物料查询"},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]


def _delete_grants_of(client, admin_headers, endpoint_id: int) -> None:
    rows = client.get(f"{APIS_URL}/endpoints/{endpoint_id}/grants", headers=admin_headers).json()["data"]
    for g in rows:
        client.delete(f"{APIS_URL}/grants/{g['id']}", headers=admin_headers)


def _delete_endpoint(client, headers, endpoint_id: int) -> None:
    client.delete(f"{APIS_URL}/endpoints/{endpoint_id}", headers=headers)


def _delete_connector(client, headers, connector_id: int) -> None:
    client.delete(f"{APIS_URL}/connectors/{connector_id}", headers=headers)


# ---------------------------------------------------------------------------
# 接入程序 CRUD + 红线
# ---------------------------------------------------------------------------


class TestConnectorCrud:
    def test_create_list_update_delete(self, client, admin_headers):
        item = _make_connector(client, admin_headers, "test-conn-crud")
        try:
            # 红线：password_enc 不出现；has_password=True
            assert item["has_password"] is True
            assert "password_enc" not in json.dumps(item)
            assert item["enabled"] is True

            # 列表可见 + endpoint_count 字段存在
            rows = client.get(f"{APIS_URL}/connectors", headers=admin_headers).json()["data"]["items"]
            codes = [r["code"] for r in rows]
            assert "test-conn-crud" in codes
            assert all("password_enc" not in json.dumps(r) for r in rows)

            # 编辑：password 留空=保持（has_password 仍 True）；base_url 变更生效
            resp = client.put(
                f"{APIS_URL}/connectors/{item['id']}",
                json={"base_url": "http://127.0.0.1/k3cloud", "password": ""},
                headers=admin_headers,
            )
            assert resp.status_code == 200, resp.text
            updated = resp.json()["data"]
            assert updated["base_url"] == "http://127.0.0.1/k3cloud"
            assert updated["has_password"] is True

            # 密码重置
            resp = client.put(
                f"{APIS_URL}/connectors/{item['id']}",
                json={"password": "NewPass@456"},
                headers=admin_headers,
            )
            assert resp.status_code == 200
            assert resp.json()["data"]["has_password"] is True
        finally:
            _delete_connector(client, admin_headers, item["id"])
        assert client.get(f"{APIS_URL}/connectors/{item['id']}", headers=admin_headers).status_code in (200, 404)

    def test_code_conflict_and_pattern(self, client, admin_headers):
        item = _make_connector(client, admin_headers, "test-conn-dup")
        try:
            dup = client.post(
                f"{APIS_URL}/connectors",
                json={"name": "重复", "code": "test-conn-dup", "base_url": "http://x/k3cloud"},
                headers=admin_headers,
            )
            assert dup.status_code == 409  # UNIQUE_CONFLICT 40901

            bad = client.post(
                f"{APIS_URL}/connectors",
                json={"name": "坏编码", "code": "Bad_Code", "base_url": "http://x/k3cloud"},
                headers=admin_headers,
            )
            assert bad.status_code in (400, 422)  # 40001 / pydantic pattern

            bad_url = client.post(
                f"{APIS_URL}/connectors",
                json={"name": "坏地址", "code": "test-conn-url", "base_url": "ftp://x"},
                headers=admin_headers,
            )
            assert bad_url.status_code in (400, 422)
        finally:
            _delete_connector(client, admin_headers, item["id"])


# ---------------------------------------------------------------------------
# 接口定义 CRUD + path 守卫
# ---------------------------------------------------------------------------


class TestEndpointCrud:
    def test_create_with_kdsvc_guard(self, client, admin_headers):
        conn = _make_connector(client, admin_headers, "test-conn-ep")
        try:
            ep = _make_endpoint(client, admin_headers, conn["id"])
            try:
                assert ep["connector_name"] == "测试星空"
                assert json.loads(ep["params_json"])[0]["FormId"] == "BD_Material"

                # path 非 kdsvc → 40001
                bad = client.post(
                    f"{APIS_URL}/endpoints",
                    json={"connector_id": conn["id"], "name": "坏路径", "path": "/other/api"},
                    headers=admin_headers,
                )
                assert bad.status_code == 400  # BizError PARAM_INVALID

                # params_json 非法 JSON → 全局校验错误统一 400/40001（errors.py 契约）
                bad_json = client.post(
                    f"{APIS_URL}/endpoints",
                    json={"connector_id": conn["id"], "name": "坏参数", "path": KD_PATH, "params_json": "{not-json"},
                    headers=admin_headers,
                )
                assert bad_json.status_code == 400, bad_json.text
                assert bad_json.json()["code"] == 40001

                # params_json 非数组 → 同上 400/40001
                bad_arr = client.post(
                    f"{APIS_URL}/endpoints",
                    json={"connector_id": conn["id"], "name": "坏结构", "path": KD_PATH, "params_json": '{"a":1}'},
                    headers=admin_headers,
                )
                assert bad_arr.status_code == 400, bad_arr.text
                assert bad_arr.json()["code"] == 40001
            finally:
                _delete_endpoint(client, admin_headers, ep["id"])
        finally:
            _delete_connector(client, admin_headers, conn["id"])

    def test_delete_connector_cascades(self, client, admin_headers):
        conn = _make_connector(client, admin_headers, "test-conn-casc")
        try:
            ep = _make_endpoint(client, admin_headers, conn["id"], name="级联测试")
            _delete_connector(client, admin_headers, conn["id"])
            # 级联：connector 删除后 endpoint 一并消失（列表中无该 connector_id 的行）
            rows = client.get(f"{APIS_URL}/endpoints", headers=admin_headers).json()["data"]["items"]
            assert all(r["connector_id"] != conn["id"] for r in rows)
        finally:
            # 幂等兜底：失败残留时二次删除（404 容忍）
            _delete_connector(client, admin_headers, conn["id"])


# ---------------------------------------------------------------------------
# 权限闸
# ---------------------------------------------------------------------------


class TestPermissionGates:
    def test_manage_gate_40301(self, client, noapi_headers, apionly_headers):
        # 无 api:manage → 管理面 40301
        for path in ("/connectors", "/endpoints", "/grant-users"):
            resp = client.get(f"{APIS_URL}{path}", headers=noapi_headers)
            assert resp.status_code == 403, resp.text
            assert resp.json()["code"] == 40301
        # 持 api:invoke 但无 api:manage → 管理面同样 40301
        resp = client.get(f"{APIS_URL}/connectors", headers=apionly_headers)
        assert resp.status_code == 403 and resp.json()["code"] == 40301

    def test_invoke_double_gate(self, client, admin_headers, apionly_headers, monkeypatch):
        conn = _make_connector(client, admin_headers, "test-conn-gate")
        ep = _make_endpoint(client, admin_headers, conn["id"], name="闸门测试")
        try:
            url = f"{APIS_URL}/endpoints/{ep['id']}/execute"

            # ① 有 api:invoke 但无授权行 → 40301（第二道闸）
            resp = client.post(url, json={}, headers=apionly_headers)
            assert resp.status_code == 403, resp.text
            assert resp.json()["code"] == 40301  # 第二道闸：无授权行

            # ② 授权后：monkeypatch 星空 HTTP → 成功返回
            from app.services import api_mgmt_service

            class _FakeResp:
                status_code = 200
                headers = {"Content-Type": "application/json"}
                cookies = None

                def json(self):
                    # ExecuteBillQuery 真实回包是裸二维数组（实测星空 9.0 形状，无 Result 包装）
                    return [["1", "2.1110001", "物料A"]]

            monkeypatch.setattr(api_mgmt_service, "_ensure_k3_session", lambda db, c: object())
            captured: List[Any] = []

            def _fake_kd_post(base_url, path, parameters, cookies=None, timeout=15):
                captured.append({"base_url": base_url, "path": path, "parameters": parameters})
                return _FakeResp()

            monkeypatch.setattr(api_mgmt_service, "_kd_post", _fake_kd_post)

            # ②-1 绑定授权：grant-users 找到 test.apionly → POST /grants
            users = client.get(f"{APIS_URL}/grant-users", headers=admin_headers).json()["data"]
            uid = next(u["id"] for u in users if u["username"] == "test.apionly")
            bind = client.post(
                f"{APIS_URL}/grants", json={"user_id": uid, "endpoint_id": ep["id"]}, headers=admin_headers
            )
            assert bind.status_code == 200, bind.text

            resp = client.post(url, json={"overrides": {"where": "FNumber LIKE '%01%'"}}, headers=apionly_headers)
            assert resp.status_code == 200, resp.text
            body = resp.json()["data"]
            assert body["success"] is True
            assert body["data"]["table"][0][2] == "物料A"
            # 参数渲染：对象元素字符串化 + 占位符替换
            assert len(captured) == 1
            assert json.loads(captured[0]["parameters"][0])["FilterString"] == "FNumber LIKE '%01%'"
            assert captured[0]["path"] == KD_PATH

            # ③ 解除授权 → 又 40301
            _delete_grants_of(client, admin_headers, ep["id"])
            resp = client.post(url, json={}, headers=apionly_headers)
            assert resp.status_code == 403 and resp.json()["code"] == 40301

            # ④ admin（持 api:manage）豁免第二道闸
            resp = client.post(url, json={"overrides": {"where": "FNumber='X'"}}, headers=admin_headers)
            assert resp.status_code == 200 and resp.json()["data"]["success"] is True
        finally:
            _delete_endpoint(client, admin_headers, ep["id"])
            _delete_connector(client, admin_headers, conn["id"])


# ---------------------------------------------------------------------------
# 参数渲染单元测
# ---------------------------------------------------------------------------


def test_render_params_placeholders_and_dicts():
    import pytest

    from app.core.errors import BizError
    from app.services.api_mgmt_service import _render_params

    tpl = json.dumps([{"FormId": "BD_Material", "FilterString": "{{where}}"}, "raw-str", 42])
    out = _render_params(tpl, {"where": "FNumber='X'"})
    assert len(out) == 3
    assert json.loads(out[0])["FilterString"] == "FNumber='X'"   # dict → 字符串化 + 替换
    assert out[1] == "raw-str"                                    # str 原样 + 替换路径
    assert out[2] == "42"                                         # 非字符串元素字符串化


def test_render_params_missing_placeholder_fails_closed():
    """占位符缺值必须拒绝执行（fail-closed），不得把 {{var}} 原样发给业务系统。"""
    import pytest

    from app.core.errors import BizError
    from app.services.api_mgmt_service import _render_params

    tpl = json.dumps([{"FormId": "BD_Material", "FNumber": "{{number}}"}])
    # 全缺
    with pytest.raises(BizError) as ei:
        _render_params(tpl, {})
    assert "{{number}}" in ei.value.message
    # 多占位符部分缺：已提供的替换、缺失的报错
    tpl2 = json.dumps([{"FilterString": "{{where}}", "FNumber": "{{number}}"}])
    with pytest.raises(BizError) as ei2:
        _render_params(tpl2, {"where": "FName='X'"})
    assert "{{number}}" in ei2.value.message


def test_render_params_empty():
    from app.services.api_mgmt_service import _render_params

    assert _render_params(None, None) == []
    assert _render_params("", {}) == []


def test_kd_post_url_dedupe_k3cloud_prefix(monkeypatch):
    """base_url 与 path 均带 /k3cloud 时去重拼接（实数据测试踩坑：双前缀 404 → 非 JSON）。"""
    from app.services import api_mgmt_service

    captured = {}

    def _fake_post(url, json=None, cookies=None, timeout=15):
        captured["url"] = url
        return object()

    monkeypatch.setattr(api_mgmt_service.requests, "post", _fake_post)
    api_mgmt_service._kd_post("http://localhost/k3cloud", "/k3cloud/X.common.kdsvc", [1])
    assert captured["url"] == "http://localhost/k3cloud/X.common.kdsvc"
    # base_url 不带 /k3cloud（反代根挂载）时原样拼接
    api_mgmt_service._kd_post("http://localhost", "/k3cloud/X.common.kdsvc", [1])
    assert captured["url"] == "http://localhost/k3cloud/X.common.kdsvc"


# ---------------------------------------------------------------------------
# 种子数据存在（020 seed：k3cloud connector + 查物料列表 endpoint）
# ---------------------------------------------------------------------------


def test_seed_k3cloud_connector_and_material_endpoint(client, admin_headers):
    rows = client.get(f"{APIS_URL}/connectors", headers=admin_headers).json()["data"]["items"]
    k3 = next((r for r in rows if r["code"] == "k3cloud"), None)
    assert k3 is not None, "020 seed 未插入金蝶云星空接入程序"
    assert k3["base_url"].endswith("/k3cloud")

    eps = client.get(f"{APIS_URL}/endpoints", headers=admin_headers).json()["data"]["items"]
    ep = next((e for e in eps if e["connector_id"] == k3["id"] and e["name"] == "查物料列表"), None)
    assert ep is not None, "020 seed 未插入查物料列表接口"
    assert ep["path"].endswith("DynamicFormService.ExecuteBillQuery.common.kdsvc")
    tpl = json.loads(ep["params_json"])
    assert tpl[0]["FormId"] == "BD_Material"
    assert "FNumber" in tpl[0]["FieldKeys"]


# ---------------------------------------------------------------------------
# 028：API 数据记录（api_data_log）——执行落日志 + record_id 回写 + 列表闸
# ---------------------------------------------------------------------------


def test_extract_record_id_shapes():
    from app.services.api_mgmt_service import _extract_record_id

    # 星空 Save 成功形态：Result.Id（int/str 均字符串化回写）
    assert _extract_record_id({"ResponseStatus": {"IsSuccess": True}, "Id": 186325}) == "186325"
    assert _extract_record_id({"Id": "100001"}) == "100001"
    # 查询类响应无 Id / 异形 Id → None（不回写）
    assert _extract_record_id({"ResponseStatus": {"IsSuccess": True}, "Result": {"table": []}}) is None
    assert _extract_record_id({"Id": {"a": 1}}) is None
    assert _extract_record_id({"Id": [1]}) is None
    assert _extract_record_id({"Id": ""}) is None
    assert _extract_record_id({"Id": None}) is None
    assert _extract_record_id("not-a-dict") is None
    assert _extract_record_id(None) is None


def test_extract_write_detail_shapes():
    from app.services.api_mgmt_service import _extract_write_detail

    save_path = "/k3cloud/Kingdee.BOS.WebApi.ServicesStub.DynamicFormService.Save.common.kdsvc"
    ok_body = {"Result": {"ResponseStatus": {"IsSuccess": True}, "Id": 237954, "Number": "M10TEST-1"}}

    # ① 标准 Save：第二参为 dict 携带 Model（渲染后实值）+ FormId 位置参数
    params = ["BD_Material", {"NeedReturnFields": ["FMaterialId"], "Model": {"FNumber": "M10TEST-1", "FName": "测试物料"}}]
    d = _extract_write_detail(params, save_path, ok_body)
    assert d["operation"] == "Save"
    assert d["form_id"] == "BD_Material"
    assert d["model"] == {"FNumber": "M10TEST-1", "FName": "测试物料"}
    assert d["result"]["Id"] == 237954 and d["result"]["Number"] == "M10TEST-1"

    # ② 第二参为 JSON 字符串形态（_render_params 字符串化后的实际发送形态）
    params2 = ["BD_Material", json.dumps({"Model": {"FNumber": "X"}}, ensure_ascii=False)]
    d2 = _extract_write_detail(params2, save_path, None)
    assert d2["form_id"] == "BD_Material" and d2["model"] == {"FNumber": "X"}
    assert "result" not in d2

    # ③ 查询类：dict 参数带 FormId 键、无 Model → 仅 operation+form_id+result
    q_path = "/k3cloud/Kingdee.BOS.WebApi.ServicesStub.DynamicFormService.ExecuteBillQuery.common.kdsvc"
    d3 = _extract_write_detail(
        [{"FormId": "BD_Material", "FieldKeys": "FNumber", "FilterString": "FNumber='X'"}],
        q_path, {"Result": {"ResponseStatus": {"IsSuccess": True}}},
    )
    assert "model" not in d3
    assert d3["operation"] == "ExecuteBillQuery" and d3["form_id"] == "BD_Material"

    # ④ 失败行也留内容：Result.Errors 全量入快照
    fail_body = {"Result": {"ResponseStatus": {"IsSuccess": False, "Errors": [{"Message": "编码已存在"}]}}}
    d4 = _extract_write_detail(params, save_path, fail_body)
    assert d4["result"]["ResponseStatus"]["Errors"][0]["Message"] == "编码已存在"

    # ⑤ 分录数组 Model（list）也能承接
    d5 = _extract_write_detail(["SAL_SaleOrder", {"Model": {"FSaleOrderEntry": [{"FQty": 100}]}}], save_path, None)
    assert d5["model"] == {"FSaleOrderEntry": [{"FQty": 100}]}

    # ⑥ 全空 → None（不落快照）
    assert _extract_write_detail([], "/k3cloud/X.common.kdsvc", None) is None


class TestApiDataRecords:
    def test_gate_40301(self, client, noapi_headers, apionly_headers):
        # 管理闸：无 api:manage（含仅 api:invoke）→ 40301
        for headers in (noapi_headers, apionly_headers):
            resp = client.get(f"{APIS_URL}/data-records", headers=headers)
            assert resp.status_code == 403, resp.text
            assert resp.json()["code"] == 40301

    def test_execute_success_and_failure_write_logs(self, client, admin_headers, monkeypatch):
        from app.services import api_mgmt_service

        conn = _make_connector(client, admin_headers, "test-conn-log")
        ep = _make_endpoint(client, admin_headers, conn["id"], name="日志测试")
        try:
            url = f"{APIS_URL}/endpoints/{ep['id']}/execute"
            monkeypatch.setattr(api_mgmt_service, "_ensure_k3_session", lambda db, c: object())

            class _OkResp:
                status_code = 200
                headers = {"Content-Type": "application/json"}

                def json(self):
                    return {"Result": {"ResponseStatus": {"IsSuccess": True},
                                       "Id": 186325, "Number": "WL-TEST"}}

            class _BizFailResp:
                status_code = 200
                headers = {"Content-Type": "application/json"}

                def json(self):
                    return {"Result": {"ResponseStatus": {"IsSuccess": False,
                                                          "Errors": [{"Message": "编码已存在"}]}}}

            # ① 成功执行：响应带 record_id（对方系统回写的表序号 ID）
            monkeypatch.setattr(api_mgmt_service, "_kd_post", lambda *a, **k: _OkResp())
            resp = client.post(url, json={"overrides": {"where": "FNumber='X'"}}, headers=admin_headers)
            assert resp.status_code == 200, resp.text
            body = resp.json()["data"]
            assert body["success"] is True
            assert body["record_id"] == "186325"

            # ② 星空业务层失败：success=false，仍落 error 行
            monkeypatch.setattr(api_mgmt_service, "_kd_post", lambda *a, **k: _BizFailResp())
            resp = client.post(url, json={"overrides": {"where": "FNumber='X'"}}, headers=admin_headers)
            assert resp.status_code == 200 and resp.json()["data"]["success"] is False

            # ③ 星空不可达 → 502，且仍落 error 行
            def _boom(*a, **k):
                raise api_mgmt_service.requests.ConnectionError("refused")

            monkeypatch.setattr(api_mgmt_service, "_kd_post", _boom)
            resp = client.post(url, json={"overrides": {"where": "FNumber='X'"}}, headers=admin_headers)
            assert resp.status_code == 502

            # 列表：本接口 3 行（1 ok + 2 error），字段齐全
            rows = client.get(
                f"{APIS_URL}/data-records?endpoint_id={ep['id']}&size=50", headers=admin_headers
            ).json()["data"]
            mine = [r for r in rows["items"] if r["endpoint_name"] == "日志测试"]
            assert rows["total"] >= 3
            assert len(mine) == 3

            ok_rows = [r for r in mine if r["status"] == "ok"]
            assert len(ok_rows) == 1
            ok = ok_rows[0]
            assert ok["record_id"] == "186325"
            assert ok["http_status"] == 200
            assert ok["username"]
            assert ok["connector_name"] == "测试星空"
            assert "FNumber='X'" in ok["parameters"]  # 实际发送参数（{{where}} 已替换）
            # business_data：写入业务数据内容快照（查询类=操作名+FormId+完整 Result）
            assert ok["business_data"]
            assert '"ExecuteBillQuery"' in ok["business_data"]
            assert '"BD_Material"' in ok["business_data"]
            assert "186325" in ok["business_data"]  # 完整 Result 回包

            err_rows = [r for r in mine if r["status"] == "error"]
            assert len(err_rows) == 2
            biz_err = next(r for r in err_rows if r["http_status"] == 200)
            assert "编码已存在" in (biz_err["error_message"] or "")
            assert "编码已存在" in (biz_err["business_data"] or "")  # 失败行 Result.Errors 全量入快照
            assert any("星空服务不可达" in (r["error_message"] or "") for r in err_rows)

            # 状态过滤契约：status=ok 仅 1 行且 record_id 均非空
            only_ok = client.get(
                f"{APIS_URL}/data-records?endpoint_id={ep['id']}&status=ok", headers=admin_headers
            ).json()["data"]
            assert len(only_ok["items"]) == 1
            assert all(r["status"] == "ok" and r["record_id"] for r in only_ok["items"])
        finally:
            _delete_endpoint(client, admin_headers, ep["id"])
            _delete_connector(client, admin_headers, conn["id"])


# ---------------------------------------------------------------------------
# M10 CLOUD Open API（033 auth_mode=m10cloud）
# ---------------------------------------------------------------------------

M10_PATH_VIEW = "/Open/auth/order/view"
M10_PARAMS_JSON = json.dumps({"number": "{{bill_no}}", "json": "{}"}, ensure_ascii=False)


def _make_m10_connector(client, headers, code: str) -> dict:
    resp = client.post(
        f"{APIS_URL}/connectors",
        json={"name": "测试M10CLOUD", "code": code, "base_url": "http://localhost:9904",
              "auth_mode": "m10cloud", "username": "integration", "password": "M10@Pass123",
              "description": "M10 CLOUD 测试接入"},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]


def _make_m10_endpoint(client, headers, connector_id: int, name: str = "单据查询", path: str = M10_PATH_VIEW) -> dict:
    resp = client.post(
        f"{APIS_URL}/endpoints",
        json={"connector_id": connector_id, "name": name, "path": path,
              "params_json": M10_PARAMS_JSON, "description": "M10 单据查询"},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]


def _m10_jar():
    import requests as _requests

    jar = _requests.cookies.RequestsCookieJar()
    jar.set("OT", "1710000000123integration", domain="localhost", path="/")
    jar.set("USERNUMBER", "integration", domain="localhost", path="/")
    return jar


class _FakeResp:
    def __init__(self, payload, cookies=None, status_code=200, text=""):
        self._payload = payload
        self.status_code = status_code
        self.text = text
        self.headers = {"Content-Type": "application/json"}
        self.cookies = cookies if cookies is not None else _m10_jar()

    def json(self):
        return self._payload


class TestM10CloudConnector:
    def test_create_auth_mode_persisted_and_invalid_rejected(self, client, admin_headers):
        conn = _make_m10_connector(client, admin_headers, "test-m10-conn")
        try:
            assert conn["auth_mode"] == "m10cloud"
            rows = client.get(f"{APIS_URL}/connectors", headers=admin_headers).json()["data"]["items"]
            mine = next(r for r in rows if r["code"] == "test-m10-conn")
            assert mine["auth_mode"] == "m10cloud"
        finally:
            _delete_connector(client, admin_headers, conn["id"])

        # 非法 auth_mode → 422/400（schema 校验拒绝）
        resp = client.post(
            f"{APIS_URL}/connectors",
            json={"name": "x", "code": "test-m10-bad", "base_url": "http://localhost:9904", "auth_mode": "ftp"},
            headers=admin_headers,
        )
        assert resp.status_code in (400, 422), resp.text

    def test_m10_endpoint_shape_guard(self, client, admin_headers):
        conn = _make_m10_connector(client, admin_headers, "test-m10-shape")
        try:
            # 对象模板 OK
            ep = _make_m10_endpoint(client, admin_headers, conn["id"])
            _delete_endpoint(client, admin_headers, ep["id"])
            # m10 连接器 + kdsvc 数组模板 → 拒
            resp = client.post(
                f"{APIS_URL}/endpoints",
                json={"connector_id": conn["id"], "name": "错配", "path": M10_PATH_VIEW, "params_json": PARAMS_JSON},
                headers=admin_headers,
            )
            assert resp.status_code == 400 and resp.json()["code"] == 40001, resp.text
            # m10 连接器 + kdsvc path → 拒
            resp = client.post(
                f"{APIS_URL}/endpoints",
                json={"connector_id": conn["id"], "name": "错配2", "path": KD_PATH},
                headers=admin_headers,
            )
            assert resp.status_code == 400, resp.text
        finally:
            _delete_connector(client, admin_headers, conn["id"])

    def test_test_connector_endpoint_missing_credentials(self, client, admin_headers):
        # 新建不带凭据的 m10 接入 → 连接测试 ok=False（缺少账号）
        conn2 = client.post(
            f"{APIS_URL}/connectors",
            json={"name": "测试M10CLOUD2", "code": "test-m10-nocred2", "base_url": "http://localhost:9904",
                  "auth_mode": "m10cloud", "description": "无凭据"},
            headers=admin_headers,
        ).json()["data"]
        try:
            resp = client.post(f"{APIS_URL}/connectors/{conn2['id']}/test", headers=admin_headers)
            assert resp.status_code == 200, resp.text
            body = resp.json()["data"]
            assert body["ok"] is False
            assert "缺少账号" in body["message"]
        finally:
            _delete_connector(client, admin_headers, conn2["id"])


class TestM10CloudExecute:
    def test_login_license_wall_and_success_execute(self, client, admin_headers, monkeypatch):
        from app.services import api_mgmt_service

        conn = ep = None
        try:
            conn = _make_m10_connector(client, admin_headers, "test-m10-exec")
            ep = _make_m10_endpoint(client, admin_headers, conn["id"])
            # 前缀配置热读 monkeypatch（不入库）
            monkeypatch.setattr(
                api_mgmt_service, "get_config",
                lambda key, default=None, db=None: "unit-test-prefix" if key == "m10cloud_openapi_prefix" else default,
            )

            # ① 授权闸：登录响应携带「授权码」文案 → 502 授权未激活（如实回报，不绕过）
            def _license_post(url, json=None, headers=None, timeout=None, **k):
                return _FakeResp({"LoginResultMessage": "程序错误，请先更新授权码！"})

            monkeypatch.setattr(api_mgmt_service.requests, "post", _license_post)
            resp = client.post(f"{APIS_URL}/endpoints/{ep['id']}/execute",
                               json={"overrides": {"bill_no": "M10-001"}}, headers=admin_headers)
            assert resp.status_code == 502, resp.text
            assert "授权未激活" in resp.json()["message"]

            # ② 登录成功（monkeypatch requests.post）+ m10 调用成功 → success/record_id
            login_calls: dict = {}

            def _login_ok(url, json=None, headers=None, timeout=None, **k):
                login_calls.update(url=url, json=json, headers=headers)
                return _FakeResp({"LoginResultType": 1,
                                  "LoginResultMessage": {"UserID": "1", "UserNumber": "integration", "UserName": "集成"}})

            monkeypatch.setattr(api_mgmt_service.requests, "post", _login_ok)
            m10_calls: dict = {}

            def _fake_m10_post(base_url, path, body, cookies=None, headers=None, timeout=15):
                m10_calls.update(url=f"{base_url}{path}", body=body, headers=headers)
                return _FakeResp({"Result": {"ResponseStatus": {"IsSuccess": True}, "Id": 55}})

            monkeypatch.setattr(api_mgmt_service, "_m10_post", _fake_m10_post)
            api_mgmt_service._invalidate_session(conn["id"])
            resp = client.post(f"{APIS_URL}/endpoints/{ep['id']}/execute",
                               json={"overrides": {"bill_no": "M10-001"}}, headers=admin_headers)
            assert resp.status_code == 200, resp.text
            body = resp.json()["data"]
            assert body["success"] is True
            assert body["record_id"] == "55"
            # 登录协议：/Open/ValidateLogin + opendll1.0 版本头 + localid
            assert login_calls["url"].endswith("/Open/ValidateLogin")
            assert login_calls["json"]["username"] == "integration"
            assert login_calls["json"]["localid"] == "2052"
            import base64 as _b64
            assert _b64.b64decode(login_calls["headers"]["v-version"]).decode() == "opendll1.0"
            # 调用协议：path 拼接 + 对象 body（占位符已替换）+ 签名头
            assert m10_calls["url"] == "http://localhost:9904/Open/auth/order/view"
            assert m10_calls["body"] == {"number": "M10-001", "json": "{}"}
            assert m10_calls["headers"]["v-operate"]
            assert _b64.b64decode(m10_calls["headers"]["v-operatename"]).decode() == "open.auth.order.view"
            assert _b64.b64decode(m10_calls["headers"]["X-Option-User-USER"]).decode() == "integration"

            # 数据日志：m10 调用同落 api_data_log（business_data=操作名+请求实值）
            rows = client.get(f"{APIS_URL}/data-records?endpoint_id={ep['id']}", headers=admin_headers).json()["data"]
            mine = [r for r in rows["items"] if r["endpoint_name"] == "单据查询"]
            assert len(mine) >= 1
            assert mine[0]["status"] == "ok" and mine[0]["record_id"] == "55"
            assert "M10-001" in (mine[0]["business_data"] or "")
        finally:
            if ep:
                _delete_endpoint(client, admin_headers, ep["id"])
            if conn:
                _delete_connector(client, admin_headers, conn["id"])

    def test_login_500_30_reports_license_hint(self, client, admin_headers, monkeypatch):
        from app.services import api_mgmt_service

        conn = ep = None
        try:
            conn = _make_m10_connector(client, admin_headers, "test-m10-50030")
            ep = _make_m10_endpoint(client, admin_headers, conn["id"])
            monkeypatch.setattr(
                api_mgmt_service, "get_config",
                lambda key, default=None, db=None: "unit-test-prefix" if key == "m10cloud_openapi_prefix" else default,
            )

            def _ancm_post(url, json=None, headers=None, timeout=None, **k):
                return _FakeResp({}, status_code=500, text="HTTP Error 500.30 - ANCM In-Process Start Failure")

            monkeypatch.setattr(api_mgmt_service.requests, "post", _ancm_post)
            resp = client.post(f"{APIS_URL}/endpoints/{ep['id']}/execute",
                               json={"overrides": {"bill_no": "M10-001"}}, headers=admin_headers)
            assert resp.status_code == 502, resp.text
            assert "500.30" in resp.json()["message"]
            assert "授权未激活" in resp.json()["message"]
        finally:
            if ep:
                _delete_endpoint(client, admin_headers, ep["id"])
            if conn:
                _delete_connector(client, admin_headers, conn["id"])

    def test_missing_prefix_config_blocks_before_http(self, client, admin_headers, monkeypatch):
        from app.services import api_mgmt_service

        conn = ep = None
        try:
            conn = _make_m10_connector(client, admin_headers, "test-m10-noprefix")
            ep = _make_m10_endpoint(client, admin_headers, conn["id"])
            monkeypatch.setattr(api_mgmt_service, "get_config", lambda key, default=None, db=None: default)
            monkeypatch.setattr(api_mgmt_service.requests, "post",
                                lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not reach HTTP")))
            resp = client.post(f"{APIS_URL}/endpoints/{ep['id']}/execute",
                               json={"overrides": {"bill_no": "M10-001"}}, headers=admin_headers)
            assert resp.status_code == 400, resp.text
            assert "m10cloud_openapi_prefix" in resp.json()["message"]
        finally:
            if ep:
                _delete_endpoint(client, admin_headers, ep["id"])
            if conn:
                _delete_connector(client, admin_headers, conn["id"])

    def test_missing_placeholder_fails_closed(self, client, admin_headers, monkeypatch):
        from app.services import api_mgmt_service

        conn = ep = None
        try:
            conn = _make_m10_connector(client, admin_headers, "test-m10-ph")
            ep = _make_m10_endpoint(client, admin_headers, conn["id"])
            resp = client.post(f"{APIS_URL}/endpoints/{ep['id']}/execute", json={}, headers=admin_headers)
            assert resp.status_code == 400 and resp.json()["code"] == 40001, resp.text
            assert "bill_no" in resp.json()["message"]
        finally:
            if ep:
                _delete_endpoint(client, admin_headers, ep["id"])
            if conn:
                _delete_connector(client, admin_headers, conn["id"])
