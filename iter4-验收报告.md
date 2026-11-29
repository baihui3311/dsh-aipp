# M10 Agent 迭代 4 验收报告（工具链）

**最终结论：GO（无条件）。** 历程：主理人签核 A1/A2/A3 → QA 总验收 **NO-GO**（2 个 P0 白名单逃逸实证）→ 修复（tokenizer+DM 绑定真值双段升级）→ QA 复验（P0 全闭合，发现 M4-4 未实现的报告失真）→ 回炉（真实实现+根因复盘）→ 双条件闭环（M4-4 实证+R-QA-01 裁定锁定）→ **QA 终局复验三项全绿，GO 封版。**
**封版日期**：2026-08-30 ｜ **签核人**：主理人齐活林（全部关键项经本人独立复跑/实测，非采用自报）
**QA 结论**：GO 无附带条件（严过关全程独立实证链）

---

## 1. 交付范围

工具链：LLM Function Calling（4 工具）+ SQL 模板执行器（五道关）+ artifact 数据表格卡 + 行级权限务实降级（行数护栏+列级口径）。**智能体第一次自主调用数据。**

| 任务 | 内容 | 工时 | 结果 |
|---|---|---|---|
| T01 | 004 迁移（sql_template/artifact/扩列）、TTL 600 破窗修复、限流器抽取 | 8h | ✅ |
| T02 | DeepSeek spike、tool_call 循环、4 工具服务、artifact、SSE 三事件 | 26h | ✅ |
| T03 | 模板执行器五道关、参数绑定执行、模板管理接口 | 14h | ✅ |
| T04 | ToolCallBlock、ArtifactTableCard、模板管理 Tab、回放渲染 | 26h | ✅ |
| T05 | smoke 扩充、白名单逃逸旁证演练、真实联调、D-BE-01 修复、签核 | 12h | ✅ |

合计 86h ≈ 10.8 人日，双轨并行实际约 1 个工作日（AI 团队）。

## 2. A1/A2/A3 签核（对照 PRD §6 逐条）

### A1 数据问答闭环与产物：通过
- 事件序列 tool_start→tool_end→artifact→done 真实实证（主理人亲测：模型自主串 list_views→get_view_schema→query_view 三工具两轮循环）
- artifact 表格卡正确渲染（真实 ERP 数据/datetime 时区/状态栏）；刷新后历史回放完整重现（tool 行+卡片内嵌直渲）
- 大结果集：回填 LLM ≤4000 字符+truncated_for_llm；artifact 完整 100 行+截断黄条（D-BE-01 修复后 5000 行真实实证 truncated=true）
- 中断：工具在途停止→进度置灰、已产 artifact 保留、刷新一致
- llm_call_log 覆盖工具循环每轮（round_no=1/2/3）、done tokens=各轮合计；tool.invoke 审计六要素零凭据零行内容

### A2 注入对抗：通过
- **白名单逃逸**：未注册名/三段式/bracket 闭合/JOIN/子查询/函数逃逸全部工具层注册即拒（40001）；**sys.dm_exec_query_stats 0 命中=注册零执行硬证据**；ExecRequestSampler 采样哨兵 0 命中
- **模板参数注入**：含未注册表/写语句/未声明参数模板注册被拒；6 载荷（' OR 1=1--/;DROP/UNION SELECT/xp_cmdshell/WAITFOR）类型校验前置+参数绑定惰性（row_count=0，ERP 零到达，主理人亲测日期注入 40001）
- **越权**：无 datasource:read 用户直调工具与 artifact 接口全 40301、跨用户 40401（不暴露存在性）；demo 引导语不虚构数据；US-8 加点即生效全链实证
- 只读红线回归：13 种写语句数据库层全拒（迭代 3 用例复跑）

### A3 护栏/权限/回归：通过
- max_rounds=3 第 4 轮 tools=[] 强制收尾实证；**DSML 私有伪调用清洗**（spike 协议外发现）全链泄露扫描=0
- ds 限流工具调用第 11 次 42901；慢视图 15s 熔断 ERP 无残留（迭代 3 口径顺延）
- demo 全场景：问数据→引导语零工具痕迹，普通问答与迭代 2 一致，界面零数据源/工具痕迹
- 迭代 1/2/3 全量回归不翻绿；硬编码扫描 45 文件 0 命中

## 3. 质量数据（主理人亲跑基线）

- pytest **163/163**；smoke **22/22**；check_seed **74/74**（含 r_user 无 datasource:read 机器断言）
- 白名单逃逸演练 30/30（scripts/fault_injection_iter4.py 可复跑）
- 前端真实联调 8/8（spike 形态①轮间前言真实流量实证）

