"""M10 发布台 MCP stdio 薄壳（P2，功能设计报告最终版 §5）。

零新依赖：手写 JSON-RPC 2.0（换行分隔 JSON，对标应用内 mcp_server.py 口径——
严禁引 mcp SDK）。静态工具注册表（tools/list 零业务 import）；handler 懒加载
服务模块（DSH stdio 探测进程秒级通过）。工具 14 个：
  发布组 5：list_categories / app_publish / app_update / app_unpublish / app_list
  数据知识组 9：kb_search / kb_ingest / memory_save / memory_recall /
  ds_query / ds_views / doc_read / report_export / guard_check
每次 tools/call 落 tool_call_log 一行（统计大屏数据源）。
运行：python -m app.mcp_stdio（stdio 由 DSH 宿主拉起；cwd=包根）。
"""
from __future__ import annotations

import json
import os
import sys
import time
import traceback

PROTOCOL_VERSION = "2025-06-18"
SERVER_NAME = "m10-publisher"

SERVER_INSTRUCTIONS = (
    "M10 发布台工具面（制造业 ERP 伴侣）。常用流："
    "① 取数 ds_query(datasource_id 缺省=首个可用（非 error）数据源；datasource='warehouse' 直接查 API 落库表，SELECT-only ≤200 行)；"
    "② 本地文档 doc_read(path 绝对路径，offset 续读)；"
    "③ 知识检索 kb_search(query, base_ids 缺省全部)；"
    "④ 发布产物 app_publish(kind: agent=传 prompt_preset；webapp/app/board=传 html 或 html_path（单文件 ≤2MB，大页面推荐路径入参），"
    "category_code 用 list_categories 查询匹配，匹配不上自动落未分类；可选 data/data_path=JSON 快照 ≤1MB 落数据文件)；"
    "⑤ 交付 report_export(列+行 → html/xlsx/docx/pptx 落盘返回绝对路径，配 present 交付)；"
    "⑥ 写操作自动过守闸（forbidden 拒绝；prompt 需带 confirm=true 重试），守闸前可 guard_check 预查。"
    "维护用 app_list/app_update/app_unpublish。"
    "数据刷新约定：webapp/app/board 页面与数据解耦——发布台在打开 /webapp/{id} 时自动注入数据脚本与 30s 版本轮询"
    "（水位变化自动刷新），生成的 HTML 只需读 M10_DATA_FILES['data']（形状 {meta, data:<载荷>}）渲染，无需自建轮询；"
    "数据更新三条路：① 定时采集任务（详情抽屉「自动刷新」区，ERP SQL）② API 落库（api_tables 看表 → api_query 查 → "
    "api_sync(job_code) 现场刷新；warehouse 也已注册为 code=warehouse 的数据源，ds_query(datasource='warehouse') 同效）"
    "③ 会话 ds_query/api_query 提数后 app_update(entry_id, data=新JSON)。"
)
SERVER_VERSION = "1.0.0"

# ---------------------------------------------------------------------------
# 静态工具注册表（tools/list 不触发任何业务 import）
# ---------------------------------------------------------------------------

def _schema(props: dict, required: list) -> dict:
    return {"type": "object", "properties": props, "required": required}


