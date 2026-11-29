# M10 Agent 迭代 7 验收报告（RAG 知识库）

- 迭代周期：2026-08-29 ~ 2026-09-01
- 验收人：主理人（齐活林 SOP 团队编排，全程独立核验、不采信报告只验收证据）
- 验收结论：**T06 签核通过，三件套定版全绿**；待 QA 对抗验收后 GO 封版
- 本迭代定位：第一期平台期收官迭代

## 1. 交付范围

1. 知识库管理：建库/改名/启停/删除（40902 绑定保护）、三类型文档上传（pdf/docx/xlsx，20MB/200 份上限；KB_ALLOWED_EXTS 口径，txt 为 40001 负例）、重传替换、reparse、failed 明示
2. 解析管道：调度器 leader 拾取（D7-12）+ CTE+UPDLOCK/READPAST 原子认领（D7-13）+ 僵尸 parsing 600s 回收 + blocked_model 双向流转
3. 分块与嵌入：512 est-token/重叠 64/seq 1 起连续、bge-m3 本地嵌入（4096 维恒等）、L2 归一化点积余弦
4. 检索：向量路 min-max 归一 + jieba 关键词路 0.7/0.3 融合（D7-15）、KeywordEngine FTS 开关（D7-16，代码就绪+回落演练）
5. RAG 注入：KB_CONTEXT 独立 system 段 + 注入过滤复用 R5 三层防线 + 3s 线程护栏（N2）+ 2000 est 预算 + meta_json 四字段留痕（D7-18/D7-19）；task 会话同管线复用（A1⑦）
6. 前端：知识库管理页 + 绑定面板 + demo 零可见 + 撤点即时性（横幅静默隐藏面）
7. 监控：kb badge resolver（failed 全量计数口径，附录 D-1）

## 2. A1/A2/A3 签核（对照 PRD §6 逐条）

### A1 功能闭环：通过

- smoke 知识库全链闭环实测：三类型上传全 done（embedding 恒 4096/seq 1 起连续）→ chunk 抽样一致 → 测试台近义命中三路分 → 绑 general-agent demo 对话 meta_json 四字段+命中考勤文档 → 解绑零注入 → 重绑恢复 → 同名重传 replaced:true 且 chunk 全量 V2
- 任务执行器 RAG 注入：task 会话（sid=5440）助手消息 meta_json 含 kb_hit_count=1+kb_doc_ids（管线复用实证 A1⑦）
- golden set 12/12、kb_drill D1~D9 全 PASS

### A2 权限与安全：通过