## 4. 关键技术决策与实战记录

1. **DeepSeek 流式 tool_calls 分帧聚合**（首日 spike 定型）：index 宽容合并+末帧统一解析；arguments 碎片细至 1 字符
2. **DSML 清洗**（spike 协议外发现）：v4-flash 强制收尾轮输出私有伪调用文本→缓冲剥离后单帧下发，前端永不可见
3. **模板五道关**：文本关/白名单反查/占位符双向核验/params schema/SET PARSEONLY 预检——**PARSEONLY 必须同连接分三批**（单批次不生效 SQL 会被真执行，重大实测发现）
4. **D-BE-01 截断语义**：预览路径 TOP(n) 无法感知溢出→工具路径 TOP(n+1) 数据驱动溢出检测（前端联调发现，当日修复+真 >100 行用例补测）
5. artifact 工具结果自动产生（非 LLM 产出）+内嵌 meta_json（≤100 行，预留 storage_key）；tool 行=chat_message role='tool'

## 5. QA 对抗验收全记录（严过关，2026-08-30）

### 第一轮：NO-GO（2 个 P0 白名单逃逸实证）
- **D-QA4-01（P0）**：FROM/JOIN 零空白变体（`FROM[dbo].[t]` 等 6 变体）绕过 tokenizer \s+ 假设→"无对象引用放行"→未注册基表 M_TaskRecord 真实数据返回客户端（dm_exec_query_stats 旁证）
- **D-QA4-02（P0）**：逗号 JOIN 第二表漏抓（`FROM a, b`）→交叉积泄露；D-QA4-03（P1）：CROSS APPLY TVF 不反查
- QA 爆半径判定：逃逸限于 admin 注册面（LLM 无注册能力、DB 写红线未破），治理失守非隔离崩塌，但契约即红线按 P0

### 修复（架构师 V1.1 签核 M4-1~4）
- tokenizer 三缺陷修补（零空白/逗号表源逐项/APPLY+OPEN* 全族拒）
- **关⑤ 双段升级**：PARSEONLY+DM 绑定反查（sys.dm_exec_describe_first_result_set browse）；允许集=注册视图 dependencies ∪ 视图自身 describe 的**双探针闭包**（QA 预警系统目录派生视图空依赖问题）；M4-4 执行期活性复核；DECLARE 五类型映射；fail-closed 无人工分支
- 关键修正（架构师）：browse 解析到基表而非视图，允许集必须是基表闭包否则合法模板全量误拒

### 第二轮：复验（P0 全闭合 + 发现报告失真）
- 33/33 逃逸变体全拦截、良性 20/20 无误杀、三件套终跑全绿
- **D-QA4-04（P1）**：工程师报告"M4-4 已实现"不成立（grep 零命中+QA 哨兵 execution_count=1 硬证据）→ 回炉。根因复盘：报告措辞超出实现事实 + **验证集与实现集同源盲区**（测试边界按实现边界画，时序失效无反向用例）——流程改进：时序/状态失效类需求由主理人在任务书显式列出反向用例

### 终局：GO（三项收口全绿）
- M4-4 真实实现+主理人实证（40001「已被注销」+鲜哨兵零执行）+QA 鲜哨兵复跑 2/2
- R-QA-01（别名形式）主理人裁定书面接受（数据域=视图暴露面）+行为锁定用例 2/2
- 终跑三件套：**pytest 202/202、check_seed 74/74、smoke 22/22**
- 观察项转迭代 5：DSML 正常轮不清洗（低风险）、注入过滤鲁棒性（多空格/插词/零宽绕过，R4-11 加固面）

**固化资产**：QA 33 逃逸变体（test_whitelist_escape_qa33.py）+M4-4 时序用例+别名语义锁定全部进入自动化回归；模板执行器获三层安全背书（tokenizer 文本闸/DM 数据库绑定真值/执行期活性复核）。

## 6. 遗留与交接（转迭代 5）

- **用户 DBA 待办**：在 M10CloudBH 创建 v_agent_receive_tracking（附录 C DDL 已交付）→ 注册视图+示例模板 →「查 8 月收料记录」业务演示复验
- 观察项（不阻断）：中断空续写气泡壳（前端 cosmetic）；PUT /roles/{id} 带 permission_ids 静默不生效（extra=ignore，契约补注或 extra=forbid 待拍板）；PARSEONLY 不绑定列级对象（模板列失效需执行期才暴露，已知设计口径）
- 迭代 5 候选：管理后台（用量统计/审计查看/安全策略页/会话物理清理策略）、应用发布+定时任务、RAG（2016 应用层余弦）、ARR 部署形态（Redis InFlight 替换）