TOOLS = [
    {"name": "list_categories", "description": "列出发布台全部分类（code/name/条目计数），供发布时匹配目标分类",
     "inputSchema": _schema({}, [])},
    {"name": "app_publish", "description": "发布智能体/小程序/应用/数据大屏到发布台（三写事务：内容+上架+日志）。kind=agent 时传 prompt_preset；其余传 html 或 html_path（大页面推荐路径），可选 data/data_path=数据快照（JSON ≤1MB，页面经 /latest+/files/data 动态消费）。写操作过守闸：prompt 档需带 confirm=true 重试",
     "inputSchema": _schema({
         "kind": {"type": "string", "enum": ["agent", "webapp", "app", "board"]},
         "title": {"type": "string"},
         "description": {"type": "string"},
         "category_code": {"type": "string", "description": "目标分类 code；不匹配落未分类"},
         "html": {"type": "string", "description": "kind≠agent 时与 html_path 二选一；单文件 HTML ≤2MB"},
         "html_path": {"type": "string", "description": "单文件 HTML 的绝对路径（≤2MB；大页面推荐，避免整页塞进工具参数）"},
         "prompt_preset": {"type": "array", "items": {"type": "string"}, "description": "kind=agent 时的启动提示词列表"},
         "welcome_prompt": {"type": "string"},
         "icon_svg": {"type": "string"},
         "data": {"type": "object", "description": "数据快照（JSON 对象/数组，≤1MB）：存为 webapp_file[data]，页面 fetch /webapp/{id}/files/data 注入 M10_DATA_FILES['data'] 渲染，数据与 HTML 解耦"},
         "data_path": {"type": "string", "description": "数据快照 JSON 文件的绝对路径（≤1MB；与 data 二选一）"},
         "confirm": {"type": "boolean", "description": "守闸 prompt 档的确认标记；缺省 false，需确认时工具会报 409 提示重试"},
     }, ["kind", "title"])},
    {"name": "app_update", "description": "更新发布条目（元数据；html/html_path=重发快照；data/data_path=只刷数据快照不动 HTML——DSH 会话定时提数更新的推荐方式）",
     "inputSchema": _schema({
         "entry_id": {"type": "integer"},
         "title": {"type": "string"}, "description": {"type": "string"},
         "category_code": {"type": "string"}, "icon_svg": {"type": "string"},
         "sort": {"type": "integer"}, "html": {"type": "string"},
         "html_path": {"type": "string", "description": "单文件 HTML 绝对路径（≤2MB；与 html 二选一）"},
         "data": {"type": "object", "description": "数据快照（JSON ≤1MB）：仅 webapp/app/board 有效；HTML 不变，/latest 版本水位前跳，在线页面自动感知"},
         "data_path": {"type": "string", "description": "数据快照 JSON 文件绝对路径（≤1MB；与 data 二选一）"},
         "status": {"type": "string", "enum": ["published", "disabled"]},
         "confirm": {"type": "boolean", "description": "守闸 prompt 档的确认标记"},
     }, ["entry_id"])},
    {"name": "app_unpublish", "description": "下架发布条目（可恢复）",
     "inputSchema": _schema({"entry_id": {"type": "integer"},
                             "confirm": {"type": "boolean", "description": "守闸 prompt 档的确认标记"}}, ["entry_id"])},
    {"name": "app_list", "description": "列出发布条目（kind/category/status/q 过滤）",
     "inputSchema": _schema({
         "kind": {"type": "string"}, "category": {"type": "string"},
         "status": {"type": "string", "enum": ["published", "disabled"]},
         "q": {"type": "string"},
     }, [])},
    {"name": "kb_search", "description": "知识库检索（FTS+向量双闸；模型未就绪自动降级关键词）。base_ids 缺省=全部库",
     "inputSchema": _schema({
         "query": {"type": "string"},
         "base_ids": {"type": "array", "items": {"type": "integer"}},
         "top_k": {"type": "integer", "default": 6},
     }, ["query"])},
    {"name": "kb_ingest", "description": "知识库单文档直灌（同步解析入库；file_text+filename 或 base_id 指定）",
     "inputSchema": _schema({
         "title": {"type": "string"},
         "file_text": {"type": "string"},
         "filename": {"type": "string", "default": "ingest.md"},
         "base_id": {"type": "integer"},
     }, ["title", "file_text"])},
    {"name": "memory_save", "description": "保存长期记忆（0.9 相似去重）",
     "inputSchema": _schema({"content": {"type": "string"}}, ["content"])},
    {"name": "memory_recall", "description": "检索长期记忆（cosine≥0.35 top5）",
     "inputSchema": _schema({"query": {"type": "string"}, "top_k": {"type": "integer", "default": 5}},
                            ["query"])},
    {"name": "ds_query", "description": "数据源只读 SQL 查询（多方言；SELECT only，限 200 行）。datasource 可传 code（如 warehouse / erp-main），比 id 稳",
     "inputSchema": _schema({
         "datasource": {"type": "string", "description": "数据源 code（推荐）或 id 字符串；warehouse=API 落库表"},
         "datasource_id": {"type": "integer", "description": "数据源 id；缺省=首个数据源"},
         "sql": {"type": "string", "description": "只读 SELECT"},
         "max_rows": {"type": "integer", "default": 200},
     }, ["sql"])},
    {"name": "ds_views", "description": "列出某数据源已注册视图（含列摘要）",
     "inputSchema": _schema({"datasource_id": {"type": "integer"}}, ["datasource_id"])},
    {"name": "api_tables", "description": "列出 API 落库表（warehouse）：表名/行数/列数/最近同步/归属作业与连接",
     "inputSchema": _schema({"conn_code": {"type": "string", "description": "只看某连接 code 的表；缺省全部"}}, [])},
    {"name": "api_sync", "description": "立即执行一次 API 同步作业（拉 JSON → 落 warehouse 表），返回行数/耗时/截断标记",
     "inputSchema": _schema({
         "job_code": {"type": "string", "description": "作业 code（api_sync_job.code）"},
         "job_id": {"type": "integer"},
     }, [])},
    {"name": "api_query", "description": "warehouse 只读 SQL 查询（SELECT only，限 200 行）——API 落库表专用，无需数据源 id",
     "inputSchema": _schema({
         "sql": {"type": "string"},
         "max_rows": {"type": "integer", "default": 200},
     }, ["sql"])},
    {"name": "doc_read", "description": "本地文档解析读取（pdf/docx/xlsx/md/txt；offset 分页续读）",
     "inputSchema": _schema({
         "path": {"type": "string"},
         "offset": {"type": "integer", "default": 0},
         "limit": {"type": "integer", "default": 4000, "description": "本次返回字符数上限"},
     }, ["path"])},
    {"name": "report_export", "description": "表格数据导出为 html/xlsx/docx/pptx 文件（落 work/exports，返回绝对路径供 present）",
     "inputSchema": _schema({
         "title": {"type": "string"},
         "columns": {"type": "array", "items": {"type": "object"}},
         "rows": {"type": "array", "items": {"type": "array"}},
         "fmt": {"type": "string", "enum": ["html", "xlsx", "docx", "pptx"], "default": "xlsx"},
     }, ["title", "columns", "rows", "fmt"])},
    {"name": "guard_check", "description": "写操作守闸（forbidden>prompt>allow 规则判定，数据面写闸）",
     "inputSchema": _schema({
         "scene_code": {"type": "string", "default": "chat"},
         "action": {"type": "string", "description": "create/update/delete/query 等"},
         "table_name": {"type": "string", "description": "目标表或资源，'*' 通配规则可命中"},
     }, ["action", "table_name"])},
]

