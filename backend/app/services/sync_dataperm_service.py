"""数据权限同步服务（迭代 15 / 数据权限同步批次；032 方案制改版）：星空授权派生每用户
可查表/字段 + 生成用户数据源，按方案（sync_dataperm_scheme）组织多系统接入。

派生链路（六轮账套探针实证，AIS 账套库直读，只读会话）：
- 用户→角色：T_SEC_USERROLEMAP.FDETAILID = 星空用户内码(sys_user.ext_id) → FROLEID
  （中文名 T_SEC_ROLE_L，FLOCALEID=2052）；
- 功能授权：T_SEC_FUNCPERMISSION（FROLEID → FOBJECTTYPEID=业务对象 FormId，
  FFORBIDSTATUS<>'B'）+ T_SEC_FUNCPERMISSIONENTRY（授权项名称 T_SEC_PERMISSIONITEM_L、
  FDATARULE → 数据规则）；
- 字段授权：T_SEC_FIELDPERMISSION + T_SEC_FIELDPERMISSIONENTRY（FFIELDKEY + FVIEW/FEDIT）；
- 数据规则：T_SEC_DATARULE（FXML 内 <FilterString>）；
- FormId→物理表：T_META_OBJECTTYPE.FKERNELXML 内 <TableName> 元素（报表/动态表单无物理表）。

M10 CLOUD 派生链（035 内置方案，六轮实证 M10CloudBH 业务账套库直读，只读会话）：
- 功能授权：BR_UserRights（FUser=源系统用户名，非内码；FZTDB='01'=账套）→ B_FuncList
  （FNumber=页面码，FName=页面名，缺页码不算错）；
- 数据授权：B_DataSourceList（FNumber=页面码带 '-2'/'-3'/'@…@' 变体，FSQL=页面取数
  SELECT）→ 归一化页面码（剥 @、取 '-' 前段）前缀匹配后解析 FSQL：
  物理表=FROM/JOIN 后标识符（滤 SQL 关键字，大小写归一去重）；
  字段=顶层 SELECT 投影 AS 别名（剥括号后按逗号分段，滤类型/关键字）；
  无字段级授权元数据表（M10 CLOUD 字段口径=页面 SQL 输出列）；
- 账套数据源识别：MSSQL 数据源逐个探测三授权表齐备（BR_UserRights/B_FuncList/
  B_DataSourceList），进程内缓存 ds_id 短路；无管理中心映射（同 k3 的 acct_id 级）；
- 生成数据源 code：内置 m10cloud=m10perm-<源系统内码>，凭据重组自探测命中的账套数据源。

红线：
- 账套库零自拼业务 SQL：全部元数据字典查询，参数化（IN 展开），表/列名硬编码白名单；
- 账套数据源自动识别三级：启用星空接入程序 acct_id → 管理中心库 T_BAS_DATACENTER 映射
  账套库名（精确匹配数据源 database_name）→ 兜底探测三安全表齐备
  （T_SEC_USER/T_SEC_USERROLEMAP/T_META_OBJECTTYPE，仅含 T_SEC_USER 的库如管理中心副本会误判）；
  进程内缓存 ds_id 短路；
- 方案制（032）：派生对象=source=方案编码的平台用户；datasource 型方案派生前须通过
  该数据源安全表探测，缺表=「该系统权限表尚未分析接入」（非星空系统需先分析权限表）；
- 生成用户数据源复用 datasource_service.create_datasource（DPAPI 加密、审计、code 唯一），
  code：内置 k3cloud=k3perm-<星空内码>，datasource 型=k3perm-<方案编码>-<内码>；
  每用户一个；重复点击=更新备注（regenerate）；
- 账套凭据零接触：仅内存重组 conn JSON，不落日志/审计/回显。
"""
from __future__ import annotations

import html
import logging
import re
from types import SimpleNamespace
from typing import Any, Callable, Dict, List, Optional

from sqlalchemy import bindparam, select, text as sa_text
from sqlalchemy.orm import Session

from app.core.database import utcnow
from app.core.errors import BizCode, BizError
from app.models.datasource import Datasource
from app.models.rbac import SysUser
from app.models.sync import SyncDatapermScheme, SyncScheme
from app.schemas.datasource import DatasourceIn
from app.services import datasource_service
from app.services.audit_service import write_audit
from app.services.datasource_engine import engine_registry

logger = logging.getLogger(__name__)

_DS_CODE_PREFIX = "k3perm-"
_M10_DS_CODE_PREFIX = "m10perm-"

# 测试注入点（生产恒 None）：账套数据源定位 / 星空快照拉取 / M10 数据源定位 / M10 快照拉取
account_ds_override: Optional[Callable[[Session], Datasource]] = None
k3_snapshot_override: Optional[
    Callable[[Session, Datasource, List[int]], Dict[int, Dict[str, Any]]]
] = None
m10_ds_override: Optional[Callable[[Session], Datasource]] = None
m10_snapshot_override: Optional[
    Callable[[Session, Datasource, List[str]], Dict[str, Dict[str, Any]]]
] = None


# ---------------------------------------------------------------------------
# 账套数据源识别
# ---------------------------------------------------------------------------

_account_probe_sql = sa_text(
    "SELECT COUNT(*) FROM sys.tables WHERE name IN "
    "('T_SEC_USER', 'T_SEC_USERROLEMAP', 'T_META_OBJECTTYPE')"
)
_acct_db_sql = sa_text("SELECT FDATABASENAME FROM T_BAS_DATACENTER WHERE FDATACENTERID = :acct")
_cached_account_ds_id: Optional[int] = None


def _probe_account_tables(ds: Datasource) -> bool:
    try:
        eng = engine_registry.get_engine(ds)
        with eng.connect() as conn:
            return int(conn.execute(_account_probe_sql).scalar() or 0) == 3
    except Exception:  # noqa: BLE001（不可达/无权限的数据源逐个跳过）
        return False


