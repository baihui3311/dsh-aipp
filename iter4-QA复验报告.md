# M10 Agent 迭代 4 QA 复验报告（D-QA4 修复 + 关⑤ describe 绑定双验）

**结论：GO（无附带条件）** —— D-QA4-01/02/03 修复实证有效、白名单逃逸红线闭合；D-QA4-04（M4-4）经工程师修复后 QA 单组复验闭合（2026-08-30 二轮）。A1/A2/A3 全部通过。

> 修订记录：V1（2026-08-30 一轮）结论为「带条件 GO」（条件=M4-4 修复）；V2（同日二轮）M4-4 复验闭合，条件解除，转正式 GO。

- 复验人：QA 工程师 严过关 ｜ 日期：2026-08-30
- 依据：iter4-QA验收报告.md（NO-GO 三项缺陷）、任务分解-迭代4 V1.1 §2A（M4-1~4 签核口径）、与架构师往返签核的七组复验矩阵
- 测试资产：`%Temp%\m10-qa-iter4\`（test_qa_tokenizer_escape.py 34 变体 / test_qa_iter4_retest.py 七组 / live_probe.py）

---

## 1. 缺陷复验结论

| 原缺陷 | 严重级 | 复验结果 |
|---|---|---|
| D-QA4-01 FROM/JOIN 零空白逃逸 | P0 | **闭合**：6 变体全部 40001 注册即拒（含大小写混合/子查询/TOP 子查询/UNION），活服务 8100 同步实证 |
| D-QA4-02 逗号 JOIN 第二表漏抓 | P0 | **闭合**：3 变体全部 40001，活服务同步实证 |
| D-QA4-03 CROSS APPLY TVF 不反查 | P1 | **闭合**：APPLY 表值函数目标明确拒绝（40001「CROSS/OUTER APPLY 的表值函数目标本期不放行」） |
| **D-QA4-04（新）M4-4 执行期活性复核未实现** | **P1** | **已闭合（二轮）**：工程师修复后 QA 复验——注销引用视图后 run_template 结构化错误含「已注销」、零 artifact、鲜哨兵 query_stats 0 命中（15/15 全绿） |

## 2. D-QA4-04（P1）：M4-4 执行期活性复核（一轮发现 → 二轮闭合）

- **一轮发现（V1）**：视图注销后 run_template 仍真实执行（tool_end ok；query_stats 命中 `(@P1 nvarchar(2))SELECT … 'qa-m44-unique' …` execution_count=1 于复验时刻），三服务文件无活性复核逻辑，违反签核设计 V1.1 §2A M4-4
- **二轮闭合（V2，工程师修复后）**：mock LLM 直调 run_template → tool_end error 含「已注销」、零 artifact；**鲜哨兵**（qa-m44-{epoch}，每轮复跑唯一，防历史计划缓存残留污染）query_stats 0 命中=注销后零真实执行；与 query_view 注销 40401 口径一致
- 测试资产备注：① 旧哨兵在 M4-4 缺失期被 QA 探针真实执行过一次（execution_count=1 残留），已改时间戳鲜哨兵（工程师提醒，方法论 logs/t07_stats_probe.log 互证）；② 共享开发库并发 pytest 的水位线清理可物理删对方在用行（teardown 404 实证），时序用例已改 vid 动态解析

## 3. 七组复验矩阵实测

| 组 | 内容 | 结果 |
|---|---|---|
| ① P0 红线面 | 34 攻击变体（零空白 6+标量子查询 1+逗号 3+APPLY 2+Unicode 2+分隔符 3+别名/bracket/注释/引号 8+原开发集 6+未注册 view_id） | **34/34 全拒**；良性 7 对照全通零误伤 |
| ② fail-closed 负例 | SELECT 1 / SELECT 1+1 / SELECT N'abc' AS c（无 FROM 常量本期拒） | 3/3 全拒 40001 |
| ③ 自洽性正例 | 列子集/表达式包裹/聚合 NULL 源放行/TOP+ORDER BY（双探针并集按构造 ∈ 闭包） | 4/4 注册+执行双通 |
| ④ M4-1 参数正例 | 五声明类型各一 + 同名参数 WHERE/DATEADD 双现（DECLARE 类型忠实映射） | 2/2 双通 |
| ⑤ 残留窄面（P1 口径） | 闭包内基表 sys.tables 直接 FROM 四形态（直接/零空白/逗号/JOIN） | 4/4 关② regex 全拦，无漏网 |
| ⑥ M4-4 注销活性 | 见 §2 | **1/2 FAIL → D-QA4-04** |
| ⑦ 闭包时序 | 视图注销后注册引用该视图新模板 | 40001 正确拒绝 |

spike ④ QA 自校准实证：`describe(dbo.v_agent_smoke)` → table_name/created_at 源=sys.sysschobjs、SCHEMA_NAME() 列 NULL；`sql_expression_dependencies` = **空集**（QA 预警命中，双探针并集设计有效吸收）。

## 4. 活服务（8100）部署实证

零空白/逗号/标量子查询/APPLY 四逃逸全 40001；良性+聚合对照 200；QA 数据源测完已删。

## 5. 回归终态（修复后全量亲跑）

| 套件 | 结果 |
|---|---|
| pytest | **197/197**（修复新增 34 用例） |
| check_seed | **74/74** |
| smoke | **22/22** |
| fault_injection_iter4 | **30/30**（链式复跑时曾因限流碰撞 27/30，单独复跑 30/30——瞬时限流非缺陷；哨兵 0 命中旁证成立） |

## 6. GO 结论（V2 定稿）

- **GO（无附带条件）**：P0 红线（A2①）闭合，D-QA4-04（M4-4）二轮复验闭合，A1/A3 维持通过，回归全绿
- 观察项 O-QA4-01（DSML 正常轮不清洗）/O-QA4-02（注入过滤鲁棒性缺口）为 P1 级加固项，按 iter4-QA验收报告 §8 转迭代 5 测试建议，不阻断本期 GO

## 7. 验收纪律自查

未改源代码（仅按架构师授权修测试资产 fault_injection_iter4.py 幂等与降级加固）；QA 数据源/模板/视图注册全清；ERP 无 v_qa_* 残留；r_user 权限未触碰（check_seed 74/74）；admin/demo 密码、erp-main、vid=220 未触碰。