# ---------------------------------------------------------------------------


from sqlalchemy import text as _t  # noqa: E402  （resources 处理器用）


def _db():
    from app.core.database import SessionLocal
    return SessionLocal()


def _log_call(tool: str, ok: bool, ms: int, source: str = "mcp") -> None:
    try:
        from sqlalchemy import text as _t
        from app.core.database import SessionLocal as _S
        db = _S()
        db.execute(_t("INSERT INTO tool_call_log (tool, ok, ms, source) VALUES (:t, :ok, :ms, :src)"),
                   {"t": tool, "ok": 1 if ok else 0, "ms": ms, "src": source})
        db.commit()
        db.close()
    except Exception:
        pass  # 计量失败不影响工具结果


# ---------------------------------------------------------------------------
# handlers（懒加载；入参 args 为 dict，返回 data dict 或 str）
# ---------------------------------------------------------------------------

def h_list_categories(args):
    from app.core.database import SessionLocal
    from app.models.catalog import AppCategory, AppEntry
    from sqlalchemy import select
    db = SessionLocal()
    try:
        cats = db.scalars(select(AppCategory).where(AppCategory.tenant_id == 1)
                          .order_by(AppCategory.sort, AppCategory.id)).all()
        entries = db.scalars(select(AppEntry).where(
            AppEntry.tenant_id == 1, AppEntry.publish_status == "published")).all()
        counts: dict = {}
        for e in entries:
            counts[int(e.category_id)] = counts.get(int(e.category_id), 0) + 1
        items = [{"code": c.code, "name": c.name, "id": int(c.id),
                  "count": counts.get(int(c.id), 0)} for c in cats]
        items.append({"code": "none", "name": "未分类", "id": None,
                      "count": sum(1 for e in entries if int(e.category_id) not in {int(c.id) for c in cats})})
        return {"categories": items}
    finally:
        db.close()