def _resolve_acct_db_name(db: Session) -> Optional[str]:
    """启用星空接入程序的 acct_id → 管理中心库 T_BAS_DATACENTER → 账套库名（查不到返回 None）。"""
    from app.services import k3_user_sync

    try:
        connector = k3_user_sync._load_connector(db)
        acct_id = (connector.acct_id or "").strip()
    except Exception:  # noqa: BLE001（未配置接入程序时退回探测口径）
        return None
    if not acct_id:
        return None
    rows = (
        db.scalars(
            select(Datasource)
            .where(Datasource.tenant_id == 1, Datasource.type == "mssql")
            .order_by(Datasource.id)
        ).all()
    )
    for ds in rows:
        try:
            eng = engine_registry.get_engine(ds)
            with eng.connect() as conn:
                name = conn.execute(_acct_db_sql, {"acct": acct_id}).scalar()
                if name:
                    return str(name).strip()
        except Exception:  # noqa: BLE001
            continue
    return None


def _resolve_account_ds(db: Session) -> Datasource:
    """自动识别星空账套数据源：接入程序 acct_id 映射库名优先，否则三安全表齐备者兜底（缓存 ds_id 短路）。"""
    global _cached_account_ds_id
    cands = list(
        db.scalars(
            select(Datasource)
            .where(Datasource.tenant_id == 1, Datasource.type == "mssql")
            .order_by(Datasource.id)
        ).all()
    )
    if _cached_account_ds_id is not None:
        for ds in cands:
            if ds.id == _cached_account_ds_id and _probe_account_tables(ds):
                return ds
        _cached_account_ds_id = None
    acct_db = _resolve_acct_db_name(db)
    if acct_db:
        for ds in cands:
            if (ds.database_name or "").strip().lower() == acct_db.lower() and _probe_account_tables(ds):
                _cached_account_ds_id = ds.id
                return ds
    for ds in cands:
        if _probe_account_tables(ds):
            _cached_account_ds_id = ds.id
            return ds
    raise BizError(
        BizCode.PARAM_INVALID,
        "未找到可访问星空账套的数据源（须为 MSSQL 且库含星空安全表；或先在 API 管理配置账套接入程序），请先在数据源管理中登记",
        400,
    )


# ---------------------------------------------------------------------------
# 星空快照拉取（账套库只读直查；表/列名白名单，IN 参数化）
# ---------------------------------------------------------------------------

_FORM_TABLE_RE = re.compile(r"<TableName>\s*(T_[A-Za-z0-9_]+)\s*</TableName>")
_FILTER_RE = re.compile(r"<FilterString>(.*?)</FilterString>", re.S)


def _chunks(seq: List[Any], size: int = 500):
    """IN 展开分块：SQL Server 单语句参数上限 2100（全系统 FormId 可达 2000+）。"""
    for i in range(0, len(seq), size):
        yield seq[i : i + size]