- demo 直调 7 个 /kb/* 端点全 40301，目录 snapshot 无 dev-kb/kb:manage
- 撤点即时性：授 kb:manage→建库成功；撤点后旧 token 即 40301
- 错误码矩阵：40001×4 / 40901 / 40902（文案含「已绑定 1 个」）/ 40903 逐条落证
- 审计九动作逐条落库；敏感串扫描 6 探针全 0 命中
- 前端零硬编码扫描 78 个文件业务文案命中=0

### A3 非功能：有条件通过（N3 裁定）

- N1（检索延迟）/N2（3s 护栏）/N4（零硬编码）等全项通过
- **N3「管道期对话延迟不劣化」**：实测 +67.9%（空转中位 1755ms vs 满载 2947ms，n=6，零 5xx，分布重叠，云端抖动主导）超 ±20% 阈 → 主理人裁定「有条件通过（known issue 记录接受）」不阻塞封版，依据 PRD R7-03 预授权（附录 D 第 9 条）。**n=30 复测（2026-09-01，含 DeepSeek 直连对照组）已收口：C/B=+40.0% 仍超阈但量级下修，嵌入争抢边际影响 +683ms 确证，维持原裁定**（详见附录 D 第 9 条复核记录）

## 3. 质量数据（主理人亲跑定版基线，2026-09-01）

| 套件 | 结果 | 证据 |
|---|---|---|
| pytest 全量 | **429/429 全绿**（2:21） | logs/t06_signoff_pytest4_20260901_015*.log |
| smoke_test 全量 | **47/47 PASS** | logs/t06_smoke_final_20260901_015*.log |
| check_seed | **149/149** | smoke 内机器断言复核 |
| 前端联调（真实浏览器 8 场景） | **8/8 PASS exit=0** | logs/qa_iter7_ui_real_final2_20260901_075326.log + 9 截图 |
| vue-tsc | 0 错误 | F-01 修复后实测 |
| wheels 离线包 | 38 个齐备（zip 校验有效） | python-multipart 0.0.32 已在位（纠正此前缺口误判） |

## 4. 关键事件与技术决策

1. **eng-t06 子代理 502 失败**：落盘 95%，主理人亲执定版收尾（同 T03 先例）
2. **在线管道抢认领测试文档（已破案已处置）**：8100 在线服务管道 leader 用同一原子认领 SQL 抢先消费 pytest 上传的 pending 文档（共享 M10AIAgent 库）→ 定版口径 = NSSM 设 `M10_SCHEDULER_DISABLED=1` 暂停在线管道跑 pytest，跑毕 reset 复原（applock `m10agent:scheduler` 持有者恢复实证）
3. **F-01 前端缺陷（已修）**：KbBindingPanel `Promise.all` 耦合两路独立资源，options 429 整拒致绑定数据被丢弃、面板误翻错误态 → `Promise.allSettled` 解耦（附录 D 第 10 条）
4. **F-02 QA 脚本缺陷（已修）**：收尾复原路径未抗 429（DELETE 不验状态留残留、改密裸异常）→ `_req_with_retry` 退避+核验+可读报错（附录 D 第 10 条）
5. **「连接池污染」翻案（附录 D 第 11 条）**：池探针实测无永久泄漏——三次全量跑的 QueuePool 耗尽为负载敏感型瞬时争用（bge-m3 冷加载+高负载），安静环境全量复跑 429/429 全绿且耗时仅 1/3；全量验收须在安静环境执行
6. **test_multi_round_context 适配修复（附录 D 第 11 条）**：迭代 2 旧断言未适配迭代 7 RAG 注入形态（种子库绑定 general-agent，模型暖时多一条 KB_CONTEXT system 段）→ 断言剔除 KB_CONTEXT 段，与注入与否解耦
7. **N3 裁定**（附录 D 第 9 条，见 §2 A3）
8. **spike 余弦断言口径定稿**（附录 D 第 8 条）：近义对 >0.6 且方向 gap >0.25

## 5. 遗留与交接（转迭代 8 业务期）

1. ~~N3 复测~~ **已收口（2026-09-01）**：n=30 三对照组（含 DeepSeek 直连对照）复核，C/B=+40.0% 量级下修，维持「有条件通过」裁定；客户现场若反馈对话卡顿，启用管道 niceness/分时段预案
2. FTS 真机切换：待 DBA 安装组件后复验（docs/iter7-DBA-FTS前置任务.md 已就绪），不占本期验收
3. ~~用户 DBA 待办：M10CloudBH 建 v_agent_receive_tracking 视图~~ **已收口（2026-09-01）**：视图按附录 C.1 建成（11 行）并注册 erp-main（视图 id=1317），预览 200 实测通过
4. 文档勘误（低优先）：007 DDL §5.4 注释 seq 0 起假设滞后（实际 1 起）
5. 全量验收纪律：pytest 全量须在安静环境执行；高频验收脚本复跑间隔 ≥120s 限流冷却窗口

## 6. 签核

- **T06（验收与定版）：签核通过**（2026-09-01，主理人）
- 三件套定版：pytest 429/429 + smoke 47/47 + check_seed 149/149，8100 管道已复原（health 200 + applock 持有者实证）
- 下一步：QA 对抗验收（A1/A2/A3 逐条核对+独立挑刺）→ iter7-QA验收报告.md → GO 封版 = 第一期平台期收官
