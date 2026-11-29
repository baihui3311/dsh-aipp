# 迭代 7 QA 验收报告（RAG 知识库 · 对抗验收）

- **迭代**：迭代 7（RAG 知识库，第一期平台期收官）
- **验收时间**：2026-09-01（本地）
- **验收人**：qa-iter7（QA 智能体，未参与开发，独立对抗验收）
- **验收对象**：NSSM 服务 m10agent-api @ http://localhost:8100（迭代 7 新码在线运行）+ M10AIAgent 库 + 验收资产（logs/scripts/文档）
- **结论**：✅ **GO —— 迭代 7 封版**（A1/A2 全过；A3 维持主理人「有条件通过」裁定，N3 为已记录 known issue，不阻塞封版）

---

## 一、验收方式说明

按对抗验收纪律执行：**不复核签字、不采信结论，逐项核到「证据文件+实证数据」层级**；对开发已跑过的场景换路径亲手重验（sqlcmd 直查 DB、curl 直调在线 API），并对三处主理人裁定（附录 D 第 9/10/11 条）做独立审查。

## 二、基线复核（日志证据核验 + 部分亲手重跑）

| 基线 | 结果 | QA 核验方式 |
|---|---|---|
| pytest 全量 | ✅ 429/429（141.84s） | t06_signoff_pytest4_20260901_095509.log 尾行实证 |
| smoke_test | ✅ 47/47 | t06_smoke_final_20260901_095910.log 尾行实证 |
| check_seed | ✅ 149/149 | smoke 日志机器断言段实证 |
| 前端真实联调 | ✅ 8/8 | qa_iter7_ui_real_final2_20260901_075326.log 实证（含清场记录） |
| kb_drill A3 演练 | ✅ D1~D9 全 PASS | logs/kb_drill.log 逐行通读（非仅看结论行） |
| golden set | ✅ 12/12 | qa_iter7_kb_golden.log 逐条 PASS 实证（含对抗样本注入过滤） |

## 三、亲手重跑实证（QA 独立换路径，非引用开发日志）

| # | 实证项 | 结果 | 关键数据 |
|---|---|---|---|
| Q1 | 在线健康 | ✅ | GET /health → 200 `{"db":"up","redis":"up"}` |
| Q2 | 管道 leader 在位 | ✅ | sys.dm_tran_locks：applock `m10agent:scheduler` X GRANT（spid=59，恰 1 持有者） |
| Q3 | embedding 维度恒等 | ✅ | `DATALENGTH(embedding)` 全表仅一档=4096 字节（=1024 维 float32，与 status dims=1024 一致） |
| Q4 | seq 1 起连续 | ✅ | 全表 `MIN(seq)<>1 OR MAX(seq)<>COUNT(*)` 命中 0 行 |
| Q5 | demo 越权（live） | ✅ | demo 登录后 GET /kb/bases、GET /kb/bases/1/docs、POST /kb/bases、POST /kb/search 全 **40301**；app-catalog `dev_panel.sections=[]`、`sys_panel.menus=[]`，dev-kb/kb:manage 串 0 命中 |
| Q6 | RAG 留痕（live DB） | ✅ | chat_message.meta_json 四字段实证 5 行：`kb_hit_count/kb_doc_ids/kb_degraded/kb_latency_ms` 齐全（id 15014~15022） |
| Q7 | 审计九动作 | ✅ | audit_log `kb.*` 九类全在：create 49/update 7/delete 49/upload 70/doc_delete 7/reparse 8/toggle 14/bind 30/unbind 30 |
| Q8 | 权限点总数 | ✅ | sys_permission=16，kb 域恰 `kb:manage` 单点 |
| Q9 | 测试残留清查 | ✅ | kb_base/kb_doc id≥500 = 0；孤儿绑定 = 0；done 无 chunk = 0；非 done 文档 = 0；datasource 仅种子 erp-main（无 test-artds）；kb_files/ 仅 1 个种子 docx |
| Q10 | N3 原始数据复算 | ✅ | kb_drill.log 原始 12 点复算：空转中位 1755.0ms、满载中位 2946.5ms、+1191.5ms（+67.9%）、分布重叠（满载 min 1728 < 空转中位 1755）——与附录 D 第 9 条逐字一致 |

## 四、A1/A2/A3 逐条核对（对照 PRD §8）

### A1 功能闭环：✅ 通过

| 项 | 证据 | 核验 |
|---|---|---|
| ① 建库→三类型上传→done/4096B/seq 连续 | smoke 用例 37（pdf/docx/xlsx 各 1 份全 done）+ Q3/Q4 亲手 DB 复核 | ✅ |
| ② chunk 抽样比对 | qa_iter7_kb_golden.log「chunk 预览与源文件抽样比对」PASS | ✅ |
| ③ golden set ≥10 | 12/12 PASS（原文 2+近义 5+跨文档 2+对抗样本 1+负例 2） | ✅ |
| ④ 绑 general-agent demo 对话 meta_json 四字段 | smoke 用例 37 + Q6 亲手 DB 实证 | ✅ |
| ⑤ 解绑零注入/重绑恢复 | smoke 用例 37 落证 | ✅ |
| ⑥ 同名重传 replaced:true + chunk 全量 V2 | smoke 用例 37 落证 | ✅ |
| ⑦ task 会话管线复用 | smoke「任务执行器 RAG 注入」PASS（sid=5440，kb_hit_count=1；产物按种子铁律已清） | ✅ |

