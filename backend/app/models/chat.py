"""会话与消息 ORM 模型（2 张表，5.4 节）：chat_session / chat_message。

迭代 1 仅建表，无对话接口；迭代 2（002 DDL §5.2）chat_message 扩列：
truncated（中断标记，"已停止生成"，D2-3）、model（实际生成模型，回退留痕）。
MSSQL BIT 列比较一律 `== True`（is_pinned / truncated，迭代 1 踩坑顺延）。
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, Boolean, NVARCHAR
from sqlalchemy.dialects.mssql import DATETIME2
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, utcnow


class ChatSession(Base):
    """会话。status: active/archived/deleted。

    迭代 6（006 §5.2，R6-09）：source 标记会话来源（user=用户对话 / task=定时任务
    系统会话），存量行由 DEFAULT 回填 'user'；历史页「定时任务」徽标数据源（P1 R6-14）。
    """

    __tablename__ = "chat_session"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    user_id: Mapped[int] = mapped_column()
    agent_code: Mapped[str] = mapped_column(NVARCHAR(64))
    title: Mapped[str] = mapped_column(NVARCHAR(200), default="新对话")
    summary: Mapped[Optional[str]] = mapped_column(NVARCHAR(None), default=None)
    # 迭代 12（015 DDL，#125 ADK 对照）：滚动摘要压缩边界——summary 覆盖至
    # seq <= summary_seq 的历史消息；NULL=从未压缩（全量历史进上下文）
    summary_seq: Mapped[Optional[int]] = mapped_column(default=None)
    is_pinned: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(NVARCHAR(20), default="active")
    # 迭代 6：会话来源（user/task，CHECK 域由 006 DDL 保证）
    source: Mapped[str] = mapped_column(NVARCHAR(20), default="user")
    # 迭代 10（009 §5.12，D10-22）：会话级专家（NULL=未绑定专家；弱引用 expert.id 不加 FK）
    expert_id: Mapped[Optional[int]] = mapped_column(default=None)
    # 2026-09-12（027 DDL）：会话级模型通道绑定（NULL=未绑定，走 agent.channel_code
    # > 默认通道既有口径；仅新建会话消费+续聊继承，同 expert_id 先例；弱引用
    # model_channel.code 不加 FK——通道删除后历史会话可回放，llm_call_log.channel_code
    # 仍留痕每轮实际通道）
    channel_code: Mapped[Optional[str]] = mapped_column(NVARCHAR(50), default=None)
    # 2026-10-19（051 DDL）：会话级对话权限档位（readonly/auto/full；NULL=auto 存量
    # 兼容）。仅新建会话消费入参并落库，续聊继承；装配期 readonly 剔除写工具与
    # 联网、full 会话内临时开智能体写工具闸（不动 agent 表列）
    permission_mode: Mapped[Optional[str]] = mapped_column(NVARCHAR(16), default=None)
    # 2026-09-11（024 DDL）：新建对话初始状态种子（ADK create_session(state=...)
    # 对应物；仅新建时消费；NULL=无种子；ISJSON 约束由 CK_cs_initial_state 保证）
    initial_state_json: Mapped[Optional[str]] = mapped_column(NVARCHAR(None), default=None)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)


class ChatMessage(Base):
    """消息。role: user/assistant/system/tool；content_json 结构化按 msg_type 渲染。

    迭代 4（D4-7）：tool 调用记录持久化 = 本表行（role='tool', msg_type='tool_call'，
    不建新表）。content_json={"tool","display","args","status","row_count","latency_ms",
    "truncated","error","artifact_id"}；seq 紧随对应 user 消息之后、assistant 终态消息之前
    （一回合布局：user → tool(0..N) → assistant）。LLM 上下文组装只取 msg_type='text'
    （既有过滤，tool 行零污染）；「消息序交替」类断言按 role∈{user,assistant} 过滤后判定。
    """

    __tablename__ = "chat_message"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    session_id: Mapped[int] = mapped_column(BigInteger)
    seq: Mapped[int] = mapped_column()
    role: Mapped[str] = mapped_column(NVARCHAR(20))
    msg_type: Mapped[str] = mapped_column(NVARCHAR(20), default="text")
    content_json: Mapped[str] = mapped_column(NVARCHAR(None))
    tokens_in: Mapped[Optional[int]] = mapped_column(default=None)
    tokens_out: Mapped[Optional[int]] = mapped_column(default=None)
    latency_ms: Mapped[Optional[int]] = mapped_column(default=None)
    # 迭代 2（002 §5.2）：中断标记，"已停止生成"由本字段表达（D2-3，前端刷新后一致）
    truncated: Mapped[bool] = mapped_column(Boolean, default=False)
    # 迭代 2（002 §5.2）：实际生成模型（回退留痕，admin 调试悬浮数据来源）
    model: Mapped[Optional[str]] = mapped_column(NVARCHAR(100), default=None)
    # 迭代 7（007 §5.1，D7-19）：RAG 注入事实留痕
    # {"kb_hit_count":N,"kb_doc_ids":[...],"kb_degraded":bool,"kb_latency_ms":M}；
    # 助手消息行有 active 绑定即落（含零命中轮）；无绑定 agent 恒 NULL 零开销；
    # 存量行 NULL 零迁移（CK_cm_meta 保证 ISJSON）
    meta_json: Mapped[Optional[str]] = mapped_column(NVARCHAR(None), default=None)
    # 2026-09-11（024 DDL）：轮级撤回墓碑（ADK rewind 对应物；行级标记——撤回=
    # 目标用户消息及其后全部可见行 hidden=1，装配/回放/导出/列表预览统一过滤
    # hidden=0；续聊新消息 hidden=0 天然可见、seq 仍 max+1 不与墓碑行冲突；
    # 消息物理保留非破坏性，重复撤回对已隐藏行幂等）
    hidden: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)


class ChatMemory(Base):
    """对话记忆（2026-09-11 / 024 DDL，ADK MemoryService 对照）。

    用户维度跨会话长期记忆；session_id 弱引用不 FK——会话软删后记忆留存，
    归属校验应用层做（同 chat_session.expert_id 口径）。embedding 与 kb_chunk
    同口径：bge-m3 float32x1024 小端 L2 归一化=4096 字节；NULL=未嵌入。
    写侧闸=agent.memory_enabled（save_memory 工具）；读侧=装配期检索注入
    （_asm_memory_injection，ADK preload_memory 语义）。
    """

    __tablename__ = "chat_memory"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(default=1)
    user_id: Mapped[int] = mapped_column()
    # 弱引用 chat_session.id（产生该记忆的会话；会话软删不级联）
    session_id: Mapped[Optional[int]] = mapped_column(BigInteger, default=None)
    content: Mapped[str] = mapped_column(NVARCHAR(None))
    embedding: Mapped[Optional[bytes]] = mapped_column(default=None)
    content_tokens: Mapped[Optional[int]] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(DATETIME2(3), default=utcnow)
    # 2.1.47 记忆生命周期（050 DDL，Codex memories 对照）：命中计数/最近命中/
    # 存活位——检索/面板/整合候选一律过滤 is_active=1（软删墓碑保留审计）
    usage_count: Mapped[int] = mapped_column(default=0)
    last_used_at: Mapped[Optional[datetime]] = mapped_column(DATETIME2(3), default=None)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