def _fetch_k3_snapshot(
    db: Session, ds: Datasource, ext_ids: List[int]
) -> Dict[int, Dict[str, Any]]:
    """按星空内码批量拉授权快照 → {ext_id: {roles, forms, fields, rules}}（纯元数据查询）。"""
    out: Dict[int, Dict[str, Any]] = {eid: {"roles": [], "forms": [], "fields": [], "rules": []} for eid in ext_ids}
    if not ext_ids:
        return out

    eng = engine_registry.get_engine(ds)
    # 注意：expanding 绑定参数会自行渲染括号（IN :ids → IN (?, ?, …)），文本内勿写字面括号
    with eng.connect() as conn:
        # 1) 用户→角色
        rows = conn.execute(
            sa_text(
                "SELECT m.FDETAILID AS eid, m.FROLEID AS rid, r_l.FNAME AS rname "
                "FROM T_SEC_USERROLEMAP m "
                "LEFT JOIN T_SEC_ROLE_L r_l ON r_l.FROLEID = m.FROLEID AND r_l.FLOCALEID = 2052 "
                "WHERE m.FDETAILID IN :ids"
            ).bindparams(bindparam("ids", expanding=True)),
            {"ids": ext_ids},
        ).mappings().all()
        roles_by_eid: Dict[int, List[Dict[str, Any]]] = {}
        for r in rows:
            roles_by_eid.setdefault(int(r["eid"]), []).append(
                {"id": int(r["rid"]), "name": r["rname"]}
            )
        for eid in ext_ids:
            out[eid]["roles"] = roles_by_eid.get(eid, [])
        role_ids = sorted({int(r["rid"]) for r in rows})
        if not role_ids:
            return out

        # 2) 角色→业务对象（FormId）
        rows = conn.execute(
            sa_text(
                "SELECT DISTINCT f.FOBJECTTYPEID AS fid FROM T_SEC_FUNCPERMISSION f "
                "WHERE f.FROLEID IN :rids AND ISNULL(f.FFORBIDSTATUS, 'A') <> 'B'"
            ).bindparams(bindparam("rids", expanding=True)),
            {"rids": role_ids},
        ).mappings().all()
        form_ids = sorted({str(r["fid"]) for r in rows if r["fid"]})

        # 3) FormId → 中文名 + 物理表（FKERNELXML 的 <TableName> 元素）
        form_names: Dict[str, str] = {}
        form_tables: Dict[str, List[str]] = {}
        if form_ids:
            for fids in _chunks(form_ids):
                for r in conn.execute(
                    sa_text(
                        "SELECT l.FID AS fid, l.FNAME AS fname FROM T_META_OBJECTTYPE_L l "
                        "WHERE l.FLOCALEID = 2052 AND l.FID IN :fids"
                    ).bindparams(bindparam("fids", expanding=True)),
                    {"fids": fids},
                ).mappings():
                    form_names[str(r["fid"])] = r["fname"]
            for fids in _chunks(form_ids):
                for r in conn.execute(
                    sa_text(
                        "SELECT o.FID AS fid, o.FKERNELXML AS x FROM T_META_OBJECTTYPE o "
                        "WHERE o.FID IN :fids"
                    ).bindparams(bindparam("fids", expanding=True)),
                    {"fids": fids},
                ).mappings():
                    xml = r["x"]
                    if isinstance(xml, bytes):
                        xml = xml.decode("utf-8", "ignore")
                    seen: List[str] = []
                    for m in _FORM_TABLE_RE.finditer(xml or ""):
                        t = m.group(1)
                        if t not in seen:
                            seen.append(t)
                    form_tables[str(r["fid"])] = seen

        # 4) 功能授权项（含数据规则指针）
        item_rows = conn.execute(
            sa_text(
                "SELECT f.FROLEID AS rid, f.FOBJECTTYPEID AS fid, e.FPERMISSIONSTATUS AS st, "
                "e.FDATARULE AS drid, pi_l.FNAME AS pname "
                "FROM T_SEC_FUNCPERMISSIONENTRY e "
                "JOIN T_SEC_FUNCPERMISSION f ON f.FITEMID = e.FITEMID "
                "LEFT JOIN T_SEC_PERMISSIONITEM_L pi_l "
                "  ON pi_l.FITEMID = e.FPERMISSIONITEMID AND pi_l.FLOCALEID = 2052 "
                "WHERE f.FROLEID IN :rids AND ISNULL(f.FFORBIDSTATUS, 'A') <> 'B'"
            ).bindparams(bindparam("rids", expanding=True)),
            {"rids": role_ids},
        ).mappings().all()
        items_by_rid: Dict[int, List[Dict[str, Any]]] = {}
        rule_ids: List[str] = []
        for r in item_rows:
            items_by_rid.setdefault(int(r["rid"]), []).append(
                {"fid": str(r["fid"]) if r["fid"] else None, "name": r["pname"], "status": r["st"],
                 "drid": str(r["drid"]) if r["drid"] else None}
            )
            if r["drid"] and r["drid"] not in rule_ids:
                rule_ids.append(str(r["drid"]))

        # 5) 字段授权
        field_rows = conn.execute(
            sa_text(
                "SELECT f.FROLEID AS rid, f.FOBJECTTYPEID AS fid, e.FENTITYID AS ent, "
                "e.FFIELDKEY AS fld, e.FVIEW AS vw, e.FEDIT AS ed "
                "FROM T_SEC_FIELDPERMISSION f "
                "JOIN T_SEC_FIELDPERMISSIONENTRY e ON e.FITEMID = f.FITEMID "
                "WHERE f.FROLEID IN :rids AND ISNULL(f.FFORBIDSTATUS, 'A') <> 'B'"
            ).bindparams(bindparam("rids", expanding=True)),
            {"rids": role_ids},
        ).mappings().all()
        fields_by_rid: Dict[int, List[Dict[str, Any]]] = {}
        for r in field_rows:
            fields_by_rid.setdefault(int(r["rid"]), []).append(
                {
                    "fid": str(r["fid"]) if r["fid"] else None,
                    "entity": r["ent"],
                    "field": r["fld"],
                    "view": str(r["vw"]) == "1",
                    "edit": str(r["ed"]) == "1",
                }
            )

        # 6) 数据规则（FilterString）
        rules_by_id: Dict[str, Dict[str, Any]] = {}
        if rule_ids:
            for dids in _chunks(rule_ids):
                for r in conn.execute(
                    sa_text(
                        "SELECT d.FITEMID AS iid, d.FOBJECTTYPEID AS fid, d_l.FNAME AS rname, "
                        "d.FXML AS x FROM T_SEC_DATARULE d "
                        "LEFT JOIN T_SEC_DATARULE_L d_l "
                        "  ON d_l.FITEMID = d.FITEMID AND d_l.FLOCALEID = 2052 "
                        "WHERE d.FITEMID IN :dids"
                    ).bindparams(bindparam("dids", expanding=True)),
                    {"dids": dids},
                ).mappings():
                    xml = r["x"]
                    if isinstance(xml, bytes):
                        xml = xml.decode("utf-8", "ignore")
                    m = _FILTER_RE.search(xml or "")
                    rules_by_id[str(r["iid"])] = {
                        "fid": str(r["fid"]) if r["fid"] else None,
                        "name": r["rname"],
                        "filter": html.unescape(m.group(1)).strip() if m else None,
                    }

    # 装配 per-user
    for eid in ext_ids:
        roles = out[eid]["roles"]
        forms: Dict[str, Dict[str, Any]] = {}
        fields: List[Dict[str, Any]] = []
        rules: List[Dict[str, Any]] = []
        for role in roles:
            for it in items_by_rid.get(role["id"], []):
                if it["fid"] is None:
                    continue
                f = forms.setdefault(
                    it["fid"],
                    {"form_id": it["fid"], "form_name": form_names.get(it["fid"]),
                     "tables": form_tables.get(it["fid"], []), "items": []},
                )
                if it["name"] and it["name"] not in [x["name"] for x in f["items"]]:
                    f["items"].append({"name": it["name"], "status": it["status"]})
                if it["drid"]:
                    ru = rules_by_id.get(it["drid"])
                    if ru:
                        row = {"form_id": ru["fid"], "name": ru["name"], "filter": ru["filter"]}
                        if row not in rules:
                            rules.append(row)
            for fl in fields_by_rid.get(role["id"], []):
                row = {"form_id": fl["fid"], "entity": fl["entity"], "field": fl["field"],
                       "view": fl["view"], "edit": fl["edit"]}
                if row not in fields:
                    fields.append(row)
        out[eid]["forms"] = list(forms.values())
        out[eid]["fields"] = fields
        out[eid]["rules"] = rules
    return out