### A2 权限与安全：✅ 通过

demo 7 端点 40301 + 目录零可见（Q5 亲手 live 复核）；撤点即时性（smoke 落证）；错误码矩阵 40001×4/40901/40902/40903（smoke 落证）；审计九动作（Q7 亲手复核）；权限点=16（Q8 亲手复核）；敏感串 6 探针 0 命中、前端 78 文件零硬编码（smoke 尾段落证）。

### A3 非功能：✅ 有条件通过（维持主理人裁定）

D1 模型移除降级 / D2 失败注入 / D3+D4 双实例认领唯一+串行 / D5 注水 1 万 chunk P95=903ms≤2s + 3s 护栏 / D7 僵尸回收 / D8 FTS 回落 / D9 自动还原+check_seed 复绿——kb_drill.log 逐行核验全 PASS。**D6（N3）+67.9% 超阈**：数据忠实、裁定属「风险接受」而非数据达标，PRD R7-03 预授权成立、零 5xx 可用性无损，维持「有条件通过」（详见第五节审查①）。

## 五、三处裁定的独立审查

### ① 附录 D 第 9 条 N3「有条件通过」——**裁定成立**

Q10 复算与记录逐字一致。两点保留意见（不推翻裁定）：其一，n=6 下「分布重叠」论证力弱，裁定本质是基于预授权的风险接受，报告措辞已如实标明「超阈」未粉饰；其二，「云端抖动主导」为推断、缺 DeepSeek 直连基线对照——已转化为 P2-3 改进项（迭代 8 复测 n≥30 时加云端对照组）。

### ② 附录 D 第 11 条「连接池翻案」——**翻案成立，证据链充分**

t06_signoff_pytest2/3（负载期）日志含真实 QueuePool TimeoutError（size 5+overflow 10，1 failed+2 errors，412.69s）；同码 signoff4（安静环境）429/429 全绿且 141.84s（≈负载期 1/3，与裁定口径吻合）。差分证据支持「负载敏感型瞬时争用、非永久泄漏」结论。遗留：池探针「逐测试实测」原始数据未归档（P2-2）。

### ③ test_chat.py:304-318 multi_round 断言修复——**修复合理，口径不过宽**

逐行审查：剔除条件双重限定（`role=="system"` 且含 `<!--KB_CONTEXT:BEGIN-->` 标记），user/assistant 消息不受影响；剔除后仍断言 `roles==["system","user","assistant","user"]` 且逐条比对第 1 轮问答原文——若主 system 段丢失或承接乱序断言仍会挂。注入形态正确性由 test_kb_rag.py 专项 7 项覆盖，两测试职责解耦正当。唯一理论盲点：agent 主 system 段若误含 KB_CONTEXT 标记会被静默剔除——但标记为 kb_rag_service 内部常量（kb_rag_service.py:48-49），外部注入不可能，风险可忽略。

## 六、问题清单

- **P0**：无。
- **P1**：无新增。N3 延迟超阈（+67.9%）维持主理人验收报告 §5 遗留项既有记录（迭代 8 n≥30 复测），不重复开单。
- **P2**：
  1. **iter7-验收报告.md §1 交付范围笔误**：「三类型文档上传（txt/md/docx…）」应为 **pdf/docx/xlsx**——PRD A1①/§7.5 文案/kb_parsers.py 实现/smoke 实测四方一致均为 pdf/docx/xlsx，txt 恰为白名单外 40001 负例（smoke 用例 evil.txt）。文档勘误即可，产品无缺陷。
  2. 池探针「逐测试实测」原始数据与脚本未在 logs/ 归档（附录 D 第 11 条引用但仓库未见资产），建议补归档固证。
  3. N3 复测（迭代 8）建议增加 DeepSeek 直连延迟对照组，将「云端抖动主导」从推断升级为实测。
  4. 007 DDL §5.4 seq 注释滞后（seq 0 起→实际 1 起）——已在主理人遗留清单第 4 条，顺延确认。

## 七、清场核验

QA 探针全程只读（SELECT/GET/POST 越权负例），零写库零残留；临时探针文件（login_resp/catalog 等 4 个）已删；在线服务未重启、applock 持有者在位（Q2）。

## 八、结论

迭代 7（RAG 知识库）三件套定版全绿、A1/A2 逐项到证据层级核验通过、A3 有条件通过裁定经独立审查成立、三处主理人裁定无粉饰无掩盖、测试残留零、在线服务健康——

# ✅ GO，迭代 7 封版（第一期平台期收官）。

遗留转迭代 8：N3 n≥30 复测（含云端对照组）、FTS 真机切换复验、v_agent_receive_tracking 视图用户侧待办、池探针资产补归档、验收报告 §1 笔误勘误。
