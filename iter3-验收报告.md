# M10 Agent 迭代 3 验收报告（数据源连接器）

**最终结论：GO（QA 总验收通过，唯一 P2 当日修复并回归关闭，迭代 3 缺陷清零）。**
**签核日期**：2026-08-30 ｜ **签核人**：主理人齐活林（全部关键项经本人独立复跑/实测，非采用自报）
**QA 结论**：GO（严过关：带条件 GO → D-QA-01 当日闭环 → 回归 16/16 转 GO）

---

## 1. 交付范围

数据源连接器：MSSQL 数据源管理（CRUD/连接测试/懒心跳）+ DPAPI 凭据加密 + 语义视图注册制 + 预览执行器（四道防线）+ P2-1 在飞互斥修复 + t05tmp 清理。

| 任务 | 内容 | 工时 | 结果 |
|---|---|---|---|
| T01 | 003 迁移、DPAPI ctypes 封装、种子（erp-main/datasource:manage）、断言 | 8h | ✅ |
| T02 | 数据源 CRUD、连接测试三分类、视图注册、懒心跳、审计 | 22h | ✅ |
| T03 | 预览执行器四道防线、熔断、限流护栏、P2-1 InFlightRegistry | 14h | ✅ |
| T04 | 前端数据源页、抽屉表单、视图管理、预览弹窗、40903 toast | 26h | ✅ |
| T05 | smoke 扩充、故障注入固化、真实联调、签核 | 12h | ✅ |

合计 82h ≈ 10.3 人日，双轨并行实际约 1 个工作日（AI 团队）。

## 2. A1/A2/A3 签核（对照 PRD §6 逐条）

### A1 数据源管理与凭据安全：通过
- erp-main 预置开箱即用：连接测试 success（≤5s），懒心跳 connected/ok 回写
- CRUD 全链路真实验证（前端 real 模式+后端 live）；密码编辑态占位不回显（DOM/响应体双重实证）、留空保持、重置生效
- 凭据安全：库内密文对真实密码 grep 0 命中（主理人亲测）；GET 响应无 password/conn_json_encrypted 字段；审计 detail 无凭据
- **服务重启密文可解**：NSSM restart 后测试仍通（A1⑤）——R1 风险（DPAPI 账户失配）经实战修复并固化双路径运维规则

### A2 语义视图与只读红线：通过
- 注册制全链：DBA 建视图→平台注册（IsView 核验+列元数据快照）→预览 ≤100 行（limit=99999 实测裁 100+truncated=true，主理人亲测）
- 不存在视图/非视图对象/非法名全 40001；**API 无自由 SQL 入口**（注入探针被 extra=forbid 40001 拦截）
- **只读红线数据库层实证**：m10agent_ro 直连真实业务表 INSERT/UPDATE/DELETE 全 229 拒、CREATE 262 拒（写语句带 WHERE 1=0 双保险）
- 慢视图 15s 熔断 50401（前端实测 15.1s）；**熔断后 ERP 侧残留核查 0**（主理人用 sa 查 sys.dm_exec_requests：m10agent_ro 活动请求 0，attention cancel 真实 kill）

### A3 权限/审计/护栏/回归：通过
- 权限矩阵：demo 全接口 40301（前端 40301 面板+后端接口双重）；demo 界面零数据源痕迹（菜单权限天然过滤，前端零特判）
- 审计 7 类 action 全留痕且无凭据无行内容
- 护栏：预览限流第 11 次 42901（rl:ds 独立桶）、全局并发第 4 个 42901
- 回归：迭代 1/2 全量不翻绿（pytest 125/125 含迭代 1 的 42+迭代 2 的 43）；**P2-1 修复验证**：同会话第二条 40903 精确命中（双标签真实复验）、消息序严格交替；t05tmp 0 残留

## 3. 质量数据（主理人亲跑基线）

- pytest **125/125**；smoke **17/17**；check_seed **62/62**
- 故障注入固化 9/9（scripts/fault_injection_iter3.py 可复跑）
- 前端真实联调 7/7（22 张截图）；**前后端联调缺陷：0**

## 4. 关键事件：R1 风险实战（DPAPI 账户失配）

NSSM 服务实际运行账户 LocalSystem（非设计假设的 Administrator 会话）导致服务无法解密交互会话播种的密文。处置全记录：工程师按预案停手上报 → 架构师签核方案 C 修正版（否决绑密码方案 A 与机器存储方案 B）→ 主理人经产品 API 重置凭据（服务自身 SYSTEM 上下文加密）→ 运维规则固化双路径（运行中=UI 重置密码；全新部署=SYSTEM 上下文 reseed 脚本）→ D3-2 等四处文档勘误 → R1 降级关闭。**SOP 反馈回路的完整实战样本。**

## 5. 关键技术决策

1. DPAPI=ctypes crypt32 CurrentUser（零新增依赖；服务账户=S-1-5-18 实证）
2. 预览四道防线：白名单（无 sql 入参+两段式正则+方括号引用）→ IsView 库内复核 → TOP(min(limit,100)) → 15s 熔断（DBAPIError.orig 解包 HYT00）；READ UNCOMMITTED 不持锁
3. 懒心跳（无后台常驻任务）；连接测试三分类脱敏（4060/911 优先于 18456）
4. P2-1=进程内 InFlightRegistry（TTL 180s 防呆，Redis 抽象留迭代 4 ARR）

## 5. QA 总验收与缺陷闭环（严过关，2026-08 30）

**总验收**：P0/P1 零发现；凭据面 18/18（12 接口零密文/审计 1508 行零凭据/日志零明文）；注入 15 变体全 40001；越权 36 次全 40301；并发 5 慢预览 3×50401+2×42901；只读红线 13 种写语句全拒（含 xp_cmdshell/GRANT/SELECT INTO）；READ UNCOMMITTED 会话级实证；回归三件套亲跑全绿。

**唯一 P2（D-QA-01，当日闭环）**：view_service 裸 connect 致错密码数据源注册视图抛 500 → 修复为 50402 DS_UNREACHABLE（含工程师自查发现的 preview_executor 同类第二颗雷）+ pytest 故障注入用例（tests/test_views.py::TestViewRegister::test_register_and_columns_unreachable_ds_50402）+ 前端文案映射。主理人 live 实证 + QA 回归 16/16：三路径 50402 非 500、脱敏零泄露、scan-views 降级不受影响、篡改密文仍 auth_failed 未误映射。**最终三件套：pytest 126/126、check_seed 62/62、smoke 17/17。**

**P3 观察（不改码）**：PUT 复位语义优于契约文字（建议契约勘误）；limit 宽松强转无害（值域钳制有效）；错端口测试 6327ms=驱动固有开销（探针实证，非配置缺陷）。

## 6. 遗留与交接（转迭代 4）

- **迭代 4 测试建议（QA）**：tool_call/模板执行器=注入主战场（模板参数注入/行级权限绕过/白名单逃逸三类对抗用例随设计同行）；ARR 多 worker 下 InFlightRegistry Redis 互斥实测；ERP 直查统一 pyodbc→脱敏映射层（D-QA-01 教训固化）；凭据轮换 SOP 演练；审计防抵赖评估（hash 链/只追加）
- **迭代 4 候选范围**：tool_call/Function Calling+artifact 渲染、SQL 模板执行器+行级权限注入（用户拍板与工具链同批）、管理后台用量统计、ARR 部署形态
- ERP 侧保留 v_agent_smoke/v_agent_slow；QA 测试资产 %Temp%\m10-qa-iter3\（t01~t09 可复跑）