# ---------------------------------------------------------------------------
# M10 CLOUD 快照拉取（035；业务账套库只读直查；表/列名白名单，IN 参数化）
# ---------------------------------------------------------------------------

_m10_probe_sql = sa_text(
    "SELECT COUNT(*) FROM sys.tables WHERE name IN "
    "('BR_UserRights', 'B_FuncList', 'B_DataSourceList')"
)
_M10_RIGHTS_SQL = sa_text(
    "SELECT DISTINCT br.FUser AS uname, br.FFunction AS fcode, fl.FName AS fname "
    "FROM BR_UserRights br "
    "LEFT JOIN B_FuncList fl ON fl.FNumber = br.FFunction "
    "WHERE br.FUser IN :names"
).bindparams(bindparam("names", expanding=True))  # expanding 自渲染括号，文本内勿写字面括号
_M10_DSL_SQL = sa_text("SELECT FNumber, FSQL FROM B_DataSourceList")
_cached_m10_ds_id: Optional[int] = None

_M10_FROM_RE = re.compile(r"\b(?:FROM|JOIN)\s+(?:dbo\.)?([A-Za-z_][A-Za-z0-9_]*)", re.I)
_M10_ALIAS_RE = re.compile(r"\bAS\s+\[?N?'?\"?([A-Za-z0-9_\u4e00-\u9fff]+)\]?'?\"?\s*$", re.I)
_M10_SQL_KEYWORDS = {
    "SELECT", "FROM", "WHERE", "JOIN", "ON", "AND", "OR", "AS", "LEFT", "RIGHT",
    "INNER", "OUTER", "CROSS", "CASE", "WHEN", "THEN", "ELSE", "END", "GROUP",
    "ORDER", "BY", "UNION", "ALL", "NOT", "IN", "IS", "NULL", "TOP", "DISTINCT",
    "WITH", "NOLOCK", "SUM", "COUNT", "MAX", "MIN", "AVG", "CONVERT", "CAST",
    "GETDATE", "DATEADD", "DATEDIFF", "YEAR", "MONTH", "DAY", "SUBSTRING",
    "REPLACE", "ISNULL", "LEN", "OVER", "PARTITION", "SET", "INSERT", "UPDATE",
    "DELETE", "VALUES", "EXEC", "DECLARE", "LIKE", "BETWEEN", "EXISTS", "HAVING",
}
_M10_TYPE_KEYWORDS = {
    "VARCHAR", "NVARCHAR", "CHAR", "NCHAR", "DECIMAL", "NUMERIC", "DEC", "INT",
    "BIGINT", "SMALLINT", "TINYINT", "FLOAT", "REAL", "DATE", "DATETIME",
    "DATETIME2", "BIT", "TEXT", "NTEXT", "MONEY", "XML", "UNIQUEIDENTIFIER",
}


def _probe_m10_tables(ds: Datasource) -> bool:
    try:
        eng = engine_registry.get_engine(ds)
        with eng.connect() as conn:
            return int(conn.execute(_m10_probe_sql).scalar() or 0) == 3
    except Exception:  # noqa: BLE001（不可达/无权限的数据源逐个跳过）
        return False


def _resolve_m10_ds(db: Session) -> Datasource:
    """自动识别 M10 CLOUD 业务账套数据源：MSSQL 数据源逐个探测三授权表齐备（缓存 ds_id 短路）。"""
    global _cached_m10_ds_id
    cands = list(
        db.scalars(
            select(Datasource)
            .where(Datasource.tenant_id == 1, Datasource.type == "mssql")
            .order_by(Datasource.id)
        ).all()
    )
    if _cached_m10_ds_id is not None:
        for ds in cands:
            if ds.id == _cached_m10_ds_id and _probe_m10_tables(ds):
                return ds
        _cached_m10_ds_id = None
    for ds in cands:
        if _probe_m10_tables(ds):
            _cached_m10_ds_id = ds.id
            return ds
    raise BizError(
        BizCode.PARAM_INVALID,
        "未找到可访问 M10 CLOUD 业务账套的数据源（须为 MSSQL 且库含授权表 BR_UserRights/B_FuncList/B_DataSourceList），请先在数据源管理中登记",
        400,
    )


def _m10_norm_code(code: Any) -> str:
    """页面码归一：剥 @ 包裹、取 '-' 前段（'@5.05-3@'/'06.01-3' → '5.05'/'06.01'）。"""
    return str(code or "").strip().strip("@").split("-")[0]


def _m10_parse_sql(sql: str) -> tuple[set, set]:
    """FSQL → (物理表集合, 输出别名集合)。表=FROM/JOIN 标识符滤关键字；别名=顶层投影 AS 段滤类型。"""
    tables: Dict[str, str] = {}  # lower → 首见原样
    for t in _M10_FROM_RE.findall(sql or ""):
        if t.upper() in _M10_SQL_KEYWORDS:
            continue
        tables.setdefault(t.lower(), t)
    fields: set = set()
    m = re.search(r"\bSELECT\b(.*?)\bFROM\b", sql or "", re.S | re.I)
    if m:
        proj = m.group(1)
        prev = None
        while prev != proj:  # 逐层剥最内层括号（CAST/CONVERT 段不参与分段）
            prev = proj
            proj = re.sub(r"\([^()]*\)", " ", proj)
        for seg in proj.split(","):
            am = _M10_ALIAS_RE.search(seg.strip())
            if am and am.group(1).upper() not in _M10_SQL_KEYWORDS | _M10_TYPE_KEYWORDS:
                fields.add(am.group(1))
    return set(tables.values()), fields