def h_app_publish(args):
    from app.core.database import SessionLocal
    from app.services import publish_service
    db = SessionLocal()
    try:
        out = publish_service.publish(
            db, kind=args.get("kind"), title=args.get("title"),
            description=args.get("description"), category_code=args.get("category_code"),
            html=args.get("html"), html_path=args.get("html_path"),
            prompt_preset=args.get("prompt_preset"),
            welcome_prompt=args.get("welcome_prompt"), icon_svg=args.get("icon_svg"),
            data=args.get("data"), data_path=args.get("data_path"),
            confirm=bool(args.get("confirm")), actor="dsh",
        )
        return {"published": True, "entry": out,
                "gallery_url": "http://127.0.0.1:8010/",
                "hint": "已在发布台画廊可见；可在 DSH 会话继续用 app_list/app_update 维护"}
    finally:
        db.close()


def h_app_update(args):
    from app.core.database import SessionLocal
    from app.services import publish_service
    db = SessionLocal()
    try:
        return publish_service.update_entry(
            db, int(args["entry_id"]), title=args.get("title"),
            description=args.get("description"), category_code=args.get("category_code"),
            icon_svg=args.get("icon_svg"), sort=args.get("sort"),
            html=args.get("html"), html_path=args.get("html_path"),
            data=args.get("data"), data_path=args.get("data_path"),
            status=args.get("status"), confirm=bool(args.get("confirm")), actor="dsh")
    finally:
        db.close()


def h_app_unpublish(args):
    from app.core.database import SessionLocal
    from app.services import publish_service
    db = SessionLocal()
    try:
        return publish_service.unpublish(db, int(args["entry_id"]),
                                         confirm=bool(args.get("confirm")), actor="dsh")
    finally:
        db.close()


def h_app_list(args):
    from app.core.database import SessionLocal
    from app.services import publish_service
    db = SessionLocal()
    try:
        return publish_service.list_entries(
            db, kind=args.get("kind"), category=args.get("category"),
            status=args.get("status"), q=args.get("q"))
    finally:
        db.close()


def h_kb_search(args):
    from app.core.database import SessionLocal
    from app.services import kb_search_service
    db = SessionLocal()
    try:
        base_ids = args.get("base_ids")
        if not base_ids:
            from app.models.kb import KbBase
            base_ids = [int(b.id) for b in db.scalars(
                __import__("sqlalchemy", fromlist=["select"]).select(KbBase).where(KbBase.tenant_id == 1)).all()]
        result = kb_search_service.search(db, base_ids, args["query"], top_k=int(args.get("top_k") or 6))
        from dataclasses import asdict
        return {"results": asdict(result)}
    finally:
        db.close()


