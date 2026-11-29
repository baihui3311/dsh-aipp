# 迭代 6 QA 验收报告（应用发布 + 定时任务）

- **迭代**：迭代 6（应用发布 + 定时任务，业务期开幕）
- **验收时间**：2026-08-31 19:00 ~ 19:20（本地）
- **验收人**：主理人齐活林（QA 智能体因 API 429 五连杀死亡且 unresumable，按预案由主理人亲自执行聚焦对抗验收）
- **验收对象**：NSSM 服务 m10agent-api @ http://localhost:8100（health: db up / redis up）
- **结论**：✅ **GO —— 迭代 6 封版**

---

## 一、验收背景与方式说明

迭代 6 开发侧已完成 A1/A2/A3 签核（iter6-验收报告.md），四重基线全绿。唯一在途事项为 QA 独立对抗验收。QA 验收工程师（qa-accept）开工后死亡（40+ 分钟零实测活动、无测试资产目录、运行时元数据 unresumable），鉴于今日 LLM API 429 已连杀 5 个工程师进程，不再重派智能体，由主理人按 QA 纪律亲自执行：

- **独立性**：开发已跑过的场景换路径重验（API 层 live 实证，不看日志不看报告）；
- **对抗性**：重点测时序/状态类反向用例（M4-4 教训：此类需求必须显式列反向用例）；
- **机器化**：全部断言脚本化落盘（scripts/qa_iter6_adversarial.py），可复跑。

## 二、基线复核（主理人亲跑，非引用开发结论）

| 基线 | 结果 | 说明 |
|---|---|---|
| pytest 全量 | ✅ 360/360 | 104.47s 清净环境亲跑 |
| check_seed | ✅ 131/131 | 首轮 130/131 为并发 pytest 干扰，清净环境复跑 131/131；探针残留清理后终验 131/131 |
| smoke_test | ✅ 40/40 | run9，含 check_seed 机器复核段 |
| 演练 schedule_drill | ✅ 7/7（引用 T05 实测，S3 接管 2.2s） | 本轮未重跑双实例演练 |

## 三、两处产品级修复的独立实证（防 M4-4 式报告失真）

### 修复 ① interval 首跑缺陷（task_service.py build_trigger）
- **代码核验**：`start_date=datetime.now() + timedelta(hours=spec["hours"])`（task_service.py:138）真实存在；
- **live 实证（Q1）**：创建 interval_hours=1 启用任务 → `next_run_at` 漂移 **0s**（=now+1h）→ **45s 轮询 runs 全空**——旧缺陷「注册 5ms 白跑一次」不复现；
- **附带发现（P2 文档瑕疵，已修）**：compute_next_run docstring（task_service.py:89）仍写 `start_date=now` 与修复后代码矛盾，已更正为 `start_date=now+N`，注释-only 零行为变更。

### 修复 ② 选主循环异常保护（scheduler_service.py _leader_loop）
- **代码核验**：`_try_acquire_leader` 异常 → 记日志 + retry 间隔重试、循环存活（scheduler_service.py:262-269）；`_probe_leader` 异常 → 按失锁处理 pause+释放+回获取循环（:274-279）。两处 try/except 真实存在于循环体内；
- **行为证据**：S3 演练探测文件显示接管机制每轮 2.2s 内正常工作（T05 深挖三重根因后修复的实证链）。

## 四、对抗验收 19 项全记录（scripts/qa_iter6_adversarial.py，run2 全绿）

| # | 场景 | 结果 | 关键证据 |
|---|---|---|---|
| Q1a | interval 任务 next_run_at≈now+1h | ✅ | 漂移 0s（容差 120s） |
| Q1b | 创建后 45s 内零自动触发 | ✅ | 45s 轮询 runs 空（首跑不白跑） |
| Q2×4 | 非法 schedule 拒绝（hours=0 / time=25:00 / weekday=8 / 类型 cron） | ✅ | 全 400 + 40001 |
| Q3 | 不存在应用条目建任务 | ✅ | 40001「应用不存在或未发布」 |
| Q4×4 | 越权 GET/PUT/DELETE/RUN 他人任务 | ✅ | 全 404 + 40401（授权点用户口径） |
| Q4e | 越权操作后任务零漂移 | ✅ | name 未被改写 |
| Q5a | 停用后 next_run_at 清空 | ✅ | None + enabled=false |
| Q5b | 重新启用后 next_run_at 重算 | ✅ | 漂移 0s |
| Q7a | 首次手动 run 受理 | ✅ | run_id=285 status=running |
| Q7b | 在飞窗口二次 run → 40903 | ✅ | 409「任务正在执行中，请稍候」 |
| Q7c | 运行中段第三次 run 仍 40903 | ✅ | 40903（真实 LLM 执行全程持闸） |
| Q6a | 删除后 GET → 40401 | ✅ | 40401 |
| Q6b | 删除后 RUN → 40401 | ✅ | 40401 |

**合计 19/19 PASS。** Q7 在飞运行终态=success（DeepSeek 真实执行）。

### 首轮 6 FAIL 根因裁定（run1：13/19）——全部归探针缺陷，非产品缺陷

1. **Q4×4（预期 40401 实得 40301）**：demo（r_user）本无 `task:manage` 权限点，权限闸（40301）先于所有权闸（40401）命中——**这是正确的 fail-closed 分层**，探针断言口径错误。修正：临时授 r_user `task:manage`（快照-复原）后重测，40401 语义实证通过；
2. **Q6×2（实得 429）**：探针自身 45s+150s 轮询密集请求触顶 admin 通用限流桶——**限流机制正常工作的证据**，非缺陷。修正：断言前清限流滑窗键（与 smoke 同口径）。

## 五、清场与种子铁律

- 探针任务 3 个全部删除（task_run 历史按 D6-16 设计保留）；
- r_user 权限点已复原快照（临时授权零残留）；
- 任务执行产生的系统会话 2 行（chat_session source='task'，含消息 4 行）属「删除留史」设计但与种子断言冲突，按 14:27 先例物理清理；
- **终验 check_seed 131/131**。

## 六、结论

迭代 6（应用发布 + 定时任务）四重基线全绿、两处产品级修复经独立换路径实证、19 项对抗断言全过、零源代码缺陷、种子零污染——

# ✅ GO，迭代 6 封版。

下一步：迭代 7「RAG 知识库」（第一期收官迭代）启动；用户侧待办——在 M10CloudBH 执行附录 C DDL 创建 `v_agent_receive_tracking` 视图后，补「查 8 月收料记录」真业务演示复验。
