# M10 Agent 迭代 2 验收报告（对话闭环）

**最终结论：GO（QA 总验收通过，唯一 P2 缺陷入迭代 3 backlog，不阻塞本期）。**
**签核日期**：2026-08-30 ｜ **签核人**：主理人齐活林（全部关键项经本人独立复跑/实测，非采用自报）
**QA 结论**：带条件 GO（严过关独立复验，107 项用例全绿，P0/P1 零发现）

---

## 1. 交付范围

SSE 流式对话闭环（真实 DeepSeek）+ 消息持久化与多轮上下文 + LLM 网关故障兜底 + llm_call_log 计量 + 历史会话管理 + 强制改密 + 前端对话 UI + P2 清扫（username 白名单/favicon/stats 注释）。

| 任务 | 内容 | 工时 | 结果 |
|---|---|---|---|
| T01 | 002 迁移（llm_call_log/扩列/token_version）、配置、前端依赖、favicon | 8h | ✅ |
| T02 | LLM 网关（httpx 薄封装）、chat_service、SSE 端点、计量、限流桶 | 26h | ✅ |
| T03 | sessions 6 接口、change-password、username 白名单、stats 注释 | 14h | ✅ |
| T04 | SSE 客户端、50ms 合帧、消息流、三态输入卡、历史页、改密页 | 28h | ✅ |
| T05 | mock 故障注入、smoke 扩充、真实联调、签核 | 12h | ✅ |

合计 88h ≈ 11 人日，双轨并行实际约 1 个工作日（AI 团队）。

## 2. A1/A2/A3 签核（对照 PRD §6 逐条）

### A1 对话闭环：通过
- 首 token 实测 1561ms（spike）/ 2145ms（前端帧级探针），≤3s 达标
- 流式逐帧铁证：72 帧、帧间隔 avg 18.3ms/max 84ms（vite proxy 无缓冲，R1 风险正式关闭）
- 多轮上下文：30+ 条长会话真实触发截断（done.context_truncated=true，tokens_in=102251 真实 usage）；轻提示按会话去重
- 中断链路：生成中停止 → 716 字保留+truncated 标记 → 刷新回放标记仍在（库内 truncated=1）
- 落库全要素：session 标题前 20 字、双行 seq、tokens/latency/model、llm_call_log 链式计量

### A2 故障与权限：通过
- 故障注入 5/5：超时 flash×2→pro 兜底（三行链式 attempt/retry_of）；401 直跳 pro；429 走满三段→50301；慢速 15s 心跳兜底；客户端断开 truncated=1 落库
- 敏感串红线：50301 全场景响应体 key/Traceback/认证错误串扫描 0 命中；统一文案「智能体暂时开小差了，请稍后重试」
- 权限矩阵：无 agent:chat → 40301；智能体下线 → 40304；chat 独立限流桶 30/分（第 31 次 42901）；改密后旧 token 全端 40102

### A3 历史与改密：通过
- 会话隔离：demo 列表仅本人、直达 admin 会话 40401（不暴露存在性）；软删消息行物理保留（用户拍板①）
- 重命名/置顶/软删全链路真实库验证，审计 session.rename/delete/pin 落库
- 强制改密：must_change_pwd=1 强制跳改密页+守卫弹回；改密成功旧 token 40102、新密码可登；种子密码终态 Admin@123/Demo@123（已复核）
- 同形防护："admin "尾空格登录 40101、注册 40001；硬编码扫描 35 文件 0 命中

## 3. 质量数据（主理人亲跑基线）

- pytest **85/85**（迭代 1 的 42 全量回归不翻绿）
- smoke **12/12**（含真实 chat SSE 断言）
- check_seed **45/45**（种子铁律：16 业务智能体=0、通用智能体=1）
- 缺陷：T04/T05 联调期前端侧 0、后端侧 0

## 4. 关键技术决策（架构+工程现场决策，均已记录）

1. LLM 网关自研 httpx 薄封装（不引 LiteLLM，离线 wheel+单供应商；留扩展点）
2. SSE=POST+fetch/ReadableStream；15s 心跳帧；delta 已下发后失败不重试（防重复文本）
3. 重试回退链 flash→flash→pro，每次尝试独立落 llm_call_log
4. 中断落库 finally+asyncio.shield+独立 DB session；chat 独立限流桶不计通用桶
5. 故障注入走环境变量覆盖（pydantic-settings 优先），不动只读 .env；nssm 清覆盖必须用 unset（坑已入 README）

## 5. QA 总验收（严过关独立复验，2026-08-30）

**107 项用例全绿**（安全矩阵 26 / 截断边界 9 / 故障注入 27 / 改密×在飞+限流 8 / 前端 29 / 真实 DeepSeek 8）；回归三件套亲跑：pytest 85/85、check_seed 45/45、smoke 12/12。

### P2 缺陷（1 个，入迭代 3 backlog）
- **P2-1 同会话生成中并发第二条被受理**：落库序 user,user,assistant,assistant 交替破缺，第二条上下文缺失首条问答。触发面仅双击/双标签页绕过前端三态闸门，无数据损坏无越权。处置：后端加"会话在飞流互斥"（40901/42901 拒绝）或契约化接受，迭代 3 修复+回归。

### 观察项（契约未定义，非缺陷）
- 改密不掐断在飞 SSE 流（入口校验设计自洽，建议迭代 3 契约化）
- 第 21 条消息被 recent_n=20 窗口裁掉时 context_truncated=false（与 §7.2 算法字面一致）
- 首 token 浏览器真实路径三轮 1011/1444/1916ms 全部 ≤3s（QA 独立复测，与开发口径一致）
- 迭代 1 P1 回归：双候选旧开发密钥伪造 admin 均 40102（整改持续有效）

## 6. 遗留与交接（转迭代 3）

- **迭代 3 backlog**：P2-1 在飞互斥修复+回归；QA 建议 5 条（ARR/IIS 反代 SSE 缓冲 spike 提前到迭代 3、tool_call/artifact 保留事件前端容错模糊测试、estimated 与 usage 口径在统计页区分展示、改密×在飞流竞态契约化）
- **范围顺延项**（PRD 红线）：tool_call/Function Calling、artifact 渲染——迭代 3 候选
- 库内验收数据：会话 255（admin 含 truncated）/258（demo）保留；QA 自产数据已全清；t05tmp 禁用用户待清
- 测试脚本：%Temp%\m10-qa-iter2\（可复跑）
