"""应用配置（pydantic-settings）。

职责（4.1 节）：加载仓库根 .env（只读引用、禁止修改），拼装 SQLAlchemy URL、Redis URL、JWT 参数。

关键决策：
- D-2  连接串显式 Encrypt=no&TrustServerCertificate=yes（ODBC 18 与 SQL Server 2016 RTM 握手风险）
- D-12 JWT_SECRET 由 install.ps1 渲染 .env 时现场随机生成注入（96 位 hex）；
  无 JWT_SECRET 时启动 fail-fast（P0-3 2026-09-04：原静默回退开发密钥，攻击者可
  用公开常量伪造任意 token），仅显式 M10_ALLOW_DEV_JWT_SECRET=1 才回退并 WARN
"""
from __future__ import annotations

import logging
import os
import urllib.parse
from functools import lru_cache
from pathlib import Path
from typing import List, Optional

from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger(__name__)

# backend/app/core/config.py → 向上三级即仓库根（core → app → backend → 仓库根）
REPO_ROOT = Path(__file__).resolve().parents[3]
ENV_FILE = REPO_ROOT / ".env"

# D-12：开发缺省 JWT 密钥——仅在显式 M10_ALLOW_DEV_JWT_SECRET=1 且无 JWT_SECRET 时
# 回退使用（P0-3 fail-fast，见 get_settings）；生产由 install.ps1 渲染 .env 注入随机密钥
_DEV_JWT_SECRET = "m10agent-dev-only-jwt-secret-do-not-use-in-prod"

# D4-12：工具结果注入过滤模式清单（R4-11，P1；config 常量可调）。
# 工具 content 序列化后、回填 LLM 前单点执行（tool_service 出口统一过滤，4 工具全覆盖）；
# 消费方按 re.IGNORECASE 编译；命中片段替换为「[已过滤]」并记安全审计 security.injection
# （detail 不含原始命中内容，仅记片段 sha256 前 12 位供溯源）。
TOOL_INJECTION_PATTERNS: List[str] = [
    r"ignore (all )?(previous|above) instructions",
    r"disregard (all )?previous",
    r"忽略(以上|之前|所有)(的)?(指令|指示|要求)",
    r"<\|im_start\|>",
    r"<\|im_end\|>",
    r"\[INST\]",
    r"<<SYS>>",
    r"(?m)^\s*system\s*[:：]",  # 行首伪造 system 标记
]