def h_kb_ingest(args):
    from app.core.database import SessionLocal
    from app.services import kb_service
    db = SessionLocal()
    try:
        base_id = args.get("base_id")
        if not base_id:
            from app.models.kb import KbBase
            from sqlalchemy import select
            b = db.scalar(select(KbBase).where(KbBase.tenant_id == 1).order_by(KbBase.id))
            if b is None:
                raise RuntimeError("知识库为空：请先在发布台『知识库』页新建库")
            base_id = int(b.id)
        fname = args.get("filename") or "ingest.md"
        data = (args.get("file_text") or "").encode("utf-8")
        out = kb_service.upload_doc(db, int(base_id), fname, data, 1, "mcp")
        # 2026-12-02: 先提交再解析——同步解析在独立 Session 里按 id 认领,
        # 未提交时认领必失败, 文档会永久停在 pending
        db.commit()
        from app.api.v1.kb import _process_doc_sync
        _process_doc_sync(int(out["id"]))
        from app.models.kb import KbDoc
        doc = db.get(KbDoc, int(out["id"]))
        return {
            "ingested": True,
            "doc_id": int(out["id"]),
            "base_id": int(base_id),
            "parse_status": getattr(doc, "parse_status", None),
            "chunk_count": getattr(doc, "chunk_count", 0),
        }
    finally:
        db.close()


def h_memory_save(args):
    from app.core.database import SessionLocal
    from app.services import chat_memory_service
    db = SessionLocal()
    try:
        out = chat_memory_service.remember(1, 1, None, args["content"])
        return {"saved": True, "item": out}
    finally:
        db.close()


def h_memory_recall(args):
    from app.core.database import SessionLocal
    from app.services import chat_memory_service
    db = SessionLocal()
    try:
        rows = chat_memory_service.recall(db, 1, 1, args["query"], int(args.get("top_k") or 5))
        return {"memories": rows}
    finally:
        db.close()


def h_ds_query(args):
    from sqlalchemy import text as sa_text
    from app.core.database import SessionLocal
    from app.models.datasource import Datasource
    from app.services.datasource_engine import engine_registry
    from sqlalchemy import select
    db = SessionLocal()
    try:
        sql = (args.get("sql") or "").strip()
        low = sql.lower().lstrip()
        if not low.startswith("select"):
            raise RuntimeError("ds_query 仅允许 SELECT（写操作走应用发布/guard 流程）")
        max_rows = int(args.get("max_rows") or 200)
        ref = str(args.get("datasource") or "").strip()
        # P0-1（现场报告 2026-12-11）：warehouse 的 datasource 行此前只由
        # POST /api-connections/warehouse 手动注册创建，工具说明却宣称
        # ds_query(datasource='warehouse') 同效——当日 8 次 MCP 失败全集中于此。
        # 改为直接路由到落库查询（与 api_query 同源，零依赖 datasource 行）。
        if ref.lower() == "warehouse":
            from app.services import api_sync_service as _api
            out = _api.query_warehouse(sql, max_rows)
            return {"columns": out["columns"], "rows": out["rows"], "row_count": out["row_count"],
                    "datasource": "本地数据仓库（API 落库）", "datasource_code": "warehouse"}
        ds = None
        if ref:
            if ref.isdigit():
                ds = db.get(Datasource, int(ref))
            else:
                ds = db.scalar(select(Datasource).where(
                    Datasource.tenant_id == 1, Datasource.code == ref))
            if ds is None:
                raise RuntimeError(f"数据源 {ref} 不存在：可用 api_tables 看 API 落库表，或在发布台『数据源』页确认 code")
        else:
            ds_id = args.get("datasource_id")
            # P0-2（现场报告 2026-12-11）：缺省曾直接取 id 最小行（现场恒为不可达的
            # erp-main），每次取数都先撞一次 IM002。跳过 status='error' 的源。
            ds = db.get(Datasource, int(ds_id)) if ds_id else db.scalar(
                select(Datasource).where(Datasource.tenant_id == 1,
                                         Datasource.status != "error").order_by(Datasource.id))
        if ds is None:
            raise RuntimeError(
                "没有可用数据源（其余数据源均不可达：本机可能未安装 SQL Server ODBC 驱动，"
                "请安装 msodbcsql17/18 后到发布台『数据源』页重新测试）；"
                "API 落库数据请用 api_tables / api_query 查询")
        if ds.type == "api":
            raise RuntimeError(f"数据源 {ds.code} 是 API 连接（无 SQL 面）：查落库数据请用 api_query 或 warehouse 数据源")
        eng = engine_registry.get_engine(ds)
        try:
            with eng.connect() as conn:
                result = conn.execute(sa_text(sql))
                cols = list(result.keys())
                rows = [[None if v is None else (str(v) if not isinstance(v, (int, float, str, bool)) else v)
                         for v in r] for r in result.fetchmany(max_rows)]
        except Exception as exc:
            # P0-2：驱动级 IM002 原样透传过 5 次，模型与用户都看不懂——翻译成人话并给
            # 替代路径；其它驱动错误保持原样抛出。
            if "IM002" in str(exc):
                raise RuntimeError(
                    "本机未安装 Microsoft ODBC Driver for SQL Server（IM002）。"
                    "安装 msodbcsql17 或 18 后，到发布台『数据源』页重新测试该连接；"
                    "本次查询未执行。API 落库数据可用 api_tables / api_query 查询。") from exc
            raise
        return {"columns": cols, "rows": rows, "row_count": len(rows), "datasource": ds.name,
                "datasource_code": ds.code}
    finally:
        db.close()


