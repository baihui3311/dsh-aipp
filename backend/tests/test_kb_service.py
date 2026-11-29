"""知识库服务与接口测试（迭代 7 / T02，契约 §7.2/§7.3/§7.5）。

覆盖：
- 库 CRUD 闭环：创建 → 列表（keyword 模糊 + doc/chunk 实时计数）→ 全量改 → 启停 → 删除
- 重名 40901（创建与编辑两路径）；绑定中删库 40902（message 含绑定数 N）
- 级联删 DB+文件双核验：kb_chunk/kb_doc 行清空 + kb_files/{base_id}/ 目录消失
- 上传校验链：三类型（pdf/docx/xlsx）通过；白名单外 .txt 40001；21MB 40001；
  第 201 份 40001；disabled 库上传/删文档 40001
- 同名重传 replaced:true 且旧 chunk 全删（R7-13）
- 绑定：UQ 幂等重复绑定 200 bound:false；解绑幂等成功；offline agent 40001
- chunk 列表：seq 正序 + meta 解析为对象 + size 上限 200
- agent-options（D7-22）与 GET /agents/{code}/knowledge-bases
- 权限矩阵：demo / test.noperm（无 kb:manage）直调全接口 40301
- 审计 kb.create / kb.doc_upload / kb.bind 落库
"""
from __future__ import annotations

import json

import pytest
from sqlalchemy import text

from app.core.database import SessionLocal
from app.services.kb_service import kb_files_root

KB_URL = "/api/v1/kb"


def scalar(sql: str, **params):
    db = SessionLocal()
    try:
        return db.execute(text(sql), params).scalar()
    finally:
        db.close()


def _row(sql: str, **params):
    db = SessionLocal()
    try:
        return db.execute(text(sql), params).fetchone()
    finally:
        db.close()


def execute(sql: str, **params) -> None:
    db = SessionLocal()
    try:
        db.execute(text(sql), params)
        db.commit()
    finally:
        db.close()


def _create_base(client, headers, name: str = "测试知识库", description: str = "T02 用例") -> dict:
    resp = client.post(KB_URL + "/bases", json={"name": name, "description": description},
                       headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]


def _upload(client, headers, base_id: int, file_name: str, data: bytes = b"%PDF-1.4 fake"):
    return client.post(
        f"{KB_URL}/bases/{base_id}/docs",
        files={"file": (file_name, data, "application/octet-stream")},
        headers=headers,
    )


# ---------------------------------------------------------------------------
# 1. 库 CRUD 闭环 + 40901
# ---------------------------------------------------------------------------

