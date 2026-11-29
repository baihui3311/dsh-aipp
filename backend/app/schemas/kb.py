"""知识库 schema（迭代 7 / 契约 §7.2~§7.5）。

- KbBaseIn 新建/全量替换共用（name 同租户唯一 40901；embedding_model 服务端固定 'bge-m3' 只读预留）
- KbChunkOut.meta / KbSearchItemOut.meta = 解析后 JSON 对象（NULL→null）
- KbSearchIn/Out 为 T04 检索测试台契约（本任务先建，字段与 §7.4 逐字段对齐）
- 时间字段：库内 DATETIME2(3) UTC naive，输出 ISO 8601 带 Z（服务层 iso_z 转换）
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field, field_validator

from app.schemas.app import VisibilityIn  # 052：库级可见性入参复用应用分发同款四字段口径

# 文档扩展名白名单（校验链 40001，§7.3；2026-09-10 增 md=对话 save_kb_doc 数据字典落库载体）
KB_ALLOWED_EXTS = ("pdf", "docx", "xlsx", "md")


class KbBaseIn(BaseModel):
    """新建/编辑知识库请求（POST /kb/bases、PUT /kb/bases/{id} 全量替换）。"""

    name: str = Field(min_length=1, max_length=100)
    description: Optional[str] = Field(default=None, max_length=500)

    @field_validator("name")
    @classmethod
    def _name_strip(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("name 不能为空白")
        return stripped


class KbBaseOut(BaseModel):
    """知识库列表/详情元素（§7.2；doc_count/chunk_count 为服务端 COUNT 实时值）。"""

    id: int
    name: str
    description: Optional[str]
    embedding_model: str
    status: str
    doc_count: int = 0
    chunk_count: int = 0
    created_by: Optional[int] = None
    created_at: Optional[str]
    updated_at: Optional[str]


class KbToggleIn(BaseModel):
    """启停知识库请求（POST /kb/bases/{id}/toggle）。"""

    status: str = Field(pattern="^(active|disabled)$")


class KbDocOut(BaseModel):
    """文档列表元素（§7.3）。"""

    id: int
    file_name: str
    file_ext: str
    file_size_bytes: int
    parse_status: str
    error_summary: Optional[str]
    chunk_count: int
    sha256: Optional[str]
    created_at: Optional[str]
    updated_at: Optional[str]


class KbDocUploadOut(BaseModel):
    """文档上传响应（§7.3：接口即返回不等管道；同名=替换 replaced:true）。"""

    id: int
    file_name: str
    parse_status: str
    replaced: bool


class KbChunkOut(BaseModel):
    """分块列表元素（§7.3；meta=解析后 JSON 对象，NULL→null；按 seq 正序）。"""

    id: int
    seq: int
    content: str
    token_count: int
    meta: Optional[Dict[str, Any]]


class KbSearchIn(BaseModel):
    """检索测试台请求（§7.4，T04 消费；base_ids 非空且全 active，否则 40001）。"""

    base_ids: List[int] = Field(min_length=1)
    query: str = Field(min_length=1, max_length=500)
    top_k: int = Field(default=6, ge=1, le=20)

    @field_validator("query")
    @classmethod
    def _query_strip(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("query 不能为空白")
        return stripped


class KbSearchItemOut(BaseModel):
    """检索结果元素（§7.4；三项得分均为 [0,1] 归一值，degraded 时 vector_score 全 0）。"""

    chunk_id: int
    doc_id: int
    doc_name: str
    seq: int
    content: str
    token_count: int
    meta: Optional[Dict[str, Any]]
    vector_score: float
    keyword_score: float
    fused_score: float


class KbSearchOut(BaseModel):
    """检索测试台响应（§7.4；零结果=空 items 非错误；查询类不落审计）。"""

    degraded: bool
    took_ms: int
    engine: str
    items: List[KbSearchItemOut]


class KbBindingIn(BaseModel):
    """绑定智能体请求（§7.5；agent_code 弱关联，服务端校验存在性与状态）。"""

    agent_code: str = Field(min_length=1, max_length=64)


class KbBindingOut(BaseModel):
    """绑定列表元素（§7.5 GET /kb/bases/{id}/bindings）。"""

    agent_id: int
    agent_code: str
    agent_name: str
    agent_status: str
    created_at: Optional[str]


class KbBindResultOut(BaseModel):
    """绑定操作响应（§7.5；UQ 幂等——重复绑定 200 且 bound:false 表示已存在）。"""

    bound: bool
    agent_id: int
    agent_code: str
    agent_name: str
    agent_status: str
    created_at: Optional[str]


class KbAgentBaseOut(BaseModel):
    """智能体视角绑定库元素（§7.5 GET /agents/{code}/knowledge-bases，只读）。"""

    base_id: int
    name: str
    status: str
    doc_count: int = 0
    chunk_count: int = 0


class KbAgentOptionOut(BaseModel):
    """绑定候选投影（§7.5 / D7-22：status IN draft/published，按 name 排序）。"""

    code: str
    name: str
    status: str


class KbAccessIn(BaseModel):
    """库级权限配置写面（052）：visibility=None 恢复全员；roles 模式 role_ids 服务层翻译；
    owner_user_id 非空=转移拥有者（054）。"""

    visibility: Optional[VisibilityIn] = None
    owner_user_id: Optional[int] = None


class KbGrantIn(BaseModel):
    """点状授权新增（052 库级 / 054 文档级）：base × 主体(user|role) ×
    perm(read|write|manage)。doc_id 非空 → scope=doc（base_id 仍须传作归属校验）。"""

    base_id: int
    doc_id: Optional[int] = None
    subject_type: str = Field(pattern="^(user|role|org)$")
    subject_id: int = Field(ge=1)
    perm: str = Field(pattern="^(read|write|manage)$")
    expire_at: Optional[str] = None


class KbDocAccessIn(BaseModel):
    """文档级权限配置写面（054）：visibility=None 继承库级；roles 空列表=仅拥有者+授权。"""

    visibility: Optional[VisibilityIn] = None
    owner_user_id: Optional[int] = None
