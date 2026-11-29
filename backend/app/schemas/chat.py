"""对话与会话管理请求/响应 schema（契约 7.2/7.3）。

T02：ChatSendIn（POST /chat/completions 入参）。
T03：会话管理（SessionOut / SessionListItemOut / SessionListOut / MessageOut /
MessageListOut / SessionRenameIn / PinIn）。
时间字段：库内 DATETIME2(3) UTC naive，输出 ISO 8601 带 Z（服务层 iso_z 转换，共享约定 2）。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field, field_validator


class ChatAttachmentIn(BaseModel):
    """随消息上传的附件（2026-09-07 附件功能；内容内联传输，不落盘）。

    - filename：原始文件名（≤260 字符，服务层校验非空）
    - content：文本类附件的 UTF-8 文本内容（≤100_000 字符，超长由前端截断）；
      图片附件恒为空串
    - kind（2026-10-17 视觉输入）：text=文本/引用类（既有口径）；image=图片，
      data 字段携带 dataURL（data:image/*;base64,...），由视觉通道（GLM）以
      image_url 内容项进 LLM
    - data：仅 kind=image 时允许；≤2_600_000 字符（≈1.9MB 二进制，前端已压缩）
    """

    filename: str = Field(default="", max_length=260)
    content: str = Field(default="", max_length=100_000)
    kind: str = Field(default="text", pattern="^(text|image)$")
    data: Optional[str] = Field(default=None, max_length=2_600_000)

    @field_validator("data")
    @classmethod
    def _validate_data(cls, v: Optional[str], info) -> Optional[str]:
        if v is None:
            return v
        if info.data.get("kind") != "image":
            raise ValueError("data 仅允许 kind=image 附件携带")
        if not v.startswith("data:image/"):
            raise ValueError("data 须为 data:image/* dataURL")
        return v


class ChatSendIn(BaseModel):
    """对话发送入参（契约 7.2）。

    - session_id：null/缺省 = 新建会话；否则必须为本人的 active 会话（否则 40401），
      会话 agent_code 以库内为准（agent_code 仅新建时消费）
    - agent_code：新建会话时必填（服务层校验 40001）
    - input：trim 后 1~4000 字（服务层校验 40001）
    - entry_id：可选（迭代 6 / D6-12 tools_enabled 闸口）：命中 published entry 且
      tools_enabled=0 → 工具不下发 + system_prompt 按无权限裁剪；未传/不存在/已下线
      → 忽略 entry 上下文回落 agent 级默认（存量调用行为零变化）
    - expert_id：可选（迭代 10 / D10-22，T11）：会话绑定专家——非空 → 装载 active
      专家（不存在/已停用 40001），人设层叠加 + EXPERT_CONTEXT 段 + 绑定技能/库并入；
      缺省 → 续聊继承 chat_session.expert_id 持久值，新建会话=无专家（零开销）
    - channel_code：可选（2026-09-12 会话级通道选择批次）：新建对话显式选择模型通道
      ——仅新建会话消费（不存在/disabled 40001，用户手选=请求参数问题，区别于
      agent 绑定/默认通道 50301 配置语义）；生效后压过 agent.model（用户显式选择
      最高），expert.model_name 仍最高；落 chat_session.channel_code，续聊继承
      持久值（入参传值忽略）；缺省 → 既有 agent.channel_code > 默认通道口径零漂移
    - attachments：可选（2026-09-07 附件功能）：文本附件列表（≤50 个），拼接为
      用户轮尾附件块注入 LLM；用户消息 content_json 持久化元数据（不含正文）
    - session_state：可选（ADK 对照 create_session(state) / 024）：仅新建会话时
      消费的初始状态种子（如 {"webapp_id": 536, "source": "dashboard"}），校验后落
      chat_session.initial_state_json，装配期「会话背景」段每轮注入；续聊传值忽略
      （键 str≤64，值仅 str/int/float/bool/None，JSON 序列化 ≤4KB，超限 40001）
    - permission_mode：可选（2026-10-19 / 051，Codex 三档权限对照）：仅新建会话时
      消费的对话权限档位——readonly=只读（写工具+联网剔除）/ auto=自动（既有行为）/
      full=完全控制（会话内临时开智能体写工具闸，管理面工具不覆盖）；落
      chat_session.permission_mode 续聊继承，缺省/续聊传值忽略（=auto 存量兼容）
    """

    session_id: Optional[int] = Field(default=None)
    agent_code: Optional[str] = Field(default=None, max_length=64)
    input: str = Field(default="")
    entry_id: Optional[int] = Field(default=None)
    expert_id: Optional[int] = Field(default=None)
    channel_code: Optional[str] = Field(default=None, max_length=50)
    attachments: Optional[List[ChatAttachmentIn]] = Field(default=None, max_length=50)
    session_state: Optional[Dict[str, Any]] = Field(default=None)
    permission_mode: Optional[str] = Field(default=None, pattern="^(readonly|auto|full)$")


# ---------------------------------------------------------------------------
# 会话管理（契约 7.3）
# ---------------------------------------------------------------------------


class SessionRenameIn(BaseModel):
    """重命名请求：trim 后 1~200 字（40001）。"""

    title: str = Field(default="", max_length=200)

    @field_validator("title")
    @classmethod
    def _title_not_empty(cls, value: str) -> str:
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("标题不能为空")
        return trimmed


class PinIn(BaseModel):
    """置顶/取消请求。"""

    is_pinned: bool


class RewindIn(BaseModel):
    """轮级撤回请求（2026-09-11 / 024 chat_message.hidden，ADK rewind 对照）。

    before_seq=要撤回的用户消息 seq：该行及其后全部可见行标墓碑（服务端校验
    目标行存在且为 user/text 且未撤回）；消息物理保留非破坏性。
    """

    before_seq: int = Field(ge=1)


class SessionOut(BaseModel):
    """会话详情（GET /chat/sessions/{id} 的 data；PUT rename/pin 的 data 同构）。

    agent_status 供前端展示"已下线仅供回看"横幅（发送仍会被 40304 拦）。
    """

    id: int
    agent_code: str
    agent_name: str
    agent_status: str
    title: str
    is_pinned: bool
    # 迭代 6（P1 R6-14）：会话来源（user/task），历史页「定时任务」徽标数据源
    source: str = "user"
    # 迭代 10（T26④ D10-33③）：绑定专家回显（additive 缺省 None，不破坏旧前端）；
    # real 模式重开会话时前端据此恢复 boundExpert。未绑定/专家已删除回显 null
    expert_id: Optional[int] = None
    expert_code: Optional[str] = None
    expert_name: Optional[str] = None
    # 2026-09-12（027）：会话级通道绑定回显（additive 缺省 None，不破坏旧前端）；
    # 通道已删除时 channel_name=None（code 恒回显，前端按 code 兜底）
    channel_code: Optional[str] = None
    channel_name: Optional[str] = None
    created_at: Optional[str]
    updated_at: Optional[str]
    # 2026-10-16 流水页目录改版：详情页 hero 的「N 条消息」（additive，缺省 None 不破坏旧前端）
    message_count: Optional[int] = None
    # 2026-10-19（051）：会话级对话权限档位回显（additive；NULL/缺省=auto 存量兼容）
    permission_mode: str = "auto"


class SessionListItemOut(BaseModel):
    """会话列表元素（agent_name 实时 join 取当前名，禁快照）。"""

    id: int
    agent_code: str
    agent_name: str
    title: str
    is_pinned: bool
    # 迭代 6（P1 R6-14）：会话来源（user/task），additive 缺省不破坏旧前端
    source: str = "user"
    last_message_preview: Optional[str]
    message_count: int
    created_at: Optional[str]
    updated_at: Optional[str]


class SessionCountsOut(BaseModel):
    """页签计数（2026-10-16 流水页目录改版 B1）：与列表同一 WHERE、但**不套页签过滤**的
    GROUP BY 结果，三桶按「置顶优先」互斥（pinned + task + user == total）。

    列表是分页的（le=100），前端拿首页数出来的不是全局数，所以计数必须由后端给。
    """

    pinned: int = 0
    user: int = 0
    task: int = 0


class SessionListOut(BaseModel):
    """会话列表分页封装。"""

    items: List[SessionListItemOut]
    total: int
    page: int
    size: int
    counts: SessionCountsOut = SessionCountsOut()


class ArtifactOut(BaseModel):
    """结构化产物（迭代 4 / D4-6/D4-8；live 拉取与回放内嵌共用同一形状）。

    kind='data_table' 外，2026-09-08 新增 kind='report'（save_report 工具产物）；
    columns+rows 全量内嵌（≤100 行，拍板②）；truncated=True 时前端渲染截断黄条；
    html 仅 report 行带完整 HTML 全文，md 仅 format=md 产物带 Markdown 全文
    （2026-09-14；data_table 行恒 None）——漏配此字段会被
    response 序列化整层剥掉，前端报告卡拿到 html/md=undefined 渲染空白体。
    """

    id: int
    kind: str
    title: str
    columns: List[Dict[str, Any]]
    rows: List[List[Any]]
    html: Optional[str] = None
    md: Optional[str] = None
    row_count: int
    truncated: bool
    created_at: Optional[str]


class ArtifactItemOut(BaseModel):
    """本人工件清单摘要（024 批次5② GET /chat/artifacts，不含 columns/rows/html 全量）。"""

    id: int
    session_id: int
    message_id: Optional[int] = None
    kind: str
    title: str
    row_count: int
    truncated: bool
    created_at: Optional[str]


class ArtifactListOut(BaseModel):
    """本人工件清单分页封装（024 批次5②）。"""

    items: List[ArtifactItemOut]
    total: int
    page: int
    size: int


class MessageOut(BaseModel):
    """消息回放元素（content 为 content_json 解析后的对象）。

    tokens/latency/model 仅 assistant 行有值（admin 调试悬浮 R2-15 数据源，
    业务用户前端不展示）。
    迭代 4（D4-7/D4-8）：role 枚举扩展 'tool'（msg_type='tool_call'，折叠块回放
    数据源）；assistant 行增加 artifacts 数组（无产物为空数组，缺省不破坏旧前端）。
    迭代 7（§7.6 / D7-19）：meta_json 透传 RAG 注入留痕四字段（NULL→null，
    导出/追溯数据源，前端本期不渲染）。
    """

    id: int
    seq: int
    role: str
    msg_type: str
    content: Dict[str, Any]
    truncated: bool
    model: Optional[str]
    tokens_in: Optional[int]
    tokens_out: Optional[int]
    latency_ms: Optional[int]
    created_at: Optional[str]
    artifacts: List[ArtifactOut] = Field(default_factory=list)
    meta_json: Optional[Dict[str, Any]] = None


class MessagesUsageOut(BaseModel):
    """会话级 token 用量汇总（批次 N+1：resume 回放 token 用量）。

    last_tokens_in/out=最后一轮 ok LLM 调用的 prompt/completion（≈当前上下文，
    对标 Codex last_token_usage）；total_tokens=会话累计消耗（SUM ok 记录，含工具轮）；
    estimated=True 表示最后一轮 usage 为估算值（前端指示器标 ≈）。
    无任何 ok 记录时 usage 为 null（旧数据/纯 mock 会话）。
    """

    last_tokens_in: Optional[int]
    last_tokens_out: Optional[int]
    total_tokens: int
    estimated: bool = False


class MessageListOut(BaseModel):
    """消息分页回放封装（PRD 5.4：先最近 20 条，上拉加载更早）。

    usage 仅首屏（无 before_seq）返回；上拉加载更早不重复计算。
    """

    items: List[MessageOut]
    has_more: bool
    usage: Optional[MessagesUsageOut] = None


class AdminSessionListItemOut(BaseModel):
    """管理面会话列表元素（024 批次5③ GET /chat/admin/sessions，session:read）。"""

    id: int
    title: str
    agent_code: str
    status: str
    source: str = "user"
    user_id: int
    username: str
    user_name: str
    message_count: int
    created_at: Optional[str]
    updated_at: Optional[str]


class AdminSessionListOut(BaseModel):
    """管理面会话列表分页封装（024 批次5③）。"""

    items: List[AdminSessionListItemOut]
    total: int
    page: int
    size: int


class AdminMessageOut(BaseModel):
    """管理面原始消息行（024 批次5③：原始消息流+meta，含已撤回墓碑行）。

    content/meta 为 JSON 解析后的对象（解析失败按原字符串兜底）；
    hidden=True 为撤回墓碑行（管理面原样展示，用户侧全部不可见）。
    """

    id: int
    seq: int
    role: str
    msg_type: str
    content: Any
    meta: Optional[Any] = None
    hidden: bool
    truncated: bool
    model: Optional[str] = None
    tokens_in: Optional[int] = None
    tokens_out: Optional[int] = None
    latency_ms: Optional[int] = None
    created_at: Optional[str]


class AdminSessionDetailOut(BaseModel):
    """管理面会话原始详情（024 批次5③ GET /chat/admin/sessions/{id}，session:read）。"""

    session: Dict[str, Any]
    messages: List[AdminMessageOut]