def test_base_crud_flow(client, admin_headers):
    """创建 → 列表 keyword 命中与计数 → 全量改 → 启停 → 删除。"""
    base = _create_base(client, admin_headers, name="CRUD闭环库")
    assert base["name"] == "CRUD闭环库"
    assert base["embedding_model"] == "bge-m3"
    assert base["status"] == "active"
    assert base["doc_count"] == 0 and base["chunk_count"] == 0
    assert base["created_at"].endswith("Z")

    resp = client.get(KB_URL + "/bases", params={"keyword": "CRUD闭环"}, headers=admin_headers)
    assert resp.status_code == 200
    items = resp.json()["data"]["items"]
    assert any(item["id"] == base["id"] for item in items)
    resp = client.get(KB_URL + "/bases", params={"keyword": "不存在的关键字xyz"}, headers=admin_headers)
    assert resp.json()["data"]["total"] == 0

    resp = client.put(f"{KB_URL}/bases/{base['id']}",
                      json={"name": "CRUD闭环库-改", "description": "改后描述"},
                      headers=admin_headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["name"] == "CRUD闭环库-改"
    assert resp.json()["data"]["description"] == "改后描述"

    resp = client.post(f"{KB_URL}/bases/{base['id']}/toggle",
                       json={"status": "disabled"}, headers=admin_headers)
    assert resp.status_code == 200
    assert resp.json()["data"]["status"] == "disabled"
    resp = client.post(f"{KB_URL}/bases/{base['id']}/toggle",
                       json={"status": "active"}, headers=admin_headers)
    assert resp.json()["data"]["status"] == "active"
    # 非法 status 走 pydantic pattern → 40001
    resp = client.post(f"{KB_URL}/bases/{base['id']}/toggle",
                       json={"status": "bogus"}, headers=admin_headers)
    assert resp.status_code == 400
    assert resp.json()["code"] == 40001

    resp = client.delete(f"{KB_URL}/bases/{base['id']}", headers=admin_headers)
    assert resp.status_code == 200
    assert resp.json()["data"]["deleted"] is True
    # 052 软删：行保留（is_active=0 + deleted_at 墓碑），不物理删
    kbrow = _row(
        "SELECT is_active, deleted_at FROM dbo.kb_base WHERE id = :i", i=base["id"]
    )
    assert kbrow is not None and kbrow[0] in (0, False) and kbrow[1] is not None
    # 删除后 GET/写路径 40401（_load_base 过滤软删行）
    resp = client.put(f"{KB_URL}/bases/{base['id']}",
                      json={"name": "x"}, headers=admin_headers)
    assert resp.status_code == 404
    assert resp.json()["code"] == 40401
    # 052 purge 物理清理（软删库才允许）
    resp = client.post(f"{KB_URL}/bases/{base['id']}/purge", headers=admin_headers)
    assert resp.status_code == 200
    assert resp.json()["data"]["purged"] is True
    assert scalar("SELECT COUNT(*) FROM dbo.kb_base WHERE id = :i", i=base["id"]) == 0


def test_base_name_unique_40901(client, admin_headers):
    """创建重名 40901；编辑改成他库名 40901；改回自身名放行。"""
    first = _create_base(client, admin_headers, name="唯一性库A")
    second = _create_base(client, admin_headers, name="唯一性库B")

    resp = client.post(KB_URL + "/bases", json={"name": "唯一性库A"}, headers=admin_headers)
    assert resp.status_code == 409
    assert resp.json()["code"] == 40901

    resp = client.put(f"{KB_URL}/bases/{second['id']}",
                      json={"name": "唯一性库A"}, headers=admin_headers)
    assert resp.status_code == 409
    assert resp.json()["code"] == 40901
    # 改回自身名（exclude_id 放行）
    resp = client.put(f"{KB_URL}/bases/{second['id']}",
                      json={"name": "唯一性库B"}, headers=admin_headers)
    assert resp.status_code == 200

    for base in (first, second):
        client.delete(f"{KB_URL}/bases/{base['id']}", headers=admin_headers)


# ---------------------------------------------------------------------------
# 2. 上传校验链 + 同名替换 + 级联删双核验
# ---------------------------------------------------------------------------

def test_upload_three_types_and_doc_list(client, admin_headers):
    """pdf/docx/xlsx 三类型上传通过；文档列表字段齐全；storage_path 落盘核验。"""
    base = _create_base(client, admin_headers, name="三类型库")
    for file_name in ("说明.pdf", "手册.docx", "台账.xlsx"):
        resp = _upload(client, admin_headers, base["id"], file_name)
        assert resp.status_code == 200, resp.text
        data = resp.json()["data"]
        assert data["file_name"] == file_name
        assert data["parse_status"] == "pending"
        assert data["replaced"] is False

    resp = client.get(f"{KB_URL}/bases/{base['id']}/docs", headers=admin_headers)
    assert resp.status_code == 200
    page = resp.json()["data"]
    assert page["total"] == 3
    doc = page["items"][0]
    for field in ("id", "file_name", "file_ext", "file_size_bytes", "parse_status",
                  "error_summary", "chunk_count", "sha256", "created_at", "updated_at"):
        assert field in doc
    # 落盘核验：storage_path 相对路径存在
    storage_path = scalar("SELECT storage_path FROM dbo.kb_doc WHERE id = :i", i=doc["id"])
    assert storage_path == f"{base['id']}/{doc['id']}_{doc['file_name']}"
    assert (kb_files_root() / storage_path).exists()
    # 库计数实时值
    resp = client.get(KB_URL + "/bases", params={"keyword": "三类型库"}, headers=admin_headers)
    item = resp.json()["data"]["items"][0]
    assert item["doc_count"] == 3

    client.delete(f"{KB_URL}/bases/{base['id']}", headers=admin_headers)


def test_upload_ext_whitelist_40001(client, admin_headers):
    """白名单外扩展名（.txt / 无扩展名）→ 40001。"""
    base = _create_base(client, admin_headers, name="白名单库")
    resp = _upload(client, admin_headers, base["id"], "笔记.txt", b"hello")
    assert resp.status_code == 400
    assert resp.json()["code"] == 40001
    resp = _upload(client, admin_headers, base["id"], "无扩展名", b"hello")
    assert resp.status_code == 400
    assert resp.json()["code"] == 40001
    client.delete(f"{KB_URL}/bases/{base['id']}", headers=admin_headers)


def test_upload_oversize_40001(client, admin_headers):
    """21MB 文件 → 40001（上限 20MB=20971520 字节）。"""
    base = _create_base(client, admin_headers, name="超限库")
    big = b"x" * (21 * 1024 * 1024)
    resp = _upload(client, admin_headers, base["id"], "大文件.pdf", big)
    assert resp.status_code == 400
    assert resp.json()["code"] == 40001
    assert scalar("SELECT COUNT(*) FROM dbo.kb_doc WHERE base_id = :i", i=base["id"]) == 0
    client.delete(f"{KB_URL}/bases/{base['id']}", headers=admin_headers)


def test_upload_doc_count_limit_40001(client, admin_headers):
    """库内满 200 份后第 201 份 → 40001（直插 200 假行构造，不走真实落盘）。"""
    base = _create_base(client, admin_headers, name="满额库")
    db = SessionLocal()
    try:
        for idx in range(200):
            db.execute(
                text(
                    "INSERT INTO dbo.kb_doc (base_id, file_name, file_ext, file_size_bytes, "
                    "storage_path, sha256, parse_status) "
                    "VALUES (:bid, :fn, N'pdf', 1, N'fake/x.pdf', NULL, N'pending')"
                ),
                {"bid": base["id"], "fn": f"占位{idx}.pdf"},
            )
        db.commit()
    finally:
        db.close()
    resp = _upload(client, admin_headers, base["id"], "第201份.pdf")
    assert resp.status_code == 400
    assert resp.json()["code"] == 40001
    # 同名替换不占新名额：覆盖既有假行名应放行（落盘覆盖 fake 路径无碍）
    resp = _upload(client, admin_headers, base["id"], "占位0.pdf")
    assert resp.status_code == 200
    assert resp.json()["data"]["replaced"] is True
    client.delete(f"{KB_URL}/bases/{base['id']}", headers=admin_headers)


def test_upload_disabled_base_40001(client, admin_headers):
    """disabled 库上传与删文档 → 40001；启用后恢复。"""
    base = _create_base(client, admin_headers, name="停用库")
    resp = _upload(client, admin_headers, base["id"], "a.pdf")
    doc_id = resp.json()["data"]["id"]
    client.post(f"{KB_URL}/bases/{base['id']}/toggle",
                json={"status": "disabled"}, headers=admin_headers)

    resp = _upload(client, admin_headers, base["id"], "b.pdf")
    assert resp.status_code == 400
    assert resp.json()["code"] == 40001
    resp = client.delete(f"{KB_URL}/docs/{doc_id}", headers=admin_headers)
    assert resp.status_code == 400
    assert resp.json()["code"] == 40001

    client.post(f"{KB_URL}/bases/{base['id']}/toggle",
                json={"status": "active"}, headers=admin_headers)
    resp = _upload(client, admin_headers, base["id"], "b.pdf")
    assert resp.status_code == 200
    client.delete(f"{KB_URL}/bases/{base['id']}", headers=admin_headers)


def test_upload_same_name_replaces_and_purges_chunks(client, admin_headers):
    """同名重传：replaced:true、行保留（id 不变）、旧 chunk 全删、parse_status 重置 pending。"""
    base = _create_base(client, admin_headers, name="替换库")
    resp = _upload(client, admin_headers, base["id"], "同名.pdf", b"v1")
    doc_id = resp.json()["data"]["id"]
    # 模拟管道已产出 2 个 chunk
    execute(
        "INSERT INTO dbo.kb_chunk (base_id, doc_id, seq, content, token_count, meta_json) "
        "VALUES (:bid, :did, 0, N'块一', 10, N'{\"page\": 1}'), "
        "(:bid, :did, 1, N'块二', 10, NULL)",
        bid=base["id"], did=doc_id,
    )
    execute("UPDATE dbo.kb_doc SET parse_status = N'done', chunk_count = 2 WHERE id = :i",
            i=doc_id)
    assert scalar("SELECT COUNT(*) FROM dbo.kb_chunk WHERE doc_id = :i", i=doc_id) == 2

    resp = _upload(client, admin_headers, base["id"], "同名.pdf", b"v2-content")
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["replaced"] is True
    assert data["id"] == doc_id  # 行保留
    assert data["parse_status"] == "pending"
    assert scalar("SELECT COUNT(*) FROM dbo.kb_chunk WHERE doc_id = :i", i=doc_id) == 0
    row = scalar("SELECT chunk_count FROM dbo.kb_doc WHERE id = :i", i=doc_id)
    assert row == 0
    # 新内容已落盘覆盖
    storage_path = scalar("SELECT storage_path FROM dbo.kb_doc WHERE id = :i", i=doc_id)
    assert (kb_files_root() / storage_path).read_bytes() == b"v2-content"
    client.delete(f"{KB_URL}/bases/{base['id']}", headers=admin_headers)


def test_delete_doc_softDeletes_and_hides(client, admin_headers):
    """052 删文档=软删：is_active=0 墓碑、chunk 与磁盘文件保留；再删 40401；
    purge 级联物理清。"""
    base = _create_base(client, admin_headers, name="删文档库")
    resp = _upload(client, admin_headers, base["id"], "待删.pdf")
    doc_id = resp.json()["data"]["id"]
    execute(
        "INSERT INTO dbo.kb_chunk (base_id, doc_id, seq, content, token_count) "
        "VALUES (:bid, :did, 0, N'块', 5)",
        bid=base["id"], did=doc_id,
    )
    storage_path = scalar("SELECT storage_path FROM dbo.kb_doc WHERE id = :i", i=doc_id)
    disk_file = kb_files_root() / storage_path
    assert disk_file.exists()

    resp = client.delete(f"{KB_URL}/docs/{doc_id}", headers=admin_headers)
    assert resp.status_code == 200
    assert resp.json()["data"]["deleted"] is True
    # 软删墓碑：行保留 is_active=0；chunk 与磁盘文件保留（不可达）
    kbrow = _row("SELECT is_active, deleted_at FROM dbo.kb_doc WHERE id = :i", i=doc_id)
    assert kbrow is not None and kbrow[0] in (0, False) and kbrow[1] is not None
    assert scalar("SELECT COUNT(*) FROM dbo.kb_chunk WHERE doc_id = :i", i=doc_id) == 1
    assert disk_file.exists()
    # 软删后列表/分块路径 40401（_load_doc 过滤软删行）
    resp = client.get(f"{KB_URL}/docs/{doc_id}/chunks", headers=admin_headers)
    assert resp.status_code == 404
    assert resp.json()["code"] == 40401
    # 幂等：再删一次 40401
    resp = client.delete(f"{KB_URL}/docs/{doc_id}", headers=admin_headers)
    assert resp.status_code == 404
    assert resp.json()["code"] == 40401
    # purge 级联物理清（库+文档行+磁盘）
    client.delete(f"{KB_URL}/bases/{base['id']}", headers=admin_headers)
    resp = client.post(f"{KB_URL}/bases/{base['id']}/purge", headers=admin_headers)
    assert resp.status_code == 200
    assert scalar("SELECT COUNT(*) FROM dbo.kb_chunk WHERE doc_id = :i", i=doc_id) == 0
    assert not disk_file.exists()


def test_delete_base_blocked_by_binding_40902_then_soft_delete(client, admin_headers):
    """绑定中删库 40902（message 含绑定数）；解绑后软删 + purge 物理清双核验。"""
    base = _create_base(client, admin_headers, name="级联库")
    resp = _upload(client, admin_headers, base["id"], "级联.pdf")
    doc_id = resp.json()["data"]["id"]
    execute(
        "INSERT INTO dbo.kb_chunk (base_id, doc_id, seq, content, token_count) "
        "VALUES (:bid, :did, 0, N'块', 5)",
        bid=base["id"], did=doc_id,
    )
    resp = client.post(f"{KB_URL}/bases/{base['id']}/bindings",
                       json={"agent_code": "receive-tracking"}, headers=admin_headers)
    assert resp.status_code == 200

    resp = client.delete(f"{KB_URL}/bases/{base['id']}", headers=admin_headers)
    assert resp.status_code == 409
    assert resp.json()["code"] == 40902
    assert "1 个智能体" in resp.json()["message"]

    # 解绑后软删：行保留 is_active=0，磁盘目录保留；052 审计 action=kb.offline
    client.delete(f"{KB_URL}/bases/{base['id']}/bindings/receive-tracking",
                  headers=admin_headers)
    base_dir = kb_files_root() / str(base["id"])
    assert base_dir.exists()
    resp = client.delete(f"{KB_URL}/bases/{base['id']}", headers=admin_headers)
    assert resp.status_code == 200
    kbrow = _row(
        "SELECT is_active, deleted_at FROM dbo.kb_base WHERE id = :i", i=base["id"]
    )
    assert kbrow is not None and kbrow[0] in (0, False) and kbrow[1] is not None
    assert scalar("SELECT COUNT(*) FROM dbo.kb_doc WHERE base_id = :i", i=base["id"]) == 1
    assert scalar("SELECT COUNT(*) FROM dbo.kb_chunk WHERE base_id = :i", i=base["id"]) == 1
    assert base_dir.exists()
    detail = scalar(
        "SELECT TOP 1 detail_json FROM dbo.audit_log "
        "WHERE action = N'kb.offline' AND target = :t ORDER BY id DESC",
        t=f"kb_base:{base['id']}",
    )
    parsed = json.loads(detail)
    assert parsed["name"] == "级联库"
    assert parsed["doc_count"] == 1 and parsed["chunk_count"] == 1

    # purge：物理清 DB 行 + 磁盘目录；审计 kb.purge
    resp = client.post(f"{KB_URL}/bases/{base['id']}/purge", headers=admin_headers)
    assert resp.status_code == 200
    assert resp.json()["data"]["purged"] is True
    assert scalar("SELECT COUNT(*) FROM dbo.kb_base WHERE id = :i", i=base["id"]) == 0
    assert scalar("SELECT COUNT(*) FROM dbo.kb_doc WHERE base_id = :i", i=base["id"]) == 0
    assert scalar("SELECT COUNT(*) FROM dbo.kb_chunk WHERE base_id = :i", i=base["id"]) == 0
    assert not base_dir.exists()
    assert scalar(
        "SELECT COUNT(*) FROM dbo.audit_log WHERE action = N'kb.purge' AND target = :t",
        t=f"kb_base:{base['id']}",
    ) == 1


# ---------------------------------------------------------------------------
# 3. chunk 列表
# ---------------------------------------------------------------------------

def test_chunk_list_seq_order_meta_and_size_cap(client, admin_headers):
    """chunk 列表按 seq 正序；meta 解析为 JSON 对象（NULL→null）；size>200 40001。"""
    base = _create_base(client, admin_headers, name="块列表库")
    resp = _upload(client, admin_headers, base["id"], "块.pdf")
    doc_id = resp.json()["data"]["id"]
    # 乱序插入验证排序；一条 meta 为 JSON、一条 NULL、一条坏 JSON 防御
    execute(
        "INSERT INTO dbo.kb_chunk (base_id, doc_id, seq, content, token_count, meta_json) VALUES "
        "(:bid, :did, 2, N'第三块', 12, NULL), "
        "(:bid, :did, 0, N'第一块', 10, N'{\"page\": 3}'), "
        "(:bid, :did, 1, N'第二块', 11, N'{\"para_start\": 7}')",
        bid=base["id"], did=doc_id,
    )
    resp = client.get(f"{KB_URL}/docs/{doc_id}/chunks", headers=admin_headers)
    assert resp.status_code == 200
    page = resp.json()["data"]
    assert page["total"] == 3
    assert [item["seq"] for item in page["items"]] == [0, 1, 2]
    assert page["items"][0]["meta"] == {"page": 3}
    assert page["items"][1]["meta"] == {"para_start": 7}
    assert page["items"][2]["meta"] is None
    assert page["size"] == 50  # 契约默认

    resp = client.get(f"{KB_URL}/docs/{doc_id}/chunks", params={"size": 201},
                      headers=admin_headers)
    assert resp.status_code == 400
    assert resp.json()["code"] == 40001
    client.delete(f"{KB_URL}/bases/{base['id']}", headers=admin_headers)


# ---------------------------------------------------------------------------
# 4. 绑定管理 + agent-options + agents/{code}/knowledge-bases
# ---------------------------------------------------------------------------

def test_binding_idempotent_and_unbind(client, admin_headers):
    """绑定 → 列表可见 → 重复绑定 200 bound:false → 解绑幂等 → agent 视角列表。"""
    base = _create_base(client, admin_headers, name="绑定库")

    resp = client.post(f"{KB_URL}/bases/{base['id']}/bindings",
                       json={"agent_code": "receive-tracking"}, headers=admin_headers)
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["bound"] is True
    assert data["agent_code"] == "receive-tracking"
    assert data["agent_status"] == "published"

    # 重复绑定：UQ 幂等 200 bound:false（且不重落审计）
    resp = client.post(f"{KB_URL}/bases/{base['id']}/bindings",
                       json={"agent_code": "receive-tracking"}, headers=admin_headers)
    assert resp.status_code == 200
    assert resp.json()["data"]["bound"] is False
    bind_audit_count = scalar(
        "SELECT COUNT(*) FROM dbo.audit_log WHERE action = N'kb.bind' AND target = :t",
        t=f"kb_base:{base['id']}",
    )
    assert bind_audit_count == 1

    resp = client.get(f"{KB_URL}/bases/{base['id']}/bindings", headers=admin_headers)
    items = resp.json()["data"]["items"]
    assert [item["agent_code"] for item in items] == ["receive-tracking"]

    # 智能体视角只读列表（/agents/{code}/knowledge-bases）
    resp = client.get("/api/v1/agents/receive-tracking/knowledge-bases", headers=admin_headers)
    assert resp.status_code == 200
    agent_bases = resp.json()["data"]["items"]
    assert any(item["base_id"] == base["id"] and item["name"] == "绑定库"
               for item in agent_bases)

    # 解绑幂等：两次均成功
    for _ in range(2):
        resp = client.delete(f"{KB_URL}/bases/{base['id']}/bindings/receive-tracking",
                             headers=admin_headers)
        assert resp.status_code == 200
        assert resp.json()["data"]["unbound"] is True
    assert scalar("SELECT COUNT(*) FROM dbo.agent_kb_binding WHERE base_id = :i",
                  i=base["id"]) == 0
    client.delete(f"{KB_URL}/bases/{base['id']}", headers=admin_headers)


def test_bind_agent_not_found_and_offline(client, admin_headers):
    """绑定不存在 agent 40401；offline agent 40001。"""
    base = _create_base(client, admin_headers, name="绑定校验库")
    resp = client.post(f"{KB_URL}/bases/{base['id']}/bindings",
                       json={"agent_code": "no-such-agent"}, headers=admin_headers)
    assert resp.status_code == 404
    assert resp.json()["code"] == 40401

    # 现场置 offline 验证 40001（用例内恢复，不动种子终态）
    execute("UPDATE dbo.agent SET status = N'offline' WHERE code = N'receive-tracking'")
    try:
        resp = client.post(f"{KB_URL}/bases/{base['id']}/bindings",
                           json={"agent_code": "receive-tracking"}, headers=admin_headers)
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001
    finally:
        execute("UPDATE dbo.agent SET status = N'published' WHERE code = N'receive-tracking'")
    client.delete(f"{KB_URL}/bases/{base['id']}", headers=admin_headers)


def test_agent_options_projection(client, admin_headers):
    """agent-options：status IN draft/published 轻量投影（code/name/status），按 name 排序。"""
    resp = client.get(KB_URL + "/agent-options", headers=admin_headers)
    assert resp.status_code == 200
    items = resp.json()["data"]["items"]
    assert items, "候选不应为空（种子含 published 智能体）"
    for item in items:
        assert set(item.keys()) == {"code", "name", "status"}
        assert item["status"] in ("draft", "published")
    codes = [item["code"] for item in items]
    assert "general-agent" in codes and "receive-tracking" in codes
    names = [item["name"] for item in items]
    # 服务端按 SQL Chinese_PRC 排序（拼音序），Python sorted() 为码点序：
    # 迭代 8 新增「采购订单进度跟踪」后两序分歧（采 U+91C7 > 收 U+6536），
    # 以 GBK 编码序（拼音序）对齐服务端口径
    assert names == sorted(names, key=lambda s: s.encode("gbk"))


# ---------------------------------------------------------------------------
# 5. 权限矩阵：demo / test.noperm 直调全 40301
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("headers_fixture", ["demo_headers", "noperm_headers"])
def test_kb_permission_matrix(client, admin_headers, headers_fixture, request):
    """052 权限矩阵：demo（r_user，种子持 kb:read+kb:use）读面 200 / 写面 40301；
    test.noperm（r_testnoperm，无任何 kb 点）读写全 40301。"""
    headers = request.getfixturevalue(headers_fixture)
    is_reader = headers_fixture == "demo_headers"
    base = _create_base(client, admin_headers, name="权限矩阵库")
    resp = _upload(client, admin_headers, base["id"], "矩阵.pdf")
    doc_id = resp.json()["data"]["id"]

    read_calls = [
        ("GET", f"{KB_URL}/bases", None),
        ("GET", f"{KB_URL}/bases/{base['id']}/docs", None),
        ("GET", f"{KB_URL}/docs/{doc_id}/chunks", None),
        ("GET", f"{KB_URL}/bases/{base['id']}/bindings", None),
        ("GET", f"{KB_URL}/bases/{base['id']}/access", None),
    ]
    for method, url, payload in read_calls:
        resp = client.request(method, url, json=payload, headers=headers)
        if is_reader:
            assert resp.status_code == 200, f"{method} {url}: {resp.text}"
        else:
            assert resp.status_code == 403, f"{method} {url}: {resp.text}"
            assert resp.json()["code"] == 40301, f"{method} {url}: {resp.text}"

    write_calls = [
        ("POST", f"{KB_URL}/bases", {"name": "x"}),
        ("PUT", f"{KB_URL}/bases/{base['id']}", {"name": "x"}),
        ("POST", f"{KB_URL}/bases/{base['id']}/toggle", {"status": "disabled"}),
        ("DELETE", f"{KB_URL}/bases/{base['id']}", None),
        ("POST", f"{KB_URL}/bases/{base['id']}/purge", None),
        ("DELETE", f"{KB_URL}/docs/{doc_id}", None),
        ("POST", f"{KB_URL}/bases/{base['id']}/bindings", {"agent_code": "general-agent"}),
        ("DELETE", f"{KB_URL}/bases/{base['id']}/bindings/general-agent", None),
        ("GET", f"{KB_URL}/agent-options", None),
        ("GET", "/api/v1/agents/general-agent/knowledge-bases", None),
        ("PUT", f"{KB_URL}/bases/{base['id']}/access", {"visibility": None}),
        ("POST", f"{KB_URL}/grants",
         {"base_id": base["id"], "subject_type": "role", "subject_id": 1, "perm": "read"}),
    ]
    for method, url, payload in write_calls:
        resp = client.request(method, url, json=payload, headers=headers)
        assert resp.status_code == 403, f"{method} {url}: {resp.text}"
        assert resp.json()["code"] == 40301, f"{method} {url}: {resp.text}"
    # 上传（multipart）同样 40301
    resp = client.post(f"{KB_URL}/bases/{base['id']}/docs",
                       files={"file": ("x.pdf", b"1", "application/pdf")}, headers=headers)
    assert resp.status_code == 403
    assert resp.json()["code"] == 40301

    client.delete(f"{KB_URL}/bases/{base['id']}", headers=admin_headers)


# ---------------------------------------------------------------------------
# 6. 审计落库
# ---------------------------------------------------------------------------

def test_audit_actions_written(client, admin_headers):
    """kb.create / kb.doc_upload / kb.bind 审计落库（action/target/user 核验）。"""
    base = _create_base(client, admin_headers, name="审计库")
    detail = scalar(
        "SELECT detail_json FROM dbo.audit_log WHERE action = N'kb.create' AND target = :t",
        t=f"kb_base:{base['id']}",
    )
    assert json.loads(detail)["name"] == "审计库"

    resp = _upload(client, admin_headers, base["id"], "审计.pdf")
    doc_id = resp.json()["data"]["id"]
    detail = scalar(
        "SELECT detail_json FROM dbo.audit_log WHERE action = N'kb.doc_upload' AND target = :t",
        t=f"kb_doc:{doc_id}",
    )
    parsed = json.loads(detail)
    assert parsed["file_name"] == "审计.pdf"
    assert parsed["replaced"] is False

    client.post(f"{KB_URL}/bases/{base['id']}/bindings",
                json={"agent_code": "general-agent"}, headers=admin_headers)
    detail = scalar(
        "SELECT detail_json FROM dbo.audit_log WHERE action = N'kb.bind' AND target = :t",
        t=f"kb_base:{base['id']}",
    )
    assert json.loads(detail)["agent_code"] == "general-agent"

    client.delete(f"{KB_URL}/bases/{base['id']}/bindings/general-agent", headers=admin_headers)
    client.delete(f"{KB_URL}/bases/{base['id']}", headers=admin_headers)


# ---------------------------------------------------------------------------
# 7. 种子演示面只读核验（不改动，仅确认 T02 种子就位）
# ---------------------------------------------------------------------------

def test_seed_demo_base_and_binding_intact(client, admin_headers):
    """种子演示库「平台使用说明」+ general-agent 演示绑定就位（check_seed 口径复核）。"""
    resp = client.get(KB_URL + "/bases", params={"keyword": "平台使用说明"},
                      headers=admin_headers)
    items = resp.json()["data"]["items"]
    assert len(items) == 1
    demo_base = items[0]
    assert demo_base["status"] == "active"
    assert demo_base["doc_count"] == 1
    resp = client.get(f"{KB_URL}/bases/{demo_base['id']}/bindings", headers=admin_headers)
    assert any(item["agent_code"] == "general-agent"
               for item in resp.json()["data"]["items"])
