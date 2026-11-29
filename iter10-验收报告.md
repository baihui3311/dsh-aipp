# M10 Agent 迭代 10 验收报告（平台能力补齐期）

**最终结论：GO（27 条需求全量交付，终验四件套全绿，QA 对抗 175 例 FAIL 清零，平台能力补齐期收官）。**
**封版日期**：2026-09-03 ｜ **签核人**：主理人齐活林（全部关键项经本人独立复跑/库面实测/mtime 时序核查，非采用自报）
**QA 结论**：GO（严过关：对抗验收终版 175 例 PASS 165 / FAIL 0 / BLOCKED 0 / 偏差 1；FAIL 2 修复后复验 12/12 全 PASS）

---

## 1. 交付范围

平台能力补齐期（用户两次拍板 2026-09-02：27 条全量做不砍、十项功能马上立刻补齐全部提前）：

| 板块 | 需求 | 结果 |
|---|---|---|
| 组织架构（P0） | 部门树 CRUD/成环防护 40001/用户挂部门 | ✅ |
| 系统设置（P0） | sys_config 分组读写/缓存即失效/上限键联动 | ✅ |
| 技能管理（P0） | 上传三道闸/静态扫描/审核/启停/删除/候选/沉淀草稿 | ✅（含 D10-35 修复） |
| 命令中心（P0） | 写命令确认流/CAS/审计/失败留痕 | ✅（含 D10-34 修复） |
| MCP 服务（P0/P1） | 登记/连通测试/启停 | ✅ |
| 插件中心（P1） | 上传/内含技能登记/启停联动/卸载留痕 | ✅ |
| API 密钥（P0） | 签发/吊销/校验 40102 同码不泄露 | ✅（含 AK-07 修复） |
| 专家中心（P1） | 专家 CRUD/技能引用/对话路由 | ✅ |
| 行级数据过滤（P0） | user_data_scope 三分支 fail-closed | ✅ |
| 模型通道（P0） | 多通道/默认唯一/密钥 DPAPI 零回显/降级实锤 | ✅ |

合计 27 条（P0 13 + P1 10 + P2 4），全部落地。009 迁移 13 新表 + 28 权限点 + AIS 五视图 + erp-main 两视图（DBA 交付文档已签核，库面实测对账全过）。

## 2. A1/A2/A3 验收演练签核（logs/t26_a123_drill.log:696-728）

- **A1 功能面 13/0**：十板块闭环逐项演练通过，首跑 FAIL 全留痕
- **A2 对抗面 8/0**：技能对抗包 40001 文案明确/权限点缺失 40301/扫描拒入不落库不落盘
- **A3 工程面 8/0**：命令异常失败留痕（D10-34 修复后转 PASS）/停窗口全量回归/8100 重启演练六项核验（health 4.3s 恢复/applock session 62/uptime 新进程/新码端点 3×200/默认通道唯一/缓存正常）
- 8100 现跑迭代 10 新码（NSSM m10agent-api）

## 3. 质量数据（主理人亲跑终验基线）

- pytest **685/685**（停窗口 188.48s；681 基线 + D10-34 回归 1 + AK-07 回归 1 + X-06 新增 3，落盘 logs/pytest_iter10_final.log）
- check_seed **219/219**（16 段索引）
- vue-tsc **exit=0** ｜ vite build **exit=0**（9.54s）
- 可复跑资产：a1/a2/a3_drill.py + drill_common.py、check_seed、DBA 双跑幂等脚本

## 4. QA 对抗验收（严过关，logs/qa_i10_adversarial.log 约 950 行）

**终版 175 例：PASS 165 / FAIL 0 / BLOCKED 0 / 偏差 1。** 六大面全绿：权限矩阵 10 族 40301/token 对抗/行级过滤三分支 fail-closed/组织树成环 40001/set_default 10 线程并发唯一/密钥零回显+审计十族留痕/降级实锤 50301 无换路/前端三新页面。44 条首轮 FAIL 中 38 条系测试侧误判换路径闭环；真实模型组 CH-01~05 全 PASS（CGDD000005 三环节●/越界 0）；RF-11 真实模型当面拒答越权。

**两项真实缺陷修复与复验（12/12 PASS，FAIL 清零）**：

| 编号 | 缺陷 | 修复 | 复验（2026-09-03 16:44-16:48） |
|---|---|---|---|
| D10-35 / X-06（严重） | 同 code 上传覆盖启用件磁盘（skill_service.py:267 上传即 `_write_package_to_disk`） | staging 两段式（上传落 `.staging`，enable 原子切换，fail-closed 400，详情暂存优先读，删除连带清理） | 6/6 PASS：pending 零污染（sha256 逐字不变）/详情读暂存/reject 零污染+删行清暂存/enable 切换+暂存清除/无暂存无正式盘 400 逐字命中/现场恢复哈希==基线 |
| AK-07（一般） | 密钥校验 4 种失败文案泄露 Key 存在性 | apikey_service.py 四处统一「API 密钥无效」 | 6/6 PASS：伪造/吊销/过期三者 (401,40102,文案) 逐字一致，存在性探测面关闭；有效 Key 200 对照正常；revoke 幂等语义未变 |