def _fetch_m10_snapshot(
    db: Session, ds: Datasource, usernames: List[str]
) -> Dict[str, Dict[str, Any]]:
    """按源系统用户名批量拉授权快照 → {username: {roles, forms, fields, rules}}（纯元数据查询）。

    链路：BR_UserRights（FUser=用户名）→ B_FuncList 页面名 + B_DataSourceList 归一化
    页面码匹配 FSQL → 解析物理表与输出别名。角色/数据规则在 M10 CLOUD 无对应元数据，恒空。
    """
    out: Dict[str, Dict[str, Any]] = {un: {"roles": [], "forms": [], "fields": [], "rules": []} for un in usernames}
    if not usernames:
        return out
    eng = engine_registry.get_engine(ds)
    with eng.connect() as conn:
        rights = conn.execute(_M10_RIGHTS_SQL, {"names": list(usernames)}).mappings().all()
        dsl = conn.execute(_M10_DSL_SQL).mappings().all()

    dsl_by_code: Dict[str, List[str]] = {}
    for r in dsl:
        dsl_by_code.setdefault(_m10_norm_code(r["FNumber"]), []).append(r["FSQL"] or "")

    pages_by_user: Dict[str, Dict[str, Dict[str, Any]]] = {}
    fields_by_user: Dict[str, set] = {}
    for r in rights:
        un = str(r["uname"] or "").strip()
        if un not in out:
            continue
        ncode = _m10_norm_code(r["fcode"])
        tables: set = set()
        for sql in dsl_by_code.get(ncode, []):
            t, _f = _m10_parse_sql(sql)
            tables |= t
            fields_by_user.setdefault(un, set()).update(_f)
        pages = pages_by_user.setdefault(un, {})
        pg = pages.setdefault(ncode, {"form_id": ncode, "form_name": r["fname"], "tables": set(), "items": []})
        if pg["form_name"] is None and r["fname"]:
            pg["form_name"] = r["fname"]
        pg["tables"] |= tables

    for un in usernames:
        pages = pages_by_user.get(un, {})
        seen: Dict[str, str] = {}  # 跨页面大小写归一（SQL Server 排序规则不区分大小写）
        for pg in pages.values():
            pg["tables"] = sorted(pg["tables"])
            for t in pg["tables"]:
                seen.setdefault(t.lower(), t)
        for pg in pages.values():
            pg["tables"] = sorted({seen[t.lower()] for t in pg["tables"]})
        out[un]["forms"] = sorted(pages.values(), key=lambda p: p["form_id"])
        out[un]["fields"] = [
            {"form_id": None, "entity": None, "field": f, "view": True, "edit": False}
            for f in sorted(fields_by_user.get(un, set()))
        ]
    return out


# ---------------------------------------------------------------------------
# 装配与输出
# ---------------------------------------------------------------------------


def _user_item(u: SysUser, snap: Dict[str, Any]) -> Dict[str, Any]:
    tables = sorted({t for f in snap["forms"] for t in f["tables"]})
    return {
        "username": u.username,
        "name": u.name,
        "ext_id": u.ext_id,
        "status": u.status,
        "roles": snap["roles"],
        "forms": snap["forms"],
        "fields": snap["fields"],
        "rules": snap["rules"],
        "role_count": len(snap["roles"]),
        "form_count": len(snap["forms"]),
        "tables": tables,
        "table_count": len(tables),
        "field_count": len(snap["fields"]),
        "rule_count": len(snap["rules"]),
        "datasource": None,
    }


def _synced_k3_users(db: Session) -> List[SysUser]:
    return list(
        db.scalars(
            select(SysUser)
            .where(SysUser.tenant_id == 1, SysUser.source == "k3cloud")
            .order_by(SysUser.username)
        ).all()
    )


def _collect(db: Session, only_username: Optional[str] = None) -> Dict[str, Any]:
    users = _synced_k3_users(db)
    if only_username is not None:
        users = [u for u in users if u.username == only_username]
    ds = account_ds_override(db) if account_ds_override is not None else _resolve_account_ds(db)
    account = {"datasource_id": ds.id, "name": ds.name, "database": ds.database_name}
    ext_ids = [int(u.ext_id) for u in users if u.ext_id is not None]
    snaps = (
        k3_snapshot_override(db, ds, ext_ids)
        if k3_snapshot_override is not None
        else _fetch_k3_snapshot(db, ds, ext_ids)
    )
    generated = {
        d.code: d
        for d in db.scalars(
            select(Datasource).where(Datasource.tenant_id == 1, Datasource.code.like(f"{_DS_CODE_PREFIX}%"))
        ).all()
    }
    items: List[Dict[str, Any]] = []
    for u in users:
        snap = snaps.get(int(u.ext_id), {"roles": [], "forms": [], "fields": [], "rules": []}) \
            if u.ext_id is not None else {"roles": [], "forms": [], "fields": [], "rules": []}
        item = _user_item(u, snap)
        g = generated.get(f"{_DS_CODE_PREFIX}{u.ext_id}")
        if g is not None:
            item["datasource"] = {"id": g.id, "code": g.code, "name": g.name, "status": g.status}
        items.append(item)
    return {"account": account, "items": items}


def list_dataperm_users(db: Session) -> Dict[str, Any]:
    """数据权限同步主数据：星空同步用户 × 授权派生（含每用户可查表/字段/规则汇总）。"""
    return _collect(db)


# ---------------------------------------------------------------------------
# 生成用户数据源（每星空用户一个；code=k3perm-<内码>）
# ---------------------------------------------------------------------------


def _summary_text(item: Dict[str, Any], label: str = "星空") -> str:
    s = (
        f"{label}数据权限同步派生；"
        f"角色{item['role_count']}个；表单{item['form_count']}个/可查表{item['table_count']}张；"
        f"字段授权{item['field_count']}项；数据规则{item['rule_count']}条。"
    )
    if item["tables"]:
        shown = "、".join(item["tables"][:8]) + ("…" if len(item["tables"]) > 8 else "")
        s += f"可查表：{shown}"
    return s[:200]


