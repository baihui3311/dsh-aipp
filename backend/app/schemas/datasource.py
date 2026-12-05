"""数据源与语义视图 schema（迭代 3 / 契约 §7.2/§7.3）。

红线（共享约定 15/16）：
- 请求侧 password 只进不出；响应侧 Out 模型永远不含 password / conn_json_encrypted 字段；
- view_name 两段式正则白名单（D3-5①），schema 层即拦截 bracket/空格/分号注入；
- API 永不引入 sql 入参（自由 SQL 永久红线）。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator

# code 规则（契约 §7.2：保存后不可改）；2026-12-05 放宽允许下划线——
# API 连接的 code 同时是落库表名前缀来源（表名白名单只收小写字母数字下划线）。
CODE_PATTERN = r"^[a-z0-9][a-z0-9_-]{1,63}$"
# 视图/端点名 schema 层宽口径（多类型 2026-09-23）：
#   SQL 类（mssql/mysql/postgresql）仍按旧两段式正则在服务层复核收紧；
#   api 类型为端点路径（可含前导 / 与 ? & = 等查询形态），服务层按 API_PATH_PATTERN 复核。
VIEW_NAME_PATTERN = r"^/?[A-Za-z0-9_][A-Za-z0-9_./?=&%\-]{0,299}$"
# api 端点路径白名单（服务层复核用；无空白/引号/分号，防止 header 与 URL 注入）
API_PATH_PATTERN = r"^/?[A-Za-z0-9_][A-Za-z0-9_\-./]*(\?[A-Za-z0-9_\-%.=*&]*)?$"


class DatasourceIn(BaseModel):
    """新建数据源请求（多类型 2026-09-23）。

    password：SQL 类必填（1~128 字）；api 类型 none 认证可缺省（bearer=Token、
    basic=密码，仅用于加密入库，永不回显）。
    database：SQL 类必填；api 类型须留空（服务层强校验）。
    """

    name: str = Field(min_length=1, max_length=64)
    code: str = Field(pattern=CODE_PATTERN)
    type: str = Field(default="mssql")
    host: str = Field(min_length=1, max_length=128)
    port: int = Field(default=1433, ge=0, le=65535)  # api 类型 0=不使用
    database: Optional[str] = Field(default=None, max_length=128)
    auth_type: str = Field(default="sql")
    username: Optional[str] = Field(default=None, max_length=128)
    password: Optional[str] = Field(default=None, max_length=128)
    remark: Optional[str] = Field(default=None, max_length=200)


class DatasourceUpdateIn(BaseModel):
    """编辑数据源请求（无 code 字段，code 不可改，传了也忽略）。

    password 缺省/空串=保持不变，非空=整体重置（D5）。
    """

    name: Optional[str] = Field(default=None, min_length=1, max_length=64)
    type: Optional[str] = None
    host: Optional[str] = Field(default=None, min_length=1, max_length=128)
    port: Optional[int] = Field(default=None, ge=0, le=65535)
    database: Optional[str] = Field(default=None, max_length=128)
    auth_type: Optional[str] = None
    username: Optional[str] = Field(default=None, max_length=128)
    password: Optional[str] = Field(default=None, max_length=128)
    remark: Optional[str] = Field(default=None, max_length=200)


class DatasourceOut(BaseModel):
    """数据源对象（列表/详情/新建/编辑响应共用；序列化白名单，永不含凭据）。"""

    id: int
    name: str
    code: str
    type: str
    host: str
    port: int
    database: str
    auth_type: str
    username: Optional[str]
    readonly: bool
    status: str
    last_test_at: Optional[str]
    last_test_reason: Optional[str]
    remark: Optional[str]
    view_count: int
    created_at: Optional[str]
    updated_at: Optional[str]


class TestOut(BaseModel):
    """连接测试结果（契约 §7.2：不走错误码，200 + reason_code 三分类）。"""

    success: bool
    latency_ms: int
    reason_code: Optional[str] = None  # null / unreachable / auth_failed / db_denied


class ViewIn(BaseModel):
    """注册视图请求。

    迭代 10（D10-15）：可选 scope_column_json 范围列登记（{"stock":"仓库"}）；
    键仅允许 stock/dept，列名 ∈ columns_json 校验在服务层（登记期 fail-closed）。
    """

    view_name: str = Field(pattern=VIEW_NAME_PATTERN)
    display_name: str = Field(min_length=1, max_length=128)
    description: Optional[str] = Field(default=None, max_length=500)
    scope_column_json: Optional[Dict[str, str]] = None

    @field_validator("scope_column_json")
    @classmethod
    def _scope_keys(cls, value: Optional[Dict[str, str]]) -> Optional[Dict[str, str]]:
        if value is None:
            return None
        bad = [k for k in value if k not in ("stock", "dept")]
        if bad:
            raise ValueError(f"scope_column_json 键仅支持 stock/dept：{bad[0]}")
        for key, column in value.items():
            if not column or len(str(column)) > 128:
                raise ValueError(f"scope_column_json.{key} 列名长度须 1~128")
        return value


class ColumnOut(BaseModel):
    """列元数据（注册快照与实时读共用）。"""

    name: str
    data_type: str
    is_nullable: bool
    ordinal: Optional[int] = None


class ViewOut(BaseModel):
    """已注册视图对象（columns 来自 columns_json 快照，解析失败置 null 不报错）。

    迭代 10：scope_column=范围列登记映射（NULL=未登记不参与行级过滤，D10-15）。
    """

    id: int
    view_name: str
    display_name: str
    description: Optional[str]
    columns: Optional[List[ColumnOut]]
    scope_column: Optional[Dict[str, str]] = None
    status: str
    registered_at: Optional[str]
    unregistered_at: Optional[str]


class PreviewIn(BaseModel):
    """数据预览请求。limit 默认 20（UI 提供 20/50/100）；>100 按 100 执行且 truncated=true。

    extra="forbid"：自由 SQL 永久红线——sql 等未声明入参一律 40001（A2③，共享约定 17）。
    """

    model_config = ConfigDict(extra="forbid")

    # StrictInt（迭代 4 / O-QA-03 闭合，D4-13）：limit="50" 不再被强转接受，与工具参数
    # 校验同口径（共享约定 30）
    limit: StrictInt = Field(default=20, ge=1)


class TablePreviewIn(BaseModel):
    """表直查请求（2026-09-10 免视图直读）：table 必填标识符白名单形态，limit 同 PreviewIn。

    table 的库内存在性复核在执行器（OBJECT_ID 实名），schema 层只拦注入面。
    """

    model_config = ConfigDict(extra="forbid")

    table: str = Field(min_length=1, max_length=300)
    limit: StrictInt = Field(default=20, ge=1)


class PreviewColumnOut(BaseModel):
    """预览结果列。"""

    name: str
    data_type: str


class GrantBindIn(BaseModel):
    """数据源授权绑定请求（迭代 13：用户只能使用被授权的数据源）。"""

    user_id: StrictInt = Field(ge=1)


class TableRegSaveIn(BaseModel):
    """数据表局部注册保存请求（2026-09-10：PUT 全量替换语义）。

    table_names 逐项走 preview_executor._validate_table_name 正则白名单校验
    （服务层），去重后保存；清空=全量清掉局部清单。
    """

    model_config = ConfigDict(extra="forbid")

    table_names: List[str] = Field(default_factory=list, max_length=2000)


class PreviewOut(BaseModel):
    """数据预览响应（rows 为二维数组，列序与 columns 对齐；datetime ISO 8601 UTC；NULL 原样）。"""

    columns: List[PreviewColumnOut]
    rows: List[List[Any]]
    row_count: int
    truncated: bool
    latency_ms: int