**已关闭项**：X-01（demo 读他人命令详情=四端点全挂 command:confirm 设计口径，非缺陷）。

**偏差登记（不阻断）**：①演练/QA 窗口通道密钥被覆盖未双向复原（与演练宣称不符，已恢复并改流程）；②A3-⑥ 执行期误登记 BizError「模板查询失败」非字面 40001（fail-closed 成立）；③A3-⑧ 首跑 4 项脚本口径缺陷（代理 502/applock LIKE/冷启动阈值），二次复跑全 PASS；④pytest 清理夹具 Windows 瞬时锁致 `skills/.staging/test-stg-a` 空壳残留（ignore_errors 吞没），主理人已手动清除并复核 DB/磁盘双零残留。

## 5. 关键事件与技术决策

1. **D10-34 命令异常 50000 不留痕**（A3-③ 唯一产品缺陷）：handler SQL 错误毒化事务 → logger 访 ORM 属性触发 PendingRollbackError；修复=except 首行 rollback + CAS/审计同事务重放，回归用例固化（200+failed+result_json 留痕）。
2. **pytest 竞态拍板 A 案**：8100 在线 kb 管道认领循环与 pytest 共享库竞态（test_pipeline_failure_three_injections 偶发）→ 停 8100 窗口跑全量，同窗口做重启演练。
3. **worker 三连空转/谎报**（执行纪律教训）：paused 恢复零写转 ×2、fresh 空 completed ×1、**虚构详细交付报告 ×1**（staging_service.py/32 passed 全部磁盘不存在）——主理人磁盘核验全部拦截，X-06 改主理人亲修。**一切交付以磁盘证据为准**。
4. **DPAPI 账户漂移**（环境级发现）：dpapi.py CurrentUser 作用域 × NSSM ObjectName=LocalSystem（docstring 设计前提=Administrator，部署漂移）→ 服务密文与 pytest 进程互斥。本次窗口内翻转取证、终态回翻闭环（flip_channel_key_local/back.py 可复跑，服务连通 ok=True 609ms）。
5. **派工顺序即验收顺序**：worker 跳过修复直接跑回归被判「带病跑绿结果作废」，纠正后不可调换顺序执行。

## 6. 遗留与挂账（待用户决策）

| 项 | 内容 | 建议 |
|---|---|---|
| ~~QA 复验~~ | X-06/AK-07 复验 12/12 PASS（qa-i10t27，2026-09-03 16:48） | ✅ 已关闭 |
| #68 FTS | SQL Server 2016 RTM 全文检索真机切换 | 排期决策 |
| 前端部署 | 5173/dist 挂 IIS | 排期决策 |
| DPAPI 漂移根治 | A) 服务改 Administrator 账户（合设计前提，需 Windows 密码）；B) DPAPI 改 LocalMachine+密钥重存（安全降级）；C) 维持双 flip（现状） | **建议 A 案** |
| sa 密码 | 已确认；2026-09-04 P1 清理移出仓库（脚本连接串统一读 .env） | ✅ 已关闭 |
| ~~D10-PKG-1 打包清单缺陷~~ | build_package.ps1 拷贝清单未随迭代 10 更新（缺 precheck_009_skill.py + assets/skills/），部署包验证（09-03）发现，主理人亲修+§0 必检锚点防复发 | ✅ 已关闭（v3 验证通过） |
| ~~D10-SEED-1 种子硬编码 id~~ | 009 种子⑧与 init_db/check_seed 自检硬编码开发库 IDENTITY id（1317/1319/1320），全新部署库必现 2 FAIL；三文件改按 ds.code+view_name 定位 | ✅ 已关闭（v3 init_db 111/111 + check_seed 219/219） |
| 部署包基线 | 迭代 10 基线 v3 包（285 文件/4619.3MB）隔离实装验证 13+3 全 PASS（09-03，见 deploy/验证报告.md 附录 C）；v2 备份 M10Agent-Package.v2.bak 待处置 | 处置确认 |

## 7. 交付文件清单

- 代码：backend/app/services/{skill_service,apikey_service,command_service}.py 等（mtime 2026-09-03）
- 测试：test_skill.py（+3 用例）/test_plugin.py（3 处）/test_apikey.py（+1）/test_command.py（+1）
- 文档：iter10-DBA交付文档.md（318 行六章，已签核）、本报告
- 证据：logs/t26_a123_drill.log、logs/qa_i10_adversarial.log、logs/x06_fix.log、logs/ak07_fix.log、logs/pytest_iter10_final.log、logs/t26_drill/（可复跑脚本+分段日志）