def _m10_summary_text(item: Dict[str, Any]) -> str:
    s = (
        f"M10 CLOUD 数据权限同步派生；授权页面{item['form_count']}个/"
        f"可查表{item['table_count']}张；输出字段{item['field_count']}项。"
    )
    if item["tables"]:
        shown = "、".join(item["tables"][:8]) + ("…" if len(item["tables"]) > 8 else "")
        s += f"可查表：{shown}"
    return s[:200]


def _generate_core(
    db: Session, s: Any, u: SysUser, item: Dict[str, Any],
    account_ds: Datasource, operator_id: int, operator: str, ip: str,
) -> Dict[str, Any]:
    """按方案为单个用户生成/刷新数据源（内置与 datasource 型共用；s 需 code/source_type/name）。"""
    code = _dp_generated_code(s, int(u.ext_id))
    if s.source_type == "m10cloud":
        summary = _m10_summary_text(item)
    else:
        summary = _summary_text(item, label="星空" if s.source_type == "k3cloud" else str(s.name))
    counts = {k: item[k] for k in ("role_count", "form_count", "table_count", "field_count", "rule_count")}

    existing = db.scalar(select(Datasource).where(Datasource.tenant_id == 1, Datasource.code == code))
    if existing is not None:
        if existing.remark != summary:
            existing.remark = summary
            existing.updated_at = utcnow()
        write_audit(
            db, action="syncdataperm.regenerate", user_id=operator_id,
            target=f"dataperm:{u.username}",
            detail={"ds_id": existing.id, "code": code, **counts, "operator": operator}, ip=ip,
        )
        db.commit()
        return {"action": "regenerated", "datasource": datasource_service.datasource_out(existing)}

    write_audit(
        db, action="syncdataperm.generate", user_id=operator_id, target=f"dataperm:{u.username}",
        detail={"code": code, **counts, "operator": operator}, ip=ip,
    )
    ds_name = (
        f"星空数据权限·{u.username}" if s.source_type == "k3cloud"
        else f"M10数据权限·{u.username}" if s.source_type == "m10cloud"
        else f"{s.name}·{u.username}"
    )
    payload = DatasourceIn(
        name=ds_name[:64],
        code=code,
        type="mssql",
        host=account_ds.host,
        port=account_ds.port,
        database=account_ds.database_name,
        auth_type="sql",
        username=account_ds.username,
        password=datasource_service._decrypt_password(account_ds),
        remark=summary,
    )
    out = datasource_service.create_datasource(db, payload, operator_id, operator, ip)
    return {"action": "created", "datasource": out}


def generate_user_datasource(
    db: Session, username: str, operator_id: int, operator: str, ip: str
) -> Dict[str, Any]:
    """为星空同步用户生成 M10 数据源（连接复用账套数据源；备注=派生权限摘要）。

    已存在（code=k3perm-<内码>）→ 更新备注并审计 regenerate；否则经
    datasource_service.create_datasource 全链新建（DPAPI 加密/审计 datasource.create）。
    旧版扁平端点（032 前口径）：等价于内置 k3cloud 方案。
    """
    u = db.scalar(
        select(SysUser).where(
            SysUser.tenant_id == 1, SysUser.username == username, SysUser.source == "k3cloud"
        )
    )
    if u is None:
        raise BizError(BizCode.NOT_FOUND, "星空同步用户不存在", 404)
    if u.ext_id is None:
        raise BizError(BizCode.PARAM_INVALID, "该账号缺少星空内码（ext_id），无法派生权限", 400)

    data = _collect(db, only_username=username)
    item = next(i for i in data["items"] if i["username"] == username)
    account_ds = db.get(Datasource, data["account"]["datasource_id"])
    builtin = SimpleNamespace(code="k3cloud", source_type="k3cloud", name="金蝶云星空数据权限")
    return _generate_core(db, builtin, u, item, account_ds, operator_id, operator, ip)


# ---------------------------------------------------------------------------
# 数据权限同步方案（032）：方案 CRUD + 按方案派生
# ---------------------------------------------------------------------------

_DP_SOURCE_TYPES = ("k3cloud", "m10cloud", "datasource")
_CODE_PATTERN = re.compile(r"^[a-z0-9-]{2,64}$")
_EMPTY_SNAP = {"roles": [], "forms": [], "fields": [], "rules": []}
_NOT_ANALYZED_MSG = (
    "该系统权限表尚未分析接入：当前派生链仅支持星空兼容安全表"
    "（T_SEC_USER / T_SEC_USERROLEMAP / T_META_OBJECTTYPE），"
    "请先分析该系统的权限表结构并完成接入后再同步"
)


def _get_dp_scheme_or_404(db: Session, scheme_id: int) -> SyncDatapermScheme:
    s = db.get(SyncDatapermScheme, scheme_id)
    if s is None or s.tenant_id != 1:
        raise BizError(BizCode.NOT_FOUND, "数据权限同步方案不存在", 404)
    return s


def _dp_scheme_users(db: Session, s: SyncDatapermScheme) -> List[SysUser]:
    """方案派生对象：source=方案编码 的平台用户（与用户同步落地口径对齐）。"""
    return list(
        db.scalars(
            select(SysUser)
            .where(SysUser.tenant_id == 1, SysUser.source == s.code)
            .order_by(SysUser.username)
        ).all()
    )


def _dp_generated_code(s: Any, ext_id: int) -> str:
    """生成数据源编码：内置 k3cloud=k3perm-<内码>（兼容旧链路）；内置 m10cloud=m10perm-<内码>；
    datasource 型加方案段防跨系统内码碰撞。"""
    if s.source_type == "k3cloud":
        return f"{_DS_CODE_PREFIX}{int(ext_id)}"
    if s.source_type == "m10cloud":
        return f"{_M10_DS_CODE_PREFIX}{int(ext_id)}"
    return f"{_DS_CODE_PREFIX}{s.code}-{int(ext_id)}"


