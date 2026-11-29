# M10 Agent 迭代 3 QA 总验收报告（独立对抗测试）

**验收人**：QA 工程师 严过关（software-qa-engineer） · **日期**：2026-08-30
**性质**：迭代 3 总验收——独立于开发与主理人签核的对抗性复验。开发已测项一律换路径重验或改攻未覆盖的边界/异常面。
**测试资产**：`%Temp%\m10-qa-iter3\`（qa_lib.py + t01~t08 八个套件，可复跑）；测试过程零源代码改动。

---

## 1. 缺陷清单（按严重级）

### P0：本类未发现

### P1：本类未发现

### P2（1 个）

**D-QA-01：目标库连接失败时，视图注册接口抛 500（未捕获 pyodbc 连接异常）**

- **复现**：① 用错误密码新建数据源（本身合法，untested）；② `POST /api/v1/datasources/{id}/views` 注册 `dbo.v_agent_smoke` → **HTTP 500 / code 50000「服务器内部错误，请稍后重试」**
- **期望 vs 实际**：期望受控 4xx + 可读文案（如 40001「无法连接目标库，请先测试连接」），与同文件 scan-views 的降级口径（200 + `scan_error:true`）一致；实际为未捕获异常冒泡 500
- **定位**：`backend/app/services/view_service.py:97 _resolve_view_in_db` → `engine.connect()` 无 try 包裹；栈底 `sqlalchemy.exc.InterfaceError (28000/18456)`（服务日志已留全栈，响应信封无泄露——信息脱敏面合格，纯错误处理缺口）
- **契约条款**：§7.1 错误码表（500 不在任何契约面）；共享约定 15（失败路径须脱敏受控）；PRD US-4（注册校验应给可读反馈）
- **波及面评估**：同路径 `GET columns`/`preview` 已实证不受影响（40401 白名单先行）；scan-views 有降级；仅 register 一条路径漏网。管理员工具+低频操作+无信息泄露，定 P2

### P3 观察项（不阻塞，供迭代 4 参考）

- **O-QA-02 PUT 复位口径文字偏差**：契约 §7.2 写「**任何**配置变更→status 复位 untested」，实现仅对**连接字段**（host/port/database/auth_type/username/type/password）变更复位，name/remark 变更保持 connected。实现语义更优（改备注不应作废心跳），建议契约勘误为「连接配置变更」，非代码缺陷
- **O-QA-03 pydantic 宽松类型强转**：`limit="50"`（数字字符串）被强转接受、`limit=true` 强转为 1。值域仍被 1~100 钳制，无安全影响；迭代 4 可考虑 strict int
- **O-QA-04 失败路径测试耗时微超**：错端口连接测试 latency=6327ms，略超「≤5s」口径（成功路径实测 0~200ms 无问题）

---

## 2. 回归三件套（QA 亲自复跑，非采用自报）

| 套件 | 结果 | 说明 |
|---|---|---|
| pytest | **125/125 PASS**（76s） | 全量复跑 |
| check_seed | **62/62 PASS** | 复跑两次：验收中一次 + 全部库改动收尾后终验一次 |
| smoke | **17/17 PASS** | 全量复跑（真实 LLM 链路） |

## 3. 八类必测执行结果

| # | 类别 | 结果 | 要点 |
|---|---|---|---|
| 1 | 注入与畸形矩阵 | **54 项通过 / 1 缺陷（=D-QA-01）** | name/remark 8 种攻击载荷（SQLi/XSS/控制符/bidi/换行）全部参数化落库回读一致；超长 name/remark 40001；code 6 种注入全 40001；port 7 种边界全拒；view_name **15 种绕过变体**（bracket 闭合/注释/三段/尾随分号/大小写混淆/通配符等）全 40001；预览自由 SQL 注入 7 种变体全 40001（extra=forbid）；前端数据源组件零 v-html（存储型 XSS 无渲染面） |
| 2 | 凭据攻击面 | **18/18** | 12 接口响应体零 password/conn_json_encrypted/ERP 明文/连接串 PWD 段；审计 detail_json 全表（1508 行）零凭据；连接测试失败响应零服务器指纹/零原始错误串（三分类 reason_code 脱敏合格）；服务日志零凭据明文；前端源码零密钥 |
| 3 | 越权矩阵 | **8/8** | 新建无权限用户/demo/仅 ds:read 用户 × 12 接口 = 36 次调用**全 40301**；demo 跨角色访问 admin 会话 40401；demo 目录零数据源菜单痕迹 |
| 4 | 预览对抗 | **17/18**（1 项=O-QA-03 观察） | limit 矩阵（0/-1/1/100/101/99999/串/浮点）语义全对；注销视图 40401；**DBA 侧 DROP 后预览+列接口双 40401**（IsView 复核路径真实生效）；并发 5 慢预览 = 3×50401（15.05/17.08/17.12s）+ 2×42901（<5s 即时拒，非排队）；`sys.dm_exec_sessions` 实证隔离级别=READ UNCOMMITTED(1) |
| 5 | 熔断与残留 | **8/8** | 连续 3 次熔断 50401（15.05/17.06/17.14s）；熔断后立即+3s 双查 `sys.dm_exec_requests` **残留=0**（attention cancel 真实 kill）；3 连熔断后正常预览 2.05s 通过（池健康）；m10agent_ro 会话数=1 无泄漏 |
| 6 | 在飞互斥 | **8/8**（真实 LLM 实流） | 同会话第二条 40903 + 流前 JSON 信封（content-type 实证非 SSE）；互斥期间新会话并行不互斥；流完成 release 可再发；**客户端 abort 后 release 全分支**可再发；消息序 user/assistant 严格交替；TTL 180s 防呆代码级实证（monotonic 过期） |
| 7 | DPAPI 安全 | **10/10** | 同明文两数据源密文不同（随机盐实证）；同数据源同密码重置密文亦不同；密文=合法 base64 二进制 blob；**篡改密文中段 1 字符→连接测试 auth_failed 优雅兜底非崩溃**，scan-views 降级 scan_error，列表/详情不受影响（附带实证：篡改 base64 padding 位仅追加 DPAPI 忽略的尾字节，属 Windows 标准行为非缺陷） |
| 8 | 契约补漏+只读红线 | **全过** | windows 认证直传 40001；type=mysql 40001；密码 1/128 收、0/129 拒；**db_denied 第三分类实证**（错库名，脱敏合格）+ status=error 回写；PUT 夹带 code 被忽略；留空密码保持；**ds 限流桶第 11 次 42901**（preview 与 test 双接口实证）；**只读红线 13 种语句类型**（INSERT/UPDATE/DELETE/CREATE/DROP/ALTER/TRUNCATE/CREATE VIEW/EXEC sp_configure/GRANT/xp_cmdshell/REVOKE/SELECT INTO）数据库层全拒 |
| 附 | 审计完整性 | **通过** | 7 类 action 全量落库（create 33/update 6/delete 32/test 35/view_register 20/view_unregister 16/preview 49），preview 七要素+operator 齐全，零凭据零行内容 |

## 4. A1/A2/A3 独立结论

- **A1 数据源管理与凭据安全：通过**（独立路径：全接口敏感扫描+篡改密文+随机盐+懒心跳回写，非复用开发用例）
- **A2 语义视图与只读红线：通过**（独立路径：15 种视图名绕过+DBA DROP 对抗+13 种写语句数据库层实测+3 连熔断残留双查）
- **A3 权限/审计/护栏/回归：通过**（独立路径：36 次越权调用+7 类审计全表扫描+限流双接口+在飞互斥真实 LLM 四场景+三件套亲跑）

## 5. 迭代 3 总验收结论：**带条件 GO**（条件已于当日闭环，见 §7——最终结论 **GO**）

- A1/A2/A3 三条独立复验全部通过，安全红线（凭据零明文/只读/四道防线/越权/注入）零失守；回归三件套全绿
- **条件**：D-QA-01（P2，视图注册 500）须在迭代 4 开工前修复并回归（修复面极小：register 路径包 try→脱敏 4xx，建议顺手补齐 pytest 故障注入用例防同类）；O-QA-02 契约文字勘误随迭代 4 文档同步
- 铁律终态已核验：erp-main 预置行完好（connected）、admin/demo 密码与 must_change_pwd=1 未动、QA 自建数据源/用户/角色/视图注册全清（ERP 侧 v_agent_smoke/v_agent_slow 保留）、Redis 仅清 rl:*、check_seed 终验 62/62

## 6. 迭代 4 测试建议（5 条）

1. **tool_call/SQL 模板执行器是迭代 4 注入主战场**：模板参数注入、行级权限绕过（越权读他租户/他角色行）、白名单外表访问（JOIN 逃逸/子查询逃逸/函数逃逸）三类对抗用例需随 T01 同步设计，QA 提前介入评审模板语法
2. **ARR 多 worker 形态回归**：InFlightRegistry 换 Redis 实现后，跨 worker 互斥（双实例各发一条同会话消息）必须实测——进程内实现的单 worker 真值源假设届时失效（R4 风险）
3. **错误处理统一兜底**：为 ERP 直查五路径（register/columns/preview/scan/test）建统一的 pyodbc→脱敏 4xx 映射层，并把 D-QA-01 类「凭据错+各路径」故障注入固化进 pytest（本次该缺陷单测未拦截）
4. **凭据轮换 SOP 演练**：.env ERP 凭据变更 → SYSTEM 上下文 reseed → 服务侧 /test 实证的全流程在迭代 4 至少演练一次（R1 教训的运维面闭环）
5. **审计防抵赖评估**：当前 audit_log 可被 sa 直删直改（QA 实测清理自产数据即走的 sa），迭代 4 用量统计页落地前评估审计行 hash 链或只追加存储

---

## 7. D-QA-01 修复回归与关闭结论（2026-08-30 追加）

**修复口径**：新增 50402 DS_UNREACHABLE（HTTP 504「数据源连接失败，请先在数据源页测试连通性」）；view_service 统一 `_connect_erp` 入口（注册 IsView 核验+列实时读受控）；preview_executor 同类裸 connect 一并映射；前端 BIZ/texts.json 补齐。

**回归结果（QA 亲跑，套件 t09_regress_50402.py 16/16 PASS）**：

| 项 | 结果 |
|---|---|
| 原缺陷路径：坏凭据注册视图 | HTTP 504 + 50402，脱敏 0 泄露（无 18456/无密码/无指纹）✓ |
| 坏凭据列读取/预览（未注册视图） | 40401 白名单先行，未被新映射破坏 ✓ |
| 好数据源改坏密码后：列读取/预览 | 双 50402（preview_executor 第二颗雷同修实证）；改回好密码恢复 ✓ |
| scan-views 降级口径 | 200 + scan_error:true 不变 ✓ |
| erp-main 正常全链（注册→预览→注销） | 不受影响 ✓ |
| 篡改密文路径 | 仍 auth_failed 兜底（未误映射 50402）✓ |
| 新增用例 `TestViewRegister::test_register_and_columns_unreachable_ds_50402` | QA 环境复跑 1 passed ✓（注：主理人给的用例路径缺类名，实际在 TestViewRegister 类下） |
| 三件套终跑 | **pytest 126/126**（78s）、**check_seed 62/62**、**smoke 17/17** ✓ |
| 前端 50402 展示出口（代码走查） | BIZ 常量 DS_UNREACHABLE=50402（http.ts:44）；texts.json:145 文案；dsErrorText 查表+fallback；消费出口=预览错误卡（ViewPreviewDialog:158）/注册内联+toast（ViewManagerPanel:103,118）/抽屉 toast（DatasourceFormDrawer:143,160）✓ |

**铁律终态复验**：仅余 erp-main（connected）、active 视图注册=0、admin/demo must_change_pwd=1 且登录实证、QA 自产数据零残留、rl:* 已清。

**关闭结论：GO —— D-QA-01 修复有效且零回归，迭代 3 全部缺陷关闭，同意定版终版验收报告。**