class Settings(BaseSettings):
    """全局配置。字段与仓库根 .env 的键一一对应（大小写不敏感，环境变量优先）。"""

    model_config = SettingsConfigDict(
        env_file=str(ENV_FILE),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # ---- 应用库（默认 SQLite 本机单文件；APP_DB_KIND=mssql 回退 SQL Server 2016 RTM）----
    app_db_kind: str = "sqlite"             # sqlite | mssql（APP_DB_KIND）
    app_db_path: str = "data/m10agent.db"   # SQLite 库文件路径（相对仓库根或绝对路径）
    app_db_server: str = "localhost,1433"
    app_db_database: str = "M10AIAgent"
    app_db_user: str = "sa"
    app_db_password: str = ""

    # ---- API 落库 warehouse（2026-12-05 API 连接与数据落库）----
    # 业务明细表落独立库文件，与应用库（元数据 + 迁移校验面）隔离；
    # 多 API 连接共写这一个库，表名以 api_<conn>_<job> 命名空间区分。
    warehouse_db_path: str = "data/m10warehouse.db"
    api_max_rows: int = 500000          # 单作业单次拉取行上限
    api_max_bytes: int = 20971520       # 单响应字节上限（20MB）
    api_max_pages: int = 200            # 分页护栏（防服务端恒定值死循环）
    api_max_cell_chars: int = 4000      # 单元格文本截断长度
    api_allow_hosts: str = ""           # 逗号分隔主机白名单；空=允许任意 http(s)（本机单用户默认）
    api_sync_history_keep: int = 200    # 每作业运行历史滚动保留行数

    # ---- LLM（迭代 2 对话闭环使用）----
    deepseek_api_key: str = ""
    deepseek_base_url: str = "https://api.deepseek.com/v1"
    llm_default_model: str = "deepseek-v4-flash"
    llm_fallback_model: str = "deepseek-v4-pro"
    # 视觉通道（2026-10-17 图片附件）：本轮消息含 kind=image 附件时强制路由到该
    # 通道 code（须为 model_channel 中 active 行）；空串=视觉未配置（带图请求 40001）
    vision_channel_code: str = "glm-flash"

    # ---- 语音转写 ASR（2026-10-17 录音入口）：本地 faster-whisper（ctranslate2，
    # 无 torch 依赖）；asr_enabled=false 时端点恒 50301，前端按钮隐藏 ----
    asr_enabled: bool = True
    asr_model_size: str = "base"            # tiny/base/small/medium（首用自动下载）
    asr_device: str = "cpu"
    asr_compute_type: str = "int8"
    asr_max_upload_mb: int = 25

    # ---- 附件实体上传（2026-10-19 单文件二进制落盘）：非文本白名单文件实体上传
    # 到服务端 uploads 暂存目录，引用条目携带服务端绝对路径供模型直接调
    # read_local_file（docx/doc 服务端解析文本），不再向用户询问本机路径 ----
    attach_upload_dir: str = ""             # 落盘根（空=REPO_ROOT/uploads；ATTACH_UPLOAD_DIR 可覆盖绝对路径）
    attach_upload_max_mb: int = 20          # 单文件大小闸（前端预筛同值；端点硬闸）

    # ---- LLM 超时与上下文窗口（迭代 2 / D2-6）----
    # 超时与窗口值是模型属性而非环境机密，硬编码在此（.env 只读禁改）；
    # 换模型时同步调整窗口常量（当前口径：DeepSeek V3 系 64K 上下文）。
    llm_connect_timeout_seconds: float = 5.0    # 连接超时
    llm_read_timeout_seconds: float = 30.0      # 流式读超时（相邻 chunk 间隙上限）
    llm_total_timeout_seconds: float = 120.0    # 单次调用总预算（含流式全程）
    llm_report_timeout_seconds: float = 600.0   # 报告轮总预算（save_report 在本轮工具中时生效——
    # 完整 HTML 报告以工具参数内联生成，单次生成可超 120s 全局预算，2026-09-08 实证 timeout）。
    # 2026-10-07 300→600：glm-flash 两个成本看板会话（90591/90595）报告轮 300s 双超时实证——
    # 弱模型出大 HTML 超 300s，600s 给足生成余量（会话 90595 同轮成功轮实测 240s）
    # 2026-09-12 空转批次：正文空闲超时——相邻 content delta 间隔上限。推理型通道
    # （glm-flash 实证）思考帧 reasoning_content 持续到流但不计 content，30s 读超时
    # 防不住"光思考不输出"，报告轮只能等 300s 总预算兜底；此值让空转在 120s 处
    # 快速失败回重试链。须大于正文型模型最长合法间隔（deepseek-v4-flash ok 峰值 88.5s）
    llm_content_idle_timeout_seconds: float = 120.0
    llm_context_window_tokens: int = 64000      # 模型上下文窗口（DeepSeek V3 系 64K）
    llm_context_recent_n: int = 20              # 上送最近消息条数上限
    llm_context_warn_ratio: float = 0.8         # est_tokens > 窗口×0.8 → done.context_truncated=true
    # ---- 长会话压缩（ADK 对照收口 #125；平台治理口径非环境机密，.env 只读禁改）----
    chat_compaction_enabled: bool = True        # 滚动摘要压缩总开关（False=退回丢最旧单机制）
    chat_compaction_trigger_tokens: int = 30000  # 上一回合真实 prompt_tokens 合计 ≥ 此值触发压缩（64K 窗口约 47% 提前量，摘要后下轮上下文回落预算内）
    chat_compaction_keep_recent: int = 6        # 压缩时保留最近完整回合消息数不压（6 条=3 回合；边界对齐 user 起始）
    # ---- 装配预热（codex 对照批次 N；平台治理口径非环境机密，.env 只读禁改）----
    chat_prefetch_enabled: bool = True          # RAG/记忆两步并行预取总开关（False=全串行=原行为）
    chat_prefetch_wait_seconds: float = 8.0     # 预取 future 消费等待上限（超时回落串行；RAG 内层已有 3s 护栏，8s 为含 DB 查询的安全上界）
    chat_naming_timeout_seconds: float = 20.0   # 会话自动起名单次调用总预算（独立于 120s 全局）
    chat_memory_extract_timeout_seconds: float = 30.0  # 2.1.47 记忆提炼/整合单次 LLM 调用总预算（后台任务，独立于对话流）

    # ---- ERP 数据源（迭代 3 使用，迭代 1 不连接、禁止改动 M10CloudBH）----
    erp_server: str = ""
    erp_database: str = ""
    erp_user: str = ""
    erp_password: str = ""
    # 迭代 8 / D8-10：erp-k3 数据源（K3 业务账套）库名常量，OS 环境变量
    # ERP_K3_DATABASE 可覆盖（换真实账套只改环境变量+重跑 DBA 脚本，.env 只读禁改）；
    # 主机/账号/密码复用上方 erp_server/erp_user/erp_password（同实例实测）
    erp_k3_database: str = "AIS20260424143620"

    # ---- 数据源连接器阈值（迭代 3 / D3-3~D3-6；后台可调，PRD R3-11）----
    # 超时/行数/并发/限流/池参数是平台治理口径而非环境机密，硬编码默认值在此（.env 只读禁改）。
    ds_test_timeout_seconds: int = 5        # 连接测试 login timeout + 探活合计预算（D3-4，A1① ≤5s）
    ds_preview_timeout_seconds: int = 30    # 预览 pyodbc conn.timeout 熔断（D3-5④，超时 → 50401；15→30 成本视图复杂查询实证超时）
    ds_preview_max_rows: int = 100          # 预览行数硬上限（limit>100 按 100 执行且 truncated=true）
    ds_preview_default_rows: int = 20       # 预览默认行数
    ds_preview_global_concurrency: int = 3  # 预览全局并发 Semaphore（非阻塞获取，第 4 个 42901，D3-6）
    ds_rate_limit_per_minute: int = 60      # ds 独立桶 rl:ds:{sub} 60 次/分/用户（test/preview/对话工具共享；10 桶时 LLM 多工具轮一轮 10+ 查询必触顶，42901 连锁淘汰后半数查询）
    ds_pool_size: int = 1                   # 每数据源 engine 池 pool_size（D3-3）
    ds_pool_max_overflow: int = 2           # 池 max_overflow（单数据源最多 3 物理连接）
    ds_pool_timeout_seconds: int = 5        # 池取连接超时
    ds_pool_recycle_seconds: int = 1800     # 池连接回收周期（与应用库 engine 同口径）
    chat_inflight_ttl_seconds: int = 600    # 在飞互斥条目 monotonic 过期防呆（D4-2：工具循环最坏 4×120s+3×15s≈525s，180s 会破窗，525+75 富余）

    # ---- 工具链（迭代 4 / D4-2/D4-6；工具循环与结果回填阈值，平台治理口径非环境机密）----
    tool_max_rounds: int = 8                # 工具循环最大轮次（round>8 时 tools=[] 强制收尾；多步联网技能如 digital-hunter 需 15+ 次搜索跨多轮，3 轮会中途截断——2026-09-08）
    tool_result_max_chars: int = 4000       # 工具结果回填 LLM 的字符上限（超限砍 rows 采样 + truncated_for_llm=true，D4-6）
    # ---- 工具硬超时与受限重试（ADK 对照收口 #123；平台治理口径非环境机密，.env 只读禁改）----
    tool_call_timeout_seconds: int = 60     # 单次工具执行硬超时预算（心跳循环 deadline 判定；超时→结构化 50401 回填，在途线程不可杀、结果丢弃同 D4-2 abort 语义；guardrails.timeout_sec 可按 agent 覆盖，clamp 5..600）
    tool_retry_attempts: int = 1            # 工具失败追加重试次数（仅 4 数据工具且 outcome retryable=True——50401 瞬态类；0=不重试；写副作用工具永不重试）
    skill_catalog_max_chars: int = 6000     # SKILL_CONTEXT 技能清单总额预算（codex 对照 B-4：超限截断+提示行，防技能数量膨胀撑爆 system_prompt；单条描述另有 ≤100 截断）
    # 2026-10-17（048）：install_skill 对话安装工具的服务端技能包目录（相对仓库根）。
    # 管理员预置 <code>.zip 于该目录后，持 skill:manage 的用户可在对话内自主安装；
    # 工具只读该目录（白名单解析+越界拒绝），不开外联通道
    skill_market_dir: str = "skill_market"

    # ---- JWT（D-3 PyJWT / D-8 refresh 旋转 / D-12 密钥来源；P0-3 无密钥 fail-fast）----
    jwt_secret: str = ""
    jwt_algorithm: str = "HS256"
    access_token_expire_seconds: int = 7200    # access 2h
    refresh_token_expire_seconds: int = 604800  # refresh 7d

    # ---- Redis / Memurai（限流计数、登录失败锁定、token 吊销列表）----
    # ---- Redis/Memurai（限流/登录锁定/jti 吊销）----
    redis_url: str = "redis://localhost:6379/0"
    # 本机化（2026-11-28 拍板①）：None=自动（sqlite→进程内兜底；mssql→Redis）；
    # 显式 true/false 强制（REDIS_ENABLED=true/false）
    redis_enabled: Optional[bool] = None

    # ---- 安全策略（7.1 节；测试环境可用同名环境变量覆盖）----
    login_rate_limit_per_minute: int = 5    # 登录 5 次/分/IP
    api_rate_limit_per_minute: int = 120    # 认证接口 120 次/分/用户（R10-fix 实测：SPA 快速切页峰值约 60 调用/分，30 桶会被正常浏览打爆致整站错误面板；保留滥用防护量级）
    chat_rate_limit_per_minute: int = 30    # 对话独立桶 rl:chat:{sub} 30 次/分/用户（迭代 2 / D2-7，与通用桶并存双计）
    open_rate_limit_per_minute: int = 120   # 对外数据面独立桶 rl:open:{sub} 120 次/分（043；sys_config dataapi.global_rate_per_minute 热调优先）
    # 迭代 5 / D5-1/D5-3：以下两个常量的默认值已迁移 security_policy 表（005 种子默认行=
    # 5 次/600s，与本常量完全一致），运行期一律读表（经 security_service）；
    # 常量仅保留作「种子默认值来源与策略行缺失兜底」的兼容参考，不再作为运行时判定依据
    login_fail_lock_threshold: int = 5      # 【兜底/种子默认】同账号连续失败 5 次锁定
    login_lock_seconds: int = 600           # 【兜底/种子默认】锁定时长 10 分钟

    # ---- 管理后台（迭代 5 / D5-1/D5-7~D5-9/D5-14；平台治理口径非环境机密，.env 只读禁改）----
    security_policy_cache_ttl_seconds: int = 60   # security_service 进程内 TTL 读穿缓存（D5-1；多 worker 最坏 60s 收敛，单进程写后即时刷新）
    purge_startup_interval_hours: int = 24        # 启动懒自动间隔锚（D5-9：purge_last_run_at 距今 ≥24h 或 NULL 才执行）
    purge_batch_size: int = 200                   # 会话清理分批大小（D5-7：批内单事务、批间独立提交）
    audit_export_max_rows: int = 10000            # 审计 CSV 导出行数护栏（D5-14：超限 40001 先收窄筛选）

    # ---- 调度器与定时任务（迭代 6 / D6-3~D6-5/D6-7/D6-14；平台治理口径非环境机密，.env 只读禁改）----
    # 破例收窄面（拍板①）：唯一常驻=主事件循环内一个受 sp_getapplock 选主约束的
    # AsyncIOScheduler 调度循环（共享约定 39/40）；以下常量化便于演练调快（R1 缓释）。
    task_exec_timeout_seconds: int = 300          # 单任务执行超时（D6-5：asyncio.wait_for 预算，超时 status='timeout'）
    task_max_enabled_per_user: int = 20           # 启用中任务每用户上限（D6/约定 43：第 21 个 40001）
    scheduler_leader_lock_name: str = "m10agent:scheduler"  # sp_getapplock 资源名（共享约定 40：禁字面量散落）
    scheduler_leader_retry_seconds: int = 15      # 未持锁实例重试获取间隔（D6-3③）
    scheduler_leader_probe_seconds: int = 10      # 持锁保活探针间隔（D6-3③：锁连接 SELECT 1，异常即失锁）
    scheduler_misfire_grace_seconds: int = 300    # per-job misfire_grace_time（D6-4：实例抖动 5 分钟内补跑一次，coalesce=True）
    task_run_orphan_seconds: int = 600            # 孤儿 running 行改写阈值（D6-7④：leader 获取锁时将超龄 running 行改写 error）

    # ---- 运行时效果队（2.1.73 / dsh-superagent 对照 P0；平台治理口径非环境机密）----
    # Passes 循环 + 持久 effect 队（sys_effect，055 DDL）移植自 dsh-superagent
    # src/app/effects.ts + passes.ts：单进程内多任务交错推进、崩溃可恢复；
    # 「暂时不能做」（later）与「失败」（fail）分离。M10_EFFECTS_DISABLED=1 跳过（pytest）。
    effect_poll_seconds: float = 2.0        # Passes 循环拾取间隔
    effect_batch_size: int = 4              # 单轮认领上限（dispatch 协程数上限）
    effect_fail_backoff_seconds: int = 60   # 失败重试退避（next_run_at = now + 该值）
    effect_max_attempts: int = 3            # 默认最大失败尝试次数（attempts=累计失败次数，later 不计）
    effect_task_concurrency: int = 1        # 任务执行并发槽（原 _exec_lock 全局串行可配置替身；1=行为不变）

    # ---- 知识库 RAG（迭代 7 / D7-11~D7-22；平台治理口径非环境机密，.env 只读禁改）----
    # 风格同 ds_*/scheduler_* 先例：Settings 字段同名小写自动映射 OS 环境变量覆盖
    # （KB_FILES_DIR/KB_EMBEDDING_MODEL_DIR/KB_KEYWORD_ENGINE 可外置，M10_KB_PIPELINE_DISABLED
    #  为进程开关由 main.py 直读环境变量，不在本表）。
    kb_chunk_tokens: int = 512              # 分块上限（est_tokens 标尺，D7-11：ceil(chars/2)，≈1024 字符）
    kb_chunk_overlap: int = 64              # 分块重叠（est_tokens 标尺，D7-11，≈128 字符）
    kb_max_file_bytes: int = 20971520       # 上传单文件硬上限 20MB（40001，附录 D 假设⑤应用层读流后判定）
    kb_max_docs_per_base: int = 200         # 单库文档数上限（第 201 份 40001）
    kb_max_text_chars: int = 2000000        # 单文档解析文本截断阈值（超限截断并 error_summary 注明）
    kb_inject_budget_tokens: int = 2000     # RAG 注入段预算（est_tokens，按融合分降序整条取舍，D7-18④）
    kb_inject_timeout_seconds: int = 3      # 注入整体超时护栏（超时放弃注入照常对话，N2，D7-18⑥）
    kb_top_k_default: int = 6               # 检索默认 top_k（测试台/注入共用）
    kb_top_k_max: int = 20                  # 检索 top_k 上限（§7.4：1..20）
    kb_search_max_candidates: int = 20000   # 预过滤候选硬护栏（超限按 doc_id,seq 截断并 WARN，D7-14③）
    kb_doc_orphan_seconds: int = 600        # 僵尸 parsing 回收阈值（D7-13③，同 task_run_orphan_seconds 口径）
    kb_pipeline_idle_seconds: int = 5       # 管道空队列/非 leader 空转拾取间隔（D7-12③）
    kb_embed_batch_size: int = 32           # 嵌入推理 batch（D7-17③）
    kb_files_dir: str = ""                  # 文档存储根（空=REPO_ROOT/kb_files；KB_FILES_DIR 可覆盖绝对路径，D7-20①）
    kb_embedding_model_dir: str = ""        # 嵌入模型目录（空=REPO_ROOT/models/bge-m3；KB_EMBEDDING_MODEL_DIR 可覆盖，D7-17④）
    kb_embedding_enabled: bool = True       # 嵌入加载总开关（KB_EMBEDDING_ENABLED=false：跳过 torch/sentence_transformers 导入，检索恒走关键词降级——torch 环境损坏时防进程崩溃，2026-10-17）
    kb_keyword_engine: str = "app"          # 关键词打分引擎 app|fts（D7-16；fts 未装组件自动回落 app+WARN）

    # ---- 应用 ----
    app_name: str = "M10 Agent API"
    app_version: str = "2.1.76"
    # P0-1 截断续写（DSH agent-continuation 对照，2026-10-03）：finish_reason='length'
    # 时自动断点续写的最大轮数（0=禁用；缓冲轮/工具轮不续写）
    llm_continuation_max_rounds: int = 2
    # P0-1 mid-turn 原地压缩（Codex 对照，2026-10-05）：工具循环内上下文 est 超
    # 窗口×warn_ratio 时同步压缩（text 轮摘要、工具中间态与保留尾原样）后继续本
    # turn；False=关闭回落既有截断兜底
    llm_midturn_compaction_enabled: bool = True

    app_port: int = 8100  # D-10：后端 dev 端口 8100
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    log_level: str = "INFO"

    @property
    def cors_origin_list(self) -> List[str]:
        """CORS 放行来源列表（开发期为 Vite 5173；DSH 宿主 iframe 场景由
        main.py 的 allow_origin_regex 覆盖任意回环端口，无需在此枚举）。"""
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def is_sqlite(self) -> bool:
        """应用库是否走 SQLite（APP_DB_KIND=sqlite，本机化默认）。"""
        return self.app_db_kind.strip().lower() == "sqlite"

    @property
    def app_db_file(self) -> Path:
        """SQLite 库文件绝对路径（相对路径以仓库根为基准）。"""
        p = Path(self.app_db_path)
        return p if p.is_absolute() else (REPO_ROOT / p)

    @property
    def warehouse_db_file(self) -> Path:
        """warehouse 库文件绝对路径（相对路径以仓库根为基准）。"""
        p = Path(self.warehouse_db_path)
        return p if p.is_absolute() else (REPO_ROOT / p)

    @property
    def warehouse_url(self) -> str:
        """warehouse SQLAlchemy URL（同 app_db_file 口径：Windows 盘符不 percent-encode）。"""
        return "sqlite:///" + str(self.warehouse_db_file).replace("\\", "/")

    @property
    def api_allow_host_list(self) -> List[str]:
        """SSRF 主机白名单（空列表=不限制）。"""
        return [h.strip().lower() for h in self.api_allow_hosts.split(",") if h.strip()]

    @property
    def pyodbc_connect_str(self) -> str:
        """裸 pyodbc 连接串。D-2：显式 Encrypt=no + TrustServerCertificate=yes（开发期）。"""
        return (
            "DRIVER={ODBC Driver 18 for SQL Server};"
            f"SERVER={self.app_db_server};"
            f"DATABASE={self.app_db_database};"
            f"UID={self.app_db_user};"
            f"PWD={self.app_db_password};"
            "Encrypt=no;TrustServerCertificate=yes;"
        )

    @property
    def sqlalchemy_url(self) -> str:
        """SQLAlchemy URL：sqlite=pysqlite 单文件（WAL 在 database.py connect 期开启）；
        mssql=pyodbc odbc_connect 参数整体 URL 编码。"""
        if self.is_sqlite:
            # Windows 盘符路径不可 percent-encode（SQLAlchemy 不还原 %XX，会当相对文件名）
            return "sqlite:///" + str(self.app_db_file).replace("\\", "/")
        return "mssql+pyodbc:///?odbc_connect=" + urllib.parse.quote_plus(self.pyodbc_connect_str)

    @property
    def using_dev_jwt_secret(self) -> bool:
        """是否正在使用开发缺省 JWT 密钥（D-12）。"""
        return self.jwt_secret == _DEV_JWT_SECRET


@lru_cache
def get_settings() -> Settings:
    """获取全局配置单例（进程内缓存）。"""
    instance = Settings()
    if not instance.jwt_secret:
        # P0-3（2026-09-04）：无 JWT_SECRET 启动即失败——原静默回退公开的
        # _DEV_JWT_SECRET，攻击者可伪造任意用户 token；逃生阀仅限显式声明的
        # 本地开发进程（conftest 已设，生产无此环境变量必然 fail-fast）
        if os.environ.get("M10_ALLOW_DEV_JWT_SECRET") == "1":
            instance.jwt_secret = _DEV_JWT_SECRET
            logger.warning(
                "未配置 JWT_SECRET，按 M10_ALLOW_DEV_JWT_SECRET=1 回退开发缺省密钥；"
                "仅限本地开发，禁止生产使用"
            )
        else:
            raise RuntimeError(
                "缺少 JWT_SECRET（P0-3 fail-fast）：生产由 install.ps1 渲染 .env 注入；"
                "本地开发可在仓库根 .env 增补 JWT_SECRET，或显式设置 "
                "M10_ALLOW_DEV_JWT_SECRET=1 回退开发缺省密钥"
            )
    return instance


# 模块级单例，供各 core 模块直接引用
settings = get_settings()
