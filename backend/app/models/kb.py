"""知识库 ORM 模型（迭代 7 / 007 DDL 第 5 章，4 张表）：
kb_base / kb_doc / kb_chunk / agent_kb_binding。

- kb_chunk.base_id 为冗余列（预过滤免 JOIN kb_doc，D7-21）
- kb_chunk.embedding 存 L2 归一化 float32×1024 小端字节（恒 4096 字节，D7-14）；
  NULL=未嵌入（blocked/嵌入失败，仅参与关键词路）
- storage_path 存相对 kb_files 根的正斜杠相对路径（DB 唯一事实源，D7-20）
- 全部字段与 007 DDL 逐列对齐；FK 全 NO ACTION（级联清理由服务层显式执行）
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, LargeBinary, NVARCHAR
from sqlalchemy.dialects.mssql import DATETIME2
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, utcnow


class KbBase(Base):
    """知识库。status: active/disabled（disabled 检索与注入跳过、绑定保留、文档操作禁止）。"""

    __tablename__ = "kb_base"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    name: Mapped[str] = mapped_column(NVARCHAR(100))
    description: Mapped[Optional[str]] = mapped_column(NVARCHAR(500), default=None)
    # 预留：2025 升级/多模型；本期服务端固定 'bge-m3'（只读）
    embedding_model: Mapped[str] = mapped_column(NVARCHAR(100), default="bge-m3")
    status: Mapped[str] = mapped_column(NVARCHAR(20), default="active")
    created_by: Mapped[Optional[int]] = mapped_column(default=None)
    # 052 权限增强：库级默认可见性（NULL=all 存量零漂移；四模式同 app_entry，
    # 解析失败按不可见 fail-safe，判定归口 services/kb_access.py）
    visibility_json: Mapped[Optional[str]] = mapped_column(NVARCHAR(400), default=None)
    owner_user_id: Mapped[int] = mapped_column(default=1)  # 拥有者（自动持 manage）
    is_active: Mapped[bool] = mapped_column(default=True)  # 软删墓碑（仅下线不删除红线）
    deleted_at: Mapped[Optional[datetime]] = mapped_column(DATETIME2(3), default=None)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)


class KbDoc(Base):
    """知识库文档。parse_status: pending/parsing/done/failed/blocked_model。

    同名文件=替换（R7-13）：行保留、sha256/file_size/updated_at 刷新、
    parse_status 重置 'pending'、旧 chunk 全删。
    """

    __tablename__ = "kb_doc"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    base_id: Mapped[int] = mapped_column()
    file_name: Mapped[str] = mapped_column(NVARCHAR(260))
    file_ext: Mapped[str] = mapped_column(NVARCHAR(10))
    file_size_bytes: Mapped[int] = mapped_column(BigInteger)
    storage_path: Mapped[str] = mapped_column(NVARCHAR(500))   # 相对 kb_files 根（正斜杠，D7-20）
    sha256: Mapped[Optional[str]] = mapped_column(NVARCHAR(64), default=None)
    parse_status: Mapped[str] = mapped_column(NVARCHAR(20), default="pending")
    error_summary: Mapped[Optional[str]] = mapped_column(NVARCHAR(500), default=None)
    chunk_count: Mapped[int] = mapped_column(default=0)
    uploaded_by: Mapped[Optional[int]] = mapped_column(default=None)
    # 052 权限增强：文档级可见性（NULL=继承库级；非空=单篇收紧/放开）
    visibility_json: Mapped[Optional[str]] = mapped_column(NVARCHAR(400), default=None)
    owner_user_id: Mapped[int] = mapped_column(default=1)  # 上传者（自动持 write）
    is_active: Mapped[bool] = mapped_column(default=True)  # 软删墓碑
    deleted_at: Mapped[Optional[datetime]] = mapped_column(DATETIME2(3), default=None)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)


class KbChunk(Base):
    """文档分块。seq 文档内序号 0 起连续（D7-11）；token_count=est_tokens 标尺。

    meta_json 来源定位：pdf={"page":n} / docx={"para_start":n} /
    xlsx={"sheet":"…","row_start":n}（CK_kb_chunk_meta 保证 ISJSON）。
    """

    __tablename__ = "kb_chunk"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    base_id: Mapped[int] = mapped_column()                 # 冗余：预过滤免 JOIN（D7-21）
    doc_id: Mapped[int] = mapped_column()
    seq: Mapped[int] = mapped_column()
    content: Mapped[str] = mapped_column(NVARCHAR(None))
    token_count: Mapped[int] = mapped_column()
    embedding: Mapped[Optional[bytes]] = mapped_column(LargeBinary, default=None)
    meta_json: Mapped[Optional[str]] = mapped_column(NVARCHAR(None), default=None)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)


class AgentKbBinding(Base):
    """智能体 ↔ 知识库绑定。UQ(agent_id, base_id)；生效范围=新会话（R7-06）。

    agent 下线（offline）不自动解绑；绑定校验在写入侧（agent 存在且非 offline）。
    """

    __tablename__ = "agent_kb_binding"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    agent_id: Mapped[int] = mapped_column()
    base_id: Mapped[int] = mapped_column()
    created_by: Mapped[Optional[int]] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)


class KbGrant(Base):
    """知识库点状授权（052，设计稿 §3.2）：scope(base|doc) × 主体(user|role|org)
    × perm(read|write|manage，梯度 read<write<manage)。

    并集生效、只放不收（收紧走 visibility_json）；expire_at 预留 P3 到期失效。
    UQ(tenant, scope, subject, perm) 幂等；范式对齐 021 datasource_grant。
    """

    __tablename__ = "kb_grant"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    scope_type: Mapped[str] = mapped_column(NVARCHAR(10))   # 'base' | 'doc'
    scope_id: Mapped[int] = mapped_column()
    subject_type: Mapped[str] = mapped_column(NVARCHAR(10))  # 'user' | 'role' | 'org'
    subject_id: Mapped[int] = mapped_column()
    perm: Mapped[str] = mapped_column(NVARCHAR(10))
    granted_by: Mapped[int] = mapped_column()
    granted_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
    expire_at: Mapped[Optional[datetime]] = mapped_column(DATETIME2(3), default=None)


class KbFolder(Base):
    """知识库（本地文件夹链接）：发布台形态，链接本机目录，检索为目录内文本全文匹配。"""

    __tablename__ = "kb_folder"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    name: Mapped[str] = mapped_column(NVARCHAR(100))
    path: Mapped[str] = mapped_column(NVARCHAR(500))
    enabled: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