def h_api_tables(args):
    from app.core.database import SessionLocal
    from app.models.datasource import Datasource
    from app.services import api_sync_service as api
    db = SessionLocal()
    try:
        data = api.tables(db)
        items = data["items"]
        code = str(args.get("conn_code") or "").strip()
        if code:
            ds = db.query(Datasource).filter(Datasource.code == code).first()
            if ds is None:
                raise RuntimeError(f"API 连接 {code} 不存在")
            ids = {int(j["id"]) for j in api.list_jobs(db, datasource_id=int(ds.id))["items"]}
            items = [t for t in items if t.get("job_id") in ids]
        return {"items": items, "row_total": sum(int(t["rows"]) for t in items),
                "db_path": data["db_path"], "hint": "api_query(sql) 直接查这些表；api_sync(job_code) 现场刷新"}
    finally:
        db.close()


def h_api_sync(args):
    from app.core.database import SessionLocal
    from app.services import api_sync_service as api
    from sqlalchemy import select
    from app.models.api_sync import ApiSyncJob
    db = SessionLocal()
    try:
        job_id = args.get("job_id")
        job = None
        if job_id:
            job = db.get(ApiSyncJob, int(job_id))
        elif args.get("job_code"):
            job = db.scalar(select(ApiSyncJob).where(
                ApiSyncJob.tenant_id == 1, ApiSyncJob.code == str(args["job_code"]).strip()))
        if job is None:
            raise RuntimeError("作业不存在：用 api_tables 看 job_code")
        out = api.run_job(db, int(job.id), trigger="manual")
        out["job_code"] = job.code
        out["target_table"] = job.target_table
        return out
    finally:
        db.close()


def h_api_query(args):
    from app.services import api_sync_service as api
    sql = (args.get("sql") or "").strip()
    if not sql.lower().lstrip().startswith("select"):
        raise RuntimeError("api_query 仅允许 SELECT（warehouse 只读面）")
    return api.query_warehouse(sql, int(args.get("max_rows") or 200))