def _dp_scheme_out(db: Session, s: SyncDatapermScheme) -> Dict[str, Any]:
    users = _dp_scheme_users(db, s)
    codes = [_dp_generated_code(s, int(u.ext_id)) for u in users if u.ext_id is not None]
    generated = 0
    if codes:
        for chunk in _chunks(codes):
            generated += len(
                db.scalars(
                    select(Datasource.id).where(
                        Datasource.tenant_id == 1, Datasource.code.in_(chunk)
                    )
                ).all()
            )
    return {
        "id": s.id,
        "code": s.code,
        "name": s.name,
        "description": s.description,
        "source_type": s.source_type,
        "datasource_id": s.datasource_id,
        "ds_name": s.ds_name,
        "enabled": s.enabled == True,  # noqa: E712（MSSQL BIT 惯例）
        "built_in": s.built_in == True,  # noqa: E712
        "user_count": len(users),
        "generated_count": generated,
        "created_at": s.created_at.isoformat() if s.created_at else None,
        "updated_at": s.updated_at.isoformat() if s.updated_at else None,
    }


def list_dataperm_schemes(db: Session) -> Dict[str, Any]:
    rows = db.scalars(
        select(SyncDatapermScheme).where(SyncDatapermScheme.tenant_id == 1).order_by(SyncDatapermScheme.id)
    ).all()
    return {"items": [_dp_scheme_out(db, s) for s in rows]}


def create_dataperm_scheme(db: Session, payload, operator_id: int, operator: str, ip: str) -> Dict[str, Any]:
    if not _CODE_PATTERN.match(payload.code):
        raise BizError(BizCode.PARAM_INVALID, "编码仅允许小写字母/数字/短横线（2~64 位）")
    if payload.source_type not in _DP_SOURCE_TYPES:
        raise BizError(BizCode.PARAM_INVALID, "source_type 仅允许 k3cloud / m10cloud / datasource")
    if payload.source_type == "datasource":
        if not payload.datasource_id:
            raise BizError(BizCode.PARAM_INVALID, "数据源方案必须选择数据源")
        # 与用户同步方案同编码对齐（派生对象=source=code 的同步落地用户）
        sync_scheme = db.scalar(
            select(SyncScheme).where(SyncScheme.tenant_id == 1, SyncScheme.code == payload.code)
        )
        if sync_scheme is None or sync_scheme.source_type != "datasource":
            raise BizError(
                BizCode.PARAM_INVALID,
                "请先在「用户同步」创建同编码的数据源同步方案，再新建数据权限同步方案",
            )
    elif payload.code in ("k3cloud", "m10cloud"):
        raise BizError(BizCode.PARAM_INVALID, "编码 k3cloud / m10cloud 为内置方案保留", 400)
    exists = db.scalar(
        select(SyncDatapermScheme).where(
            SyncDatapermScheme.tenant_id == 1, SyncDatapermScheme.code == payload.code
        )
    )
    if exists is not None:
        raise BizError(BizCode.UNIQUE_CONFLICT, "方案编码已存在", 409)

    ds_name = None
    if payload.source_type == "datasource":
        ds = db.get(Datasource, payload.datasource_id)
        if ds is None:
            raise BizError(BizCode.NOT_FOUND, "数据源不存在", 404)
        ds_name = ds.name

    s = SyncDatapermScheme(
        tenant_id=1,
        code=payload.code,
        name=payload.name,
        description=payload.description,
        source_type=payload.source_type,
        datasource_id=payload.datasource_id if payload.source_type == "datasource" else None,
        ds_name=ds_name,
        enabled=payload.enabled,
        built_in=False,
        created_by=operator_id,
    )
    db.add(s)
    db.flush()
    write_audit(
        db, action="syncdataperm.scheme.create", user_id=operator_id,
        target=f"dataperm_scheme:{s.code}",
        detail={"scheme_id": s.id, "code": s.code, "source_type": s.source_type, "operator": operator},
        ip=ip,
    )
    db.commit()
    return _dp_scheme_out(db, s)


def update_dataperm_scheme(
    db: Session, scheme_id: int, payload, operator_id: int, operator: str, ip: str
) -> Dict[str, Any]:
    s = _get_dp_scheme_or_404(db, scheme_id)
    data = payload.model_dump(exclude_unset=True)
    changed: List[str] = []
    if "code" in data and data["code"] != s.code:
        raise BizError(BizCode.PARAM_INVALID, "方案编码保存后不可修改")
    for field in ("name", "description", "enabled"):
        if field in data and getattr(s, field) != data[field]:
            setattr(s, field, data[field])
            changed.append(field)
    if "datasource_id" in data and data["datasource_id"] != s.datasource_id:
        if s.source_type != "datasource":
            raise BizError(BizCode.PARAM_INVALID, "内置星空方案不支持改数据源")
        ds = db.get(Datasource, data["datasource_id"]) if data["datasource_id"] else None
        if ds is None:
            raise BizError(BizCode.NOT_FOUND, "数据源不存在", 404)
        s.datasource_id = ds.id
        s.ds_name = ds.name
        changed.append("datasource_id")
    if changed:
        s.updated_at = utcnow()
        write_audit(
            db, action="syncdataperm.scheme.update", user_id=operator_id,
            target=f"dataperm_scheme:{s.code}",
            detail={"scheme_id": s.id, "changed": changed, "operator": operator}, ip=ip,
        )
        db.commit()
    return _dp_scheme_out(db, s)