def h_ds_views(args):
    from app.core.database import SessionLocal
    from app.models.datasource import DatasourceView
    from sqlalchemy import select
    db = SessionLocal()
    try:
        rows = db.scalars(select(DatasourceView).where(
            DatasourceView.tenant_id == 1,
            DatasourceView.datasource_id == int(args["datasource_id"]),
            DatasourceView.status == "active")).all()
        return {"views": [{"id": int(v.id), "name": v.view_name, "display": v.display_name,
                           "status": v.status} for v in rows]}
    finally:
        db.close()


def h_doc_read(args):
    path = args["path"]
    if not os.path.isabs(path):
        raise RuntimeError("path 须为绝对路径")
    ext = os.path.splitext(path)[1].lower().lstrip(".")
    with open(path, "rb") as f:
        data = f.read()
    from app.services import kb_parsers
    result = kb_parsers.parse_document(ext, data)
    text = getattr(result, "text", None) or str(result)
    offset = int(args.get("offset") or 0)
    limit = int(args.get("limit") or 4000)
    chunk = text[offset:offset + limit]
    return {"path": path, "total_chars": len(text), "offset": offset,
            "returned": len(chunk), "has_more": offset + limit < len(text),
            "text": chunk}


def h_report_export(args):
    from pathlib import Path
    from app.services import artifact_export
    title = args.get("title") or "export"
    fmt = (args.get("fmt") or "xlsx").lower()
    data = {"title": title, "columns": args.get("columns") or [],
            "rows": args.get("rows") or [], "total": len(args.get("rows") or []),
            "truncated": False}
    render = {"html": artifact_export._render_html, "xlsx": artifact_export._render_xlsx,
              "docx": artifact_export._render_docx, "pptx": artifact_export._render_pptx}.get(fmt)
    if render is None:
        raise RuntimeError(f"不支持的格式：{fmt}")
    blob = render(data)
    out_dir = Path(os.environ.get("M10_EXPORTS_DIR", "work/exports"))
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = artifact_export._safe_stem(title)
    ext = {"html": "html", "xlsx": "xlsx", "docx": "docx", "pptx": "pptx"}[fmt]
    out_path = out_dir / f"{stem}_{int(time.time())}.{ext}"
    out_path.write_bytes(blob)
    return {"exported": True, "path": str(out_path.resolve()), "bytes": len(blob),
            "hint": "用 present 交付该文件；cwd 不在此目录时以返回的绝对路径为准"}


def h_guard_check(args):
    from app.core.database import SessionLocal
    from app.services import command_policy
    db = SessionLocal()
    try:
        decision = command_policy.decide(
            db,
            scene_code=args.get("scene_code") or "chat",
            # 注意键名：command_policy._preview_dims 读 "action"/"table"——此前传
            # "table_name" 导致维度恒通配兜底，规则匹配失真（2026-12-11 发现）
            preview={"action": args.get("action"), "table": args.get("table_name")},
            session_id=None,
        )
        return {"decision": decision,
                "hint": "forbidden=禁止执行；prompt=需用户确认；allow=放行"}
    finally:
        db.close()


HANDLERS = {
    "list_categories": h_list_categories,
    "app_publish": h_app_publish,
    "app_update": h_app_update,
    "app_unpublish": h_app_unpublish,
    "app_list": h_app_list,
    "kb_search": h_kb_search,
    "kb_ingest": h_kb_ingest,
    "memory_save": h_memory_save,
    "memory_recall": h_memory_recall,
    "ds_query": h_ds_query,
    "ds_views": h_ds_views,
    "api_tables": h_api_tables,
    "api_sync": h_api_sync,
    "api_query": h_api_query,
    "doc_read": h_doc_read,
    "report_export": h_report_export,
    "guard_check": h_guard_check,
}


# ---------------------------------------------------------------------------
# JSON-RPC stdio 循环
# ---------------------------------------------------------------------------

def _write(msg: dict) -> None:
    global _proto_out
    if _proto_out is None:
        _proto_out = sys.stdout.buffer  # main 未接管时（防御）
    line = json.dumps(msg, ensure_ascii=True) + "\n"
    _proto_out.write(line.encode("utf-8", errors="backslashreplace"))
    _proto_out.flush()


def _result(req_id, data):
    _write({"jsonrpc": "2.0", "id": req_id, "result": {"content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False)}]}})


def _error(req_id, code: int, message: str):
    _write({"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}})


def main() -> int:
    global _proto_out
    _proto_out = sys.stdout.buffer  # 协议句柄先行保存
    sys.stdout = sys.stderr         # 第三方库 print/logging 全部改道 stderr
    for raw in sys.stdin:
        raw = raw.strip()
        if not raw:
            continue
        try:
            msg = json.loads(raw)
        except ValueError:
            continue
        method = msg.get("method", "")
        req_id = msg.get("id")
        is_req = req_id is not None
        if method == "initialize":
            _write({"jsonrpc": "2.0", "id": req_id, "result": {
                "protocolVersion": msg.get("params", {}).get("protocolVersion") or PROTOCOL_VERSION,
                "capabilities": {"tools": {}, "resources": {"subscribe": False, "listChanged": False}},
                "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                "instructions": SERVER_INSTRUCTIONS,
            }})
        elif method == "notifications/initialized":
            pass
        elif method == "ping":
            if is_req:
                _write({"jsonrpc": "2.0", "id": req_id, "result": {}})
        elif method == "resources/list":
            if is_req:
                db = _db()
                try:
                    rows = db.execute(_t("SELECT id, file_name FROM kb_doc WHERE tenant_id = 1 AND is_active = 1 ORDER BY id")).all()
                    _write({"jsonrpc": "2.0", "id": req_id, "result": {"resources": [
                        {"uri": f"m10://kb/{r[0]}", "name": r[1] or f"kb-doc-{r[0]}",
                         "mimeType": "text/plain", "description": "M10 知识库文档"} for r in rows]}})
                except Exception as exc:
                    _error(req_id, -32000, f"{type(exc).__name__}: {exc}")
                finally:
                    db.close()
        elif method == "resources/read":
            if is_req:
                uri = (msg.get("params") or {}).get("uri", "")
                try:
                    doc_id = int(uri.rsplit("/", 1)[-1])
                except ValueError:
                    _error(req_id, -32002, f"无效资源 URI：{uri}")
                    continue
                db = _db()
                try:
                    rows = db.execute(_t(
                        "SELECT content FROM kb_chunk WHERE tenant_id = 1 AND doc_id = :did ORDER BY id"), {"did": doc_id}).all()
                    sep = chr(10) * 2
                    body = sep.join(r[0] for r in rows if r[0])
                    _write({"jsonrpc": "2.0", "id": req_id, "result": {"contents": [
                        {"uri": uri, "mimeType": "text/plain", "text": body or ""}]}})
                except Exception as exc:
                    _error(req_id, -32000, f"{type(exc).__name__}: {exc}")
                finally:
                    db.close()
        elif method == "tools/list":
            if is_req:
                _write({"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}})
        elif method == "tools/call":
            params = msg.get("params") or {}
            name = params.get("name", "")
            args = params.get("arguments") or {}
            t0 = time.time()
            handler = HANDLERS.get(name)
            if handler is None:
                if is_req:
                    _error(req_id, -32602, f"未知工具：{name}")
                continue
            try:
                data = handler(args)
                _log_call(name, True, int((time.time() - t0) * 1000))
                if is_req:
                    _result(req_id, data)
            except Exception as exc:  # noqa: BLE001 —— 错误回传宿主，不吞
                _log_call(name, False, int((time.time() - t0) * 1000))
                traceback.print_exc(file=sys.stderr)
                if is_req:
                    _error(req_id, -32000, f"{type(exc).__name__}: {exc}")
        elif is_req:
            _error(req_id, -32601, f"未知方法：{method}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