def delete_dataperm_scheme(db: Session, scheme_id: int, operator_id: int, operator: str, ip: str) -> None:
    s = _get_dp_scheme_or_404(db, scheme_id)
    if s.built_in == True:  # noqa: E712
        raise BizError(BizCode.PARAM_INVALID, "内置方案不可删除", 400)
    code, sid = s.code, s.id
    db.delete(s)
    write_audit(
        db, action="syncdataperm.scheme.delete", user_id=operator_id,
        target=f"dataperm_scheme:{code}",
        detail={"scheme_id": sid, "code": code, "operator": operator}, ip=ip,
    )
    db.commit()


def preview_dataperm_scheme(db: Session, scheme_id: int) -> Dict[str, Any]:
    """按方案派生授权明细：k3cloud 走内置账套链；datasource 型先安全表探测，
    缺表=derive_available=False + 「尚未分析接入」口径（明细列保留，计数为零）。"""
    s = _get_dp_scheme_or_404(db, scheme_id)
    users = _dp_scheme_users(db, s)
    generated = {
        d.code: d
        for d in db.scalars(
            select(Datasource).where(
                Datasource.tenant_id == 1, Datasource.code.like(f"{_DS_CODE_PREFIX}%")
            )
        ).all()
    }

    if s.source_type == "k3cloud":
        data = _collect(db)  # 内置链路：账套未配置时按原口径抛 BizError
        data["scheme"] = _dp_scheme_out(db, s)
        data["derive_available"] = True
        data["message"] = None
        return data

    if s.source_type == "m10cloud":
        ds = m10_ds_override(db) if m10_ds_override is not None else _resolve_m10_ds(db)
        usernames = [u.username for u in users]
        snaps = (
            m10_snapshot_override(db, ds, usernames)
            if m10_snapshot_override is not None
            else _fetch_m10_snapshot(db, ds, usernames)
        )
        items = []
        for u in users:
            snap = snaps.get(u.username, _EMPTY_SNAP)
            item = _user_item(u, snap)
            g = generated.get(_dp_generated_code(s, int(u.ext_id))) if u.ext_id is not None else None
            if g is not None:
                item["datasource"] = {"id": g.id, "code": g.code, "name": g.name, "status": g.status}
            items.append(item)
        return {
            "scheme": _dp_scheme_out(db, s),
            "account": {"datasource_id": ds.id, "name": ds.name, "database": ds.database_name},
            "derive_available": True,
            "message": None,
            "items": items,
        }

    ds = db.get(Datasource, s.datasource_id) if s.datasource_id else None
    if ds is None:
        raise BizError(BizCode.NOT_FOUND, "方案数据源不存在，请先编辑方案补全", 404)
    available = _probe_account_tables(ds)
    ext_ids = [int(u.ext_id) for u in users if u.ext_id is not None]
    snaps: Dict[int, Dict[str, Any]] = {}
    if available and ext_ids:
        snaps = (
            k3_snapshot_override(db, ds, ext_ids)
            if k3_snapshot_override is not None
            else _fetch_k3_snapshot(db, ds, ext_ids)
        )
    items: List[Dict[str, Any]] = []
    for u in users:
        snap = snaps.get(int(u.ext_id), _EMPTY_SNAP) if available and u.ext_id is not None else _EMPTY_SNAP
        item = _user_item(u, snap)
        g = generated.get(_dp_generated_code(s, int(u.ext_id))) if u.ext_id is not None else None
        if g is not None:
            item["datasource"] = {"id": g.id, "code": g.code, "name": g.name, "status": g.status}
        items.append(item)
    return {
        "scheme": _dp_scheme_out(db, s),
        "account": {"datasource_id": ds.id, "name": ds.name, "database": ds.database_name},
        "derive_available": available,
        "message": None if available else _NOT_ANALYZED_MSG,
        "items": items,
    }


def generate_for_scheme(
    db: Session, scheme_id: int, username: str, operator_id: int, operator: str, ip: str
) -> Dict[str, Any]:
    """按方案为单个同步用户生成数据源（datasource 型缺安全表=尚未分析接入，拒绝生成）。"""
    s = _get_dp_scheme_or_404(db, scheme_id)
    u = db.scalar(
        select(SysUser).where(
            SysUser.tenant_id == 1, SysUser.username == username, SysUser.source == s.code
        )
    )
    if u is None:
        raise BizError(BizCode.NOT_FOUND, "该方案下不存在此同步用户", 404)
    if u.ext_id is None:
        raise BizError(BizCode.PARAM_INVALID, "该账号缺少源系统内码（ext_id），无法派生权限", 400)

    if s.source_type == "k3cloud":
        data = _collect(db, only_username=username)
        item = next(i for i in data["items"] if i["username"] == username)
        account_ds = db.get(Datasource, data["account"]["datasource_id"])
    elif s.source_type == "m10cloud":
        ds = m10_ds_override(db) if m10_ds_override is not None else _resolve_m10_ds(db)
        snap = (
            m10_snapshot_override(db, ds, [u.username])
            if m10_snapshot_override is not None
            else _fetch_m10_snapshot(db, ds, [u.username])
        ).get(u.username, _EMPTY_SNAP)
        item = _user_item(u, snap)
        account_ds = ds
    else:
        ds = db.get(Datasource, s.datasource_id) if s.datasource_id else None
        if ds is None:
            raise BizError(BizCode.NOT_FOUND, "方案数据源不存在，请先编辑方案补全", 404)
        if not _probe_account_tables(ds):
            raise BizError(BizCode.PARAM_INVALID, _NOT_ANALYZED_MSG, 400)
        snap = (
            k3_snapshot_override(db, ds, [int(u.ext_id)])
            if k3_snapshot_override is not None
            else _fetch_k3_snapshot(db, ds, [int(u.ext_id)])
        ).get(int(u.ext_id), _EMPTY_SNAP)
        item = _user_item(u, snap)
        account_ds = ds
    return _generate_core(db, s, u, item, account_ds, operator_id, operator, ip)
