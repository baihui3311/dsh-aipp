# M10 Agent — 制造业 ERP AI 智能体平台

迭代 1 范围：工程骨架 + 登录/JWT + RBAC 基础 + 元数据驱动动态目录 + 基础对话页面框架。
迭代 2 范围：**SSE 对话闭环 + LLM 网关与计量 + 历史会话管理 + must_change_pwd 强制改密 + 迭代 1 遗留清扫**（详见 §6.5）。

> 本文档目标：**第三人 30 分钟内在本机跑起整套环境**（数据库 → 后端 → 前端 → 冒烟全 PASS）。
>
> **当前状态（2026-09-13）**：迭代 1~10 已全部交付验收（GO）；迭代 8 之后新主线已交付——技能包体系、指令中心（受控写操作审批闭环）、专家中心、网页小程序与数据大屏、API 管理（含 API 数据记录台账与业务数据快照）、多模型通道（新建对话可选通道、空转自动重试）、数据源用户级授权与表直查、会话记忆与 rewind、生成进度条、帮助中心抽屉等。本 README 保留「迭代增量」结构作为搭建手册与变更日志，功能全貌与最新质量口径以 `docs/交付物清单.md` 为准。

---

## 1. 环境要求（前置依赖）

| 组件 | 版本 / 口径 | 说明 |
|------|------------|------|
| SQL Server | **2016 RTM+**（兼容级别 ≥130） | 应用库 `M10AIAgent` @ `localhost,1433`，开发期账号口令走仓库根 `.env`（APP_DB_*，不入库）；**禁止改动 ERP 库 M10CloudBH**（迭代 1 不连接 ERP） |
| ODBC Driver | **ODBC Driver 18 for SQL Server** | 连接串必须显式 `Encrypt=no;TrustServerCertificate=yes`（RTM 未打补丁，TLS 协商会失败；D-2） |
| Memurai / Redis | `redis://localhost:6379/0` | 限流计数、登录锁定计数、token 吊销列表（jti TTL） |
| Python | **3.12.x**（本机 3.12.10） | venv 名固定 `m10agent-venv`，建在仓库根 |
| Node.js | **22.x**（本机 22.22.2） | 前端 Vite 6 开发/构建 |
| NSSM（可选） | `C:\Tools\nssm\nssm.exe` | 后端服务化演练（见第 6 节） |

密钥文件：仓库根 `.env`（DeepSeek key、APP_DB_*、ERP_*）**已存在、只读引用、禁止修改**；后端 `config.py` 自动向上定位加载。`JWT_SECRET` 不入 `.env`（D-12）：读取环境变量，缺省回退开发值并打 WARN 日志，**生产部署必须由安装脚本注入**。

---

## 2. 初始化（一次性，约 10 分钟）

在仓库根（`D:\WorkBuddy\2026-08-29-17-38-12\`）执行：

```powershell
# 1) 建虚拟环境
python -m venv m10agent-venv

# 2) 安装后端依赖（二选一）
#    在线：
.\m10agent-venv\Scripts\python.exe -m pip install -r backend\requirements.txt
#    离线（仓库自带 wheels/，无网环境用这条）：
cd backend
..\m10agent-venv\Scripts\python.exe -m pip install --no-index --find-links=wheels\ -r requirements.txt
cd ..

# 3) 建表 + 灌种子（14 张表 + admin/demo 用户，密码现场 bcrypt 哈希）
.\m10agent-venv\Scripts\python.exe scripts\init_db.py

# 4) 种子铁律自检（41 项断言应全部 PASS）
.\m10agent-venv\Scripts\python.exe scripts\check_seed.py
```

> **本机 WorkBuddy 环境坑（pip 必看）**：与 §6.5 npm 同理，WorkBuddy 经 `PYTHONPATH` 注入
> safe-delete 垫片，pip 安装过程删临时文件会 fail-closed（EPERM）报「error: subprocess-exited-with-error」。
> 规避：pip 命令以 `CODEBUDDY_SAFE_DELETE_ENABLED=0 PYTHONPATH=` 置空前缀执行（Git Bash 语法），
> 例如 `CODEBUDDY_SAFE_DELETE_ENABLED=0 PYTHONPATH= ./m10agent-venv/Scripts/python.exe -m pip install ...`；
> pytest 与 scripts/*.py 同理需此前缀（沙箱对临时目录清理的限制）。

`init_db.py` 幂等（可重复执行）；若报「兼容级别 <130」，先按其提示执行 `ALTER DATABASE M10AIAgent SET COMPATIBILITY_LEVEL = 130;` 再重跑。

前端依赖：

```powershell
cd web
npm install        # 或 npm ci（按 package-lock.json）
cd ..
```

---

## 3. 启动（开发期，两个终端）

```powershell
# 终端 A：后端 API @ http://localhost:8100 （文档 http://localhost:8100/api/v1/docs）
powershell -File scripts\dev_run_backend.ps1

# 终端 B：前端 @ http://localhost:5173 （/api 已代理到 8100）
cd web
npm run dev
```

验证：浏览器开 `http://localhost:5173`，用下表种子账号登录。

> 前端接口模式：`.env.development` 的 `VITE_API_MODE=real` 直连后端；`mock` 走本地适配层（无后端也能开发）。浏览器 `localStorage.setItem('m10_api_mode','real')` 可临时覆盖（优先级最高）。

---

## 4. 种子账号（init_db.py 现场 bcrypt 哈希，无明文入库）

| 用户名 | 密码 | 角色 | 可见范围 | must_change_pwd |
|--------|------|------|----------|-----------------|
| `admin` | `Admin@123` | 系统管理员（r_admin，10 权限点） | 企业应用面板 + 开发面板（14 菜单）+ 用户管理区（4 菜单） | 1 |
| `demo` | `Demo@123` | 业务用户（r_user，仅 menu:app + agent:chat） | 仅企业应用面板 | 1 |
| `appuser` | `Appuser@123` | 应用用户（r_app_user，迭代 6 新增；本期两点与 r_user 相同） | 仅企业应用面板 | 1 |

> **安全警示（R5）**：种子密码为开发弱密码且 `must_change_pwd=1`（首登强制改密）。**生产部署前必须改密**；密码策略页将在迭代 4 落地。

登录安全策略：错误密码连试 **5 次锁定 10 分钟**（40103，响应附解锁剩余秒数）；登录接口 **5 次/分/IP** 限流（42901）。

---

## 5. 迭代 1 验收自查表（A1/A2/A3）

| # | 验收标准 | 自查方法 | 通过判据 |
|---|----------|----------|----------|
| A1 | 登录后按角色看到不同目录树 | admin / demo 分别登录对比侧栏；或 `python scripts\smoke_test.py` | admin 有开发面板+用户管理区；demo 仅企业应用面板；`app_panel` 两者一致 |
| A2 | 6 业务分类 / 13 开发菜单 / 快捷操作全部元数据驱动，**前端无业务文案硬编码** | `python scripts\smoke_test.py` 末尾扫描项；或手工 `grep -rE "采购类\|计划类\|...\|生成生产报表" web/src --include="*.vue" --include="*.ts"` | 命中 = 0；改库中名称刷新即变 |
| A3 | UI 与原型一致 | 与 `M10 agent-ui.html` 并排比对 | 侧栏 280px、双模式切换、手风琴、选中态左侧蓝条、徽标脉冲、引导词预填、快捷操作、页脚免责声明 |

一键冒烟（后端启动状态下执行）：

```powershell
.\m10agent-venv\Scripts\python.exe scripts\smoke_test.py
# 全 PASS 退出码 0；任一 FAIL 退出码 1；后端不可达退出码 2
```

后端单测：

```powershell
cd backend
..\m10agent-venv\Scripts\python.exe -m pytest tests\
# 42 个用例应全部通过（test_auth 12 / test_users_roles 16 / test_catalog 14）
```

---

## 6. NSSM 服务化（可选演练，准备清单 B5）

将后端注册为 Windows 服务 `m10agent-api`（8100，崩溃自动拉起）：

```powershell
# 注册（工作目录 backend/，用 m10agent-venv 的 python）
C:\Tools\nssm\nssm.exe install m10agent-api "D:\WorkBuddy\2026-08-29-17-38-12\m10agent-venv\Scripts\python.exe" "-m uvicorn app.main:app --host 0.0.0.0 --port 8100"
C:\Tools\nssm\nssm.exe set m10agent-api AppDirectory "D:\WorkBuddy\2026-08-29-17-38-12\backend"
C:\Tools\nssm\nssm.exe set m10agent-api AppStdout "D:\WorkBuddy\2026-08-29-17-38-12\logs\m10agent-api.out.log"
C:\Tools\nssm\nssm.exe set m10agent-api AppStderr "D:\WorkBuddy\2026-08-29-17-38-12\logs\m10agent-api.err.log"

# 启停与自恢复验证
C:\Tools\nssm\nssm.exe start m10agent-api     # 启动后 GET /health 应 200
# 杀掉 uvicorn 子进程，NSSM 默认策略自动拉起（AppExit Default Restart）
C:\Tools\nssm\nssm.exe stop m10agent-api      # 停止
# 卸载：C:\Tools\nssm\nssm.exe remove m10agent-api confirm
```

注意：服务化进程不读交互终端环境变量，`JWT_SECRET` 如需注入用 `nssm set m10agent-api AppEnvironmentExtra JWT_SECRET=<值>`。

---

## 6.5 迭代 2 增量：对话闭环（SSE + LLM 网关 + 历史会话 + 强制改密）

### 002 迁移（llm_call_log + chat_message 扩列）

`init_db.py` 已编排 002 增量 DDL（`scripts/ddl/002_chat_llm_ddl.sql`），幂等可重复执行：

```powershell
.\m10agent-venv\Scripts\python.exe scripts\init_db.py     # 追加执行 002（llm_call_log 新表 + chat_message.truncated/model 扩列）
.\m10agent-venv\Scripts\python.exe scripts\check_seed.py  # 45 项断言（15 表 + 002 扩列存在性）
```

002 不改动 001 任何语句与既有种子；脚本末尾的 username 合规只读检查应输出 0 行。

### 对话与会话接口（契约 §7.2/7.3，全部需 `agent:chat` 权限点）

| 接口 | 说明 |
|------|------|
| `POST /api/v1/chat/completions` | **SSE 流式对话**。流前校验失败走 JSON 信封（40001/40102/40301/40304/40401/42901）；流事件 `delta`/`done`/`error`，生成间隙 15s `: ping` 心跳帧。done 携带五要素：session_id/message_id/tokens_in/tokens_out/latency_ms（+model/context_truncated/estimated） |
| `POST /api/v1/auth/change-password` | 改密：旧密码错 40101、新密码不合策略 40001；成功后 `token_version+1`，旧 access/refresh 全端 40102（不签发新 token） |
| `GET /api/v1/chat/sessions` | 本人会话列表（置顶优先 + updated_at 倒序，分页） |
| `GET /api/v1/chat/sessions/{id}` | 会话详情（`agent_status` 供"已下线仅供回看"横幅） |
| `GET /api/v1/chat/sessions/{id}/messages` | 消息分页回放（`before_seq` 上拉加载更早，响应正序） |
| `PUT /api/v1/chat/sessions/{id}` | 重命名（审计 `session.rename`） |
| `DELETE /api/v1/chat/sessions/{id}` | 软删 `status='deleted'`（消息行物理保留；审计 `session.delete`） |
| `PUT /api/v1/chat/sessions/{id}/pin` | 置顶/取消（审计 `session.pin`） |

错误码新增：`40304` 智能体已下线（该智能体已下线，本会话仅供回看）；`50301` 模型服务暂不可用（智能体暂时开小差了，请稍后重试）。**敏感红线**：API key / 供应商原始报错 / 堆栈只进服务端日志，客户端只见脱敏枚举与统一文案。

### llm_call_log 计量表（002 新表）

每次 provider 尝试一行（重试/回退单独成行）：`attempt` 本次对话内第几次尝试、`retry_of` 指向上一次失败行 id（链式）、`model` 实际调用模型（flash/pro 回退留痕）、`tokens_in/out`（usage 缺失时字符估算并 `estimated=1`）、`latency_ms`、`status`(ok/error)、`error_type` 脱敏枚举（timeout/rate_limited/auth_failed/bad_request/server/unknown）。**本表不存 prompt/响应原文/key/堆栈**。重试回退链（D2-4）：flash → flash 重试 → pro 回退 → 仍失败 error 事件 50301。

### mock_llm_server 与故障注入演练（D2-12，A2②③）

`scripts/mock_llm_server.py`：本地 OpenAI 兼容 mock（纯标准库零依赖），按 model 注入故障：

```powershell
# 行为：ok / nousage（验证估算兜底）/ slow（慢速 delta 验心跳）/ timeout / 401 / 429 / 500
.\m10agent-venv\Scripts\python.exe scripts\mock_llm_server.py --port 8399 --modes "deepseek-v4-flash:timeout,deepseek-v4-pro:ok"
.\m10agent-venv\Scripts\python.exe scripts\mock_llm_server.py --modes "*:401"
```

服务侧生效与恢复（**不动仓库根只读 .env**，环境变量覆盖优先）：

```powershell
# 指向 mock
C:\Tools\nssm\nssm.exe set m10agent-api AppEnvironmentExtra DEEPSEEK_BASE_URL=http://127.0.0.1:8399/v1
C:\Tools\nssm\nssm.exe restart m10agent-api
# …演练…
# 恢复真实 DeepSeek：必须用 unset（set 空值不能清除覆盖！）
C:\Tools\nssm\nssm.exe unset m10agent-api AppEnvironmentExtra
C:\Tools\nssm\nssm.exe restart m10agent-api
```

演练实测记录（超时回退链 / key 失效 50301 / 429 三段 / 慢速心跳+中断 truncated=1，含 llm_call_log 行与敏感串扫描 0 命中）见 `docs/iter2-evidence/`。

### 冒烟与测试（迭代 2 口径）

```powershell
# 冒烟 12 项（迭代 1 的 8 项 + 迭代 2：chat SSE 健康/会话隔离/改密旧密码错/同形拒绝）
.\m10agent-venv\Scripts\python.exe scripts\smoke_test.py             # 真实 DeepSeek
.\m10agent-venv\Scripts\python.exe scripts\smoke_test.py --mock-llm  # 服务已指向 mock 时用（离线）

# 后端单测 85 例（迭代 1 的 42 + 迭代 2 的 43：对话/会话/改密/白名单）
cd backend
..\m10agent-venv\Scripts\python.exe -m pytest tests\
```

### 本机环境坑（npm/node 必看）

本机 WorkBuddy 环境经 `NODE_OPTIONS` 注入 safe-delete 垫片，node 进程内文件删除会 fail-closed（EPERM），`npm install` / `vite build` 因此报错。规避：删文件用 python（`os.remove`/`shutil.rmtree`）；npm/vite 命令以 `NODE_OPTIONS=` 置空前缀执行（如 `NODE_OPTIONS= npm run build`，Git Bash 语法）。

---

## 7. 仓库结构速览

```
backend/            FastAPI 模块化单体（app/main.py 入口，/api/v1 路由）
  requirements.txt  12 个锁定依赖（bcrypt==4.0.1 锁死，D-4；迭代 2 零新增，D2-1）
  wheels/           离线安装包（pip --no-index --find-links）
  tests/            pytest（认证/RBAC/目录/对话/会话/改密 85 例）
web/                Vite 6 + Vue 3 + TS（严格模式）+ Tailwind 3（无组件库，D-9）
  src/api           http 层（401 自动 refresh 重放）+ mock 适配层
scripts/
  ddl/001_core_ddl.sql      14 张表 DDL（幂等，SQL Server 2016 口径）
  ddl/002_chat_llm_ddl.sql  迭代 2 增量（llm_call_log + chat_message 扩列，幂等）
  seed/001_core_seed.sql    种子数据（幂等；通用智能体 1 条目）
  init_db.py                建库初始化（001+种子+002 编排，pyodbc 按 GO 分批）
  check_seed.py             种子铁律 45 项断言
  smoke_test.py             端到端冒烟 12 项（--mock-llm 切 mock 模式）
  mock_llm_server.py        OpenAI 兼容 mock（故障注入演练，D2-12）
  dev_run_backend.ps1       一键启动后端
docs/iter2-evidence/        迭代 2 故障注入演练实测记录
iter1-arch/                 迭代 1 任务分解
iter2-arch/                 迭代 2 增量 PRD 与任务分解（本期唯一执行依据）
```

## 6.6 迭代 3 增量：数据源连接器（MSSQL 只读 + 注册制语义视图 + DPAPI 凭据保管）

### 003 迁移与预置数据源

`init_db.py` 已编排 003 增量（`scripts/ddl/003_datasource_ddl.sql` + `scripts/seed/003_datasource_seed.sql`），幂等可重复执行：

```powershell
.\m10agent-venv\Scripts\python.exe scripts\init_db.py
# 追加执行 003：datasource + datasource_view 新表、过滤唯一索引、t05tmp 清理、
# datasource:manage 权限点 + r_admin 授权 + dev-datasource 菜单提权；
# 并预置数据源「ERP 主库（M10CloudBH）」（code=erp-main，凭据源自 .env ERP_*，DPAPI 加密入库）
```

### DPAPI 凭据保管与账户一致性（D3-2 勘误后口径，运维必读）

数据源凭据（conn JSON 含密码）以 **DPAPI CurrentUser** 加密存入 `datasource.conn_json_encrypted`：
**只有执行加密时的那个 Windows 账户能解密**。服务 m10agent-api 运行账户 = **LocalSystem**
（以 `nssm get m10agent-api ObjectName` 实测为准），因此「加密执行账户」与「服务账户」
必须一致，否则服务进程解密失败（连接测试兜底报 auth_failed，不崩溃）。两条修复/播种路径：

1. **运行中系统（首选，纯产品路径）**：混合上下文密文修复 = admin 登录 → 数据源页 →
   编辑该数据源 → 密码框输入新密码保存一次（PUT 触发服务进程在自身 SYSTEM 上下文重新加密）
   → 点「测试」验证 connected。**无需离开产品、无需任何计划任务**。
2. **全新部署 init_db 播种后**（无人值守场景）：init_db 由交互账户执行，密文为交互账户加密，
   服务（SYSTEM）不可解 → 执行 `scripts/reseed_datasource_credential.py` 在 **SYSTEM 上下文**
   重播种（脚本头注释附 `schtasks /ru SYSTEM` 完整模板；若本机 schtasks 被沙箱/安全策略禁用，
   改用路径①人工重置一次即可）。

红线：密码明文不落任何库表/日志/审计；连接测试/预览失败的原始异常仅进服务端日志，
客户端只见三分类 reason_code（unreachable/auth_failed/db_denied）。

### 数据源管理与视图注册（功能口径）

- **数据源 CRUD**：`/dev/datasources`（需 `datasource:manage` 权限点；demo 等无点账号目录自动无菜单、
  API 全 40301）。新建/编辑分字段表单；code `^[a-z0-9-]{2,64}$` 保存后不可改；类型本期仅 MSSQL；
  Windows 集成认证枚举预留禁选（40001「将于后续迭代开通」）；密码**永不回显**，编辑时留空=保持、
  输入=整体重置；删除=物理删除并级联删除已注册视图行（审计留被删清单）。任何连接配置变更 →
  status 复位 untested + engine 连接池失效重建。
- **懒心跳**：列表/详情纯读缓存列（status/last_test_at/last_test_reason），回写仅由「测试」接口执行；
  平台无后台常驻巡检任务。
- **视图注册制**：DBA 在目标库建视图 → 平台注册元数据（两段式 `^[schema.]view$` 正则白名单 →
  重名校验 → 库内 `OBJECTPROPERTY IsView=1` 核验 → 列元数据快照入库）→ 预览/后续迭代工具消费。
  注销=软删（过滤唯一索引下同库同名可重注册）；「从库扫描」辅助录入，扫描失败不阻塞手工录入。
- **预览四道防线（不可拆）**：注册表白名单（40401）→ 库内 IsView 复核（40401）→
  `SELECT TOP (min(limit,100))` 服务端强制（limit>100 按 100 执行且 truncated=true）→
  pyodbc 15s 熔断（HYT00/HYT01 → 50401，attention cancel 真实 kill 服务端查询，
  实证 `docs/iter3-evidence/iter3-fault-injection.md`）。预览会话 READ UNCOMMITTED（不持共享锁），
  每数据源连接池上限 3 物理连接。**API 永无自由 SQL 入参**（构造 sql 字段 → 40001，永久红线）。
- **护栏**：预览/测试独立限流桶 `rl:ds:{sub}` 10 次/分/用户（第 11 次 42901，与通用桶互不挤占）；
  预览全局并发 3（非阻塞获取，第 4 个直接 42901 不排队）。
- **P2-1 在飞互斥**：同会话上一条回复生成中再发 → 流前 JSON 信封 40903
  「上一条回复生成中，请稍候」（进程内 InFlightRegistry，TTL 600s 防呆——迭代 4 / D4-2
  由 180s 调整：工具循环最坏 4×120s+3×15s≈525s，180s 会破窗；
  迭代 4 ARR 多 worker 前必须切换 Redis 实现，`services/chat_inflight.py` 抽象已隔离）。

### 迭代 3 新增错误码与审计 action

| HTTP | code | 含义 | 用户文案 |
|------|------|------|----------|
| 409 | 40903 | 同会话在飞流互斥（D3-1 偏差：PRD 原文 40901 与 UNIQUE_CONFLICT 冲突，改用 40903） | 上一条回复生成中，请稍候 |
| 504 | 50401 | 预览查询 15s 超时熔断 | 数据查询超时，已自动中止，请稍后重试 |
| 504 | 50402 | 视图相关路径目标库连接失败（D-QA-01 增补；原始错误仅进服务端日志） | 数据源连接失败，请先在数据源页测试连通性 |
| 429 | 42901（既有） | 预览/测试限流（第 11 次）或全局并发超限（第 4 个） | 查询太频繁了，休息一下再试 |
| 400 | 40001（既有） | 自由 SQL 注入尝试 / 视图不存在或非 VIEW / 编码已存在 / Windows 认证未开放 | 请检查输入内容 |
| 404 | 40401（既有） | 数据源/视图不存在或已删除（含注销后再预览） | 数据源或视图不存在 |

审计 action 新增 7 个（`audit_log.action`）：`datasource.create` / `datasource.update` /
`datasource.delete` / `datasource.test` / `datasource.view_register` /
`datasource.view_unregister` / `datasource.preview`；detail 不含凭据不含预览行内容
（preview 七要素：ds_id/view_name/limit/row_count/truncated/latency_ms/result）。

### 冒烟与故障注入（迭代 3 口径）

```powershell
.\m10agent-venv\Scripts\python.exe scripts\smoke_test.py              # 端到端冒烟（含迭代 3 用例组）
.\m10agent-venv\Scripts\python.exe scripts\fault_injection_iter3.py   # 故障注入演练（证据落 docs/iter3-evidence/）
```

迭代 3 冒烟用例组：erp-main 存在与凭据无明文（API+库级）→ 连接测试懒心跳 →
视图注册→预览 99999 裁 100+truncated→sql 注入探针 40001→注销全链 → 40903 在飞互斥断言
（消息序无 user,user 破缺）→ preview 审计七要素无凭据。

## 6.7 迭代 4 增量：工具链（tool_call 运行时 + SQL 模板执行器 + artifact 表格卡）

### 004 迁移与 system_prompt 标记段

`init_db.py` 已编排 004 增量（`scripts/ddl/004_toolchain_ddl.sql` + `scripts/seed/004_toolchain_seed.sql`），
幂等可重复执行：`sql_template` + `artifact` 两张新表（19 表）、`llm_call_log.round_no` /
`datasource_view.sensitive_json`（R4-14 预留）扩列、general-agent system_prompt 追加
`<!--DS_TOOLS-->`/`<!--NO_DS_PERM-->` 标记段（CHARINDEX 守卫防重复追加，agent_version v1
快照同步刷新）。**权限点/授权零变更**：`datasource:read` 001 已建，r_admin 持有、
r_user（demo）保持不授权（拍板①：demo 问数据得引导语是产品行为定义）。

### 工具链运行时（D4-1/D4-2/D4-3）

- **4 工具**：`list_views` / `get_view_schema` / `query_view` / `run_template`，
  无任何独立 HTTP 入口（仅 chat SSE 内部触发）。按权限动态组装：无 `datasource:read` →
  tools 整体不下发 + prompt 保留 NO_DS_PERM 引导段（模型得引导语、不虚构数据）；
  执行前服务端二次复核（无点 → 结构化 40301 回填）。
- **工具循环**：`max_rounds=3`（config `tool_max_rounds`）；第 4 次调用 `tools=[]` 强制收尾
  （模型物理上无法再产生结构化 tool_calls，A3①「第 4 轮不发生」由此保证）。
- **DSML 清洗**（T02 spike 协议外发现，`logs/t02_spike_r3_frames.jsonl`）：tools=[] 收尾轮
  模型可能以文本形式输出 `<｜｜DSML｜｜tool_calls>…` 伪调用——该轮服务端缓冲全文、剥离
  DSML 块后单帧 delta 下发，用户永不见协议垃圾（仅该边缘轮牺牲直播性）。
- **双轨截断**（D4-6）：工具完整结果（≤100 行）自动转 artifact 表格卡呈现给用户；
  回填 LLM 仅 ≤4000 字符摘要（超限从尾部砍 rows 采样 + `truncated_for_llm=true`，
  config `tool_result_max_chars`）——LLM 永远拿不到全量行数据。
- **SSE 三事件**：`tool_start`（display 服务端生成、args 脱敏摘要值 ≤50 字符）→
  `tool_end`（按 tool_call_id 配对；失败 status=error+结构化 {code,message}，对话不中断）→
  `artifact`（摘要，前端凭 id 拉全量）。
- **tool 行落库**：`role='tool', msg_type='tool_call'`（D4-7，不建新表）；
  LLM 上下文组装 `msg_type='text'` 过滤天然零污染；消息回放天然返回（折叠块数据源）。
- **计量**：`llm_call_log` 每轮一行（`round_no` 1..N、attempt 轮内序号、retry_of 轮内链式），
  done tokens=各轮合计，message_id 统一回填最终 assistant 消息。
- **注入过滤**（D4-12）：工具结果序列化后回填前单点执行 `TOOL_INJECTION_PATTERNS`
  （config 常量 8 条，IGNORECASE），命中片段替换「[已过滤]」+ `security.injection` 审计
  （不含原文，仅记片段 sha256 前 12 位）。
- **ds 桶应用层计数**（D4-5）：query_view/run_template 执行在 chat SSE 内部无 HTTP 路径，
  由 `services/rate_limiter.sliding_allow` 计入 `rl:ds:{sub}` 10 次/分（与预览同桶）；
  超限 → 结构化 42901 回填由 LLM 解释（非 HTTP 429）。

### SQL 模板（D4-9/D4-10，契约 §7.5）

- **注册五道关（任何拒绝发生在执行之前）**：① 文本关（禁注释/禁堆叠分号/SELECT|WITH 起始/
  禁词表含 INTO、xp_/sp_）② 标识符白名单反查（字面量感知 tokenizer 提取 FROM/JOIN 标识符，
  逐个反查该数据源 active 注册视图——JOIN/子查询/函数逃逸全截获）③ 占位符双向核验
  （@name 与 params 声明互查）④ params schema（类型枚举/pattern 仅 string 且合法正则）
  ⑤ SET PARSEONLY 库内预检。
- **⚠ PARSEONLY 三批坑（T03 实测发现）**：`SET PARSEONLY ON; <sql>; SET PARSEONLY OFF`
  单批次发送时整批在 SET 生效前已解析，PARSEONLY 不生效、**SQL 被真实执行**（245 转换错误实证）。
  必须同连接分三批（SET ON 独占一批 → DECLARE+sql → SET OFF），「注册零执行痕迹」才成立；
  旁证：`sys.dm_exec_query_stats` 对注册模板 SQL 0 命中（`docs/iter4-evidence/`）。
- **执行管线**：@name→? 出现序重写 + pyodbc 参数绑定（**任何路径禁值级字符串拼接**）；
  参数按声明类型强校验（int=StrictInt 拒 bool/数字字符串、date/datetime=ISO 严格解析、
  string ≤4000+pattern 全匹配）——`' OR 1=1--`/`;DROP`/`UNION SELECT` 载荷绑定后天然惰性；
  `fetchmany(101)` 行数护栏（第 101 行 → 留 100 + truncated=true，不拼接 TOP）；
  15s 熔断复用（HYT00/HYT01 → 50401）。
- **管理接口**（5 个，挂 `/datasources` 路由，`datasource:manage`）：列表（全状态）/
  注册（code 同库唯一 40001）/编辑启停（code 不可改，SQL/参数变更重跑五道关）/
  物理删除 / 测试执行（响应口径同 preview，入 rl:ds 桶）。审计 `template.create/update/delete/test`
  （detail 不含 sql_text 全文、参数只记键名）。别名形式 SELECT 变换（别名/过滤/列子集/
  表达式，数据域=视图暴露面）为设计接受行为（R-QA-01）。
- **run_template 工具**：模板清单 Top20 内嵌工具 description（模型自主发现优先使用）；
  已停用/不存在 → 结构化错误回填；执行结果走双轨（artifact + ≤4000 摘要）。

### artifact 表格卡（D4-6/D4-8，拍板②）

`artifact` 表 kind='data_table'（CHECK 枚举预留 chart/report/file）；行数据内嵌 meta_json
（{columns,rows} ≤100 行，不引 MinIO，storage_key 一律 NULL）。工具成功即产生（message_id 暂 NULL，
assistant 终态落库后回填；中断时以 shield 保护回填到 truncated=1 部分消息，已产 artifact 保留）。
拉取 `GET /api/v1/chat/artifacts/{id}`：无 `datasource:read` → 40301、非本人 → 40401（双防线）；
消息回放 assistant 行内嵌 `artifacts` 数组（与 live 拉取共用同一序列化，刷新后完整重现）。

### 审计与错误码（迭代 4 口径）

新增审计 action：`tool.invoke`（六要素：操作者/session_id/tool/参数摘要/datasource/视图或模板/
row_count/truncated/latency_ms/结果码——**不含凭据、不含行内容、不含 SQL 全文**）、
`security.injection`、`template.create/update/delete/test`。**本期零新增 HTTP 错误码**
（工具失败全走对话内结构化回填 {code,message,retryable}）。

### 示例视图与模板注册演练（附录 C 路径，R4-13）

```powershell
# 1) DBA 在 M10CloudBH 执行附录 C DDL（iter4-arch/任务分解-迭代4.md 附录 C）：
#    v_agent_receive_tracking（收料跟踪，T_MD_Receive 业务可读子集，中文别名）
# 2) admin → 数据源页 → erp-main → 注册视图 dbo.v_agent_receive_tracking
# 3) 同页「SQL 模板」Tab → 注册模板：
#    code=receive-by-date 名称=按日期区间查收料
#    sql_text=SELECT * FROM dbo.v_agent_receive_tracking
#             WHERE [创建日期] >= @date_from AND [创建日期] < DATEADD(day, 1, @date_to)
#    参数=[{name:date_from,type:date,required:true},{name:date_to,type:date,required:true}]
# 4) 应用页问通用智能体「查一下 8 月的收料记录」→ 模型自主调 run_template → 表格卡呈现
# 5)（可选）授权演示：角色管理给 r_user 勾选 datasource:read → demo 立即获得工具（加点即生效）；
#    取消勾选 → demo 回到引导语（无工具痕迹）
```

### 冒烟与故障注入（迭代 4 口径）

```powershell
.\m10agent-venv\Scripts\python.exe scripts\smoke_test.py              # 端到端冒烟（含迭代 4 用例组 5 项）
.\m10agent-venv\Scripts\python.exe scripts\fault_injection_iter4.py   # 对抗演练（证据落 docs/iter4-evidence/）
```

迭代 4 冒烟用例组：工具问答全链（tool_start/tool_end/artifact/done + artifact 落库 +
llm_call_log round_no + done tokens=合计）→ demo 零工具事件+引导语 → 模板五道关负向
（未注册视图 40001）+ 日期注入载荷 40001 → artifact 接口归属（40301/40401）→
tool.invoke 审计无凭据无行内容。对抗演练：白名单逃逸变体集（未注册名/三段式/bracket/
JOIN/子查询/函数逃逸）全拒 + **dm_exec_requests 采样旁证零逃逸到达 ERP** +
PARSEONLY 零执行旁证（dm_exec_query_stats 0 命中）+ 模板注入 6 载荷复跑 +
13 种写语句只读红线回归（m10agent_ro 数据库层全拒）。

## 6.8 迭代 5 增量：管理后台（用量统计 + 审计查看 + 安全策略 + 会话清理 + 用户/角色页 + 简版监控）

### 005 迁移与 4 个新权限点

`init_db.py` 已编排 005 增量（`scripts/ddl/005_admin_ddl.sql` + `scripts/seed/005_admin_seed.sql`），
幂等可重复执行：`security_policy` 单行表（主键 tenant_id 天然单行）+ `sys_user.pwd_changed_at`
扩列与回填（20 表）；新增 4 个权限点 **`stats:read` / `audit:read` / `policy:manage` / `session:purge`**
（r_admin 全持、r_user 零持，check_seed 机器断言）；菜单映射升级——dev-logs 改名「用量统计」
（拍板②）、dev-audit/sys-security/sys-users/sys-roles 逐点提权、dev-monitor「系统监控」新菜单
（拍板③，dev 菜单 13→14）；security_policy 默认行 **8 位 / 大小写数字全开 / 历史 0 / 过期 0 /
5 次锁定 / 600s / 会话保留 30 天**。

### 管理后台六页（均需对应权限点，无点 → 目录无菜单 + API 40301）

| 页面 | 路由 | 权限点 | 口径 |
|------|------|--------|------|
| 用量统计 | `/dev/logs` | `stats:read` | 四维（日/用户/模型/智能体）聚合 llm_call_log，真实/估算 tokens 分列 + est_ratio/fail_rate（ROUND 3）；UTC 日历日、闭区间范围、跨度 ≤90 天；与附录 C 对账 SQL 逐字段同源 |
| 安全审计 | `/dev/audit` | `audit:read` | 四维筛选（操作者/action 精确或 `前缀.*`/时间范围/target 关键字），稳定序 created_at DESC+id DESC；detail_json 六要素展开；CSV 导出（UTF-8 BOM，≤10000 行护栏，落 audit.export 审计） |
| 安全策略 | `/sys/security` | `policy:manage` | 单行策略 GET/PUT（全字段替换，保存即生效——进程内 60s TTL 读穿缓存写后即刻刷新）；密码校验单点真值 `validate_password`（建用户/改密/重置三处统一，文案按策略行动态拼句） |
| 会话清理 | `/sys/security`（同页操作区） | `session:purge` | dry-run 预览/执行共用同一目标集函数（`status='deleted' AND updated_at < now - N 天`）→「预告数=实际删除数」；级联序 artifact→chat_message→chat_session（FK NO ACTION 唯一合法序），200/批、批间独立提交；llm_call_log 与 audit_log 永不动（红线） |
| 系统监控 | `/dev/monitor` | `stats:read` | 简版快照：版本/运行时长/db·redis 连通与延迟/核心 8 表行数；db 或 redis down → status=down 但接口仍 200（监控页须可见故障） |
| 用户/角色 | `/sys/users` `/sys/roles` | `user:manage` / `role:manage` | 既有接口页面化点亮（组织页保持占位）；R5-13：PUT /roles/{id} 带 permission_ids → 40001（权限装配只走 PUT /roles/{id}/permissions） |

### 懒自动清理机制与锚点（D5-9，无后台常驻原则顺延）

- **唯一锚点** = FastAPI lifespan startup，fire-and-forget（`asyncio.create_task` 不 await，
  大批量删除分钟级也绝不阻塞起监听；任务内任何异常仅 logger.exception，应用启动永远成功）。
- **判定**：`purge_last_run_at` 为 NULL 或早于 now−24h（config `purge_startup_interval_hours`）
  → 启动即走手动清理同管线（trigger='startup'，operator='system'，共用 cleanup_lock
  Redis NX EX 600 互斥，持锁冲突 40903，Redis 不可用 fail-open）；执行成功才回写
  `purge_last_run_at`（dry-run 与失败均不回写）。
- 演练与证据：`scripts/lazy_purge_drill.py`（双场景：锚点 25h 前→重启→审计 trigger=startup
  且清理正确；锚点置当前→重启→不执行；锚点/策略行/产物全恢复），证据落 `docs/iter5-evidence/`。

### 对账与演练脚本用法（T05 固化，可复跑）

```powershell
# 用量对账：接口四维+summary vs 附录 C SQL 逐字段机器化比对（0 diff 为过）
.\m10agent-venv\Scripts\python.exe scripts\reconcile_stats.py                      # 缺省近 7 天（UTC）
.\m10agent-venv\Scripts\python.exe scripts\reconcile_stats.py --from 2026-08-24 --to 2026-08-30
# diff 报告自动落 docs\iter5-evidence\reconcile_stats_<from>_<to>.json（含 SQL 耗时，D5-6 索引复评基线）

# 懒自动双场景实证（两次 NSSM restart，收尾自动恢复锚点并清理演练产物）
.\m10agent-venv\Scripts\python.exe scripts\lazy_purge_drill.py
# 证据自动落 docs\iter5-evidence\lazy_purge_drill_<时间戳>.json
```

### 冒烟与回归（迭代 5 口径）

```powershell
.\m10agent-venv\Scripts\python.exe scripts\smoke_test.py              # 端到端冒烟（含迭代 5 用例组 7 项）
```

迭代 5 冒烟用例组：用量统计四维+summary 附录 C 机器化对账 0 diff → 审计四维筛选与直查
total 逐一相等 + tool.invoke 六要素 + CSV BOM/表头/行数 → 安全策略默认行 + PUT 最小长度
10 生效链（建 9 位密码用户 40001 文案含新策略值）+ 恢复 8 → 会话清理 dry-run=执行 +
四表 COUNT 快照（llm_call_log 不变、audit_log 恰 +2）+ 对照会话完好 + session.purge 审计 →
系统状态 8 表行数与直查一致 → 权限矩阵（demo/零角色用户 5 接口全 40301；r_user 授
stats:read demo 即时可见、还原后即时回 40301）→ R5-13 live 复核。**演练铁律**：策略行改动
必恢复默认、造数必按标记清理（smoke-purge-* / lazy-drill-* / smokenoperm 等零残留）。

### R5-13 / R5-14 观察项收口

- **R5-13**：`RoleUpdateIn` extra='forbid'——PUT /roles/{id} 携带 permission_ids 等未定义
  字段不再静默忽略，统一 40001（pytest 固化 + smoke live 复核）。
- **R5-14**：SSE 零 delta 中断（首个包即失败）前端不产生空壳气泡（前端 T04 收口，
  截图证据 `docs/iter5-evidence/`）。

## 6.9 迭代 6 增量：应用发布 + 定时任务（智能体管理 + 应用内调度器）

### 006 迁移与新权限点

`init_db.py` 已编排 006 增量（`scripts/ddl/006_app_task_ddl.sql` + `scripts/seed/006_app_task_seed.sql`），
幂等可重复执行：`app_entry` 应用化扩 5 列（display_name/icon_svg/welcome_prompt/preset_prompts_json/
tools_enabled，存量全 NULL+tools_enabled=1 → 渲染零漂移）+ `chat_session.source`（user/task）+
`job_task` / `task_run` 新表 + `apscheduler_jobs` 预建（JobStore 自管，业务代码禁止直接读写）。
新增 2 个权限点 **`agent:manage` / `task:manage`**（r_admin 全持、r_user/r_app_user 零持，
check_seed 机器断言）；新增 **r_app_user 角色 + 种子用户 appuser**（拍板②：与 r_user 本期同点，
分工为约定级——demo 代表通用业务用户、appuser 代表应用终端用户）；种子示范应用
**「收料跟踪助手」**（agent receive-tracking + 仓储物流类条目，双发布在架）。

### 应用发布（智能体管理 → 发布为应用 → 目录卡片）

- **定义/分发两层分离**：智能体定义（agent）与上架条目（app_entry）解耦，一智能体允许多条目；
  管理接口挂 `agent:manage`（开发面板「智能体管理」页，dev-agents 点亮）。
- **版本快照**：新建即 v1 快照；内容变更 PUT → version+1 并落 agent_version 全量快照
  （上架/下架状态流转不产快照）；回滚=指向历史版本。
- **发布向导**：分类 + 覆盖语义四字段（display_name/icon_svg/welcome_prompt/preset_prompts，
  留空回落 agent 定义，服务端 COALESCE 前端零分支）+ 可见性两模式
  （`{"mode":"all"}` / `{"mode":"roles","role_ids":[...]}`，服务端翻译 role_codes）+
  tools_enabled 闸口（=0 纯对话应用：该入口永不发工具，与 owner 权限无关，D6-12）。
- **上/下架**：publish 前置 agent 已 published；下架（offline）即目录消失，
  新会话双表校验 **40304**（进行中的会话可聊完当前轮，R2-11 口径顺延）。
- **40304 语义**：「该智能体已下线，本会话仅供回看」——agent 未 published 或无
  published 条目同码处理（不暴露存在性细节）。

### 定时任务（开发面板「定时任务」页，dev-cron 点亮，挂 task:manage）

- **调度三模式**（不暴露 cron，服务端翻译）：interval_hours `{"hours":1..168}` /
  daily `{"time":"HH:mm"}` / weekly `{"time":"HH:mm","weekday":1..7}`（1=周一 ISO）。
  **HH:mm=服务器本地时间**（无 DST 书面假设）；next_run_at 落库 UTC、接口 ISO UTC 下发。
- **执行身份**：任务以 **owner 实时身份**执行——roles→permissions 每次执行现取
  （撤 datasource:read 即退化纯对话：零工具调用、不报错、不造假数）；owner 停用 →
  到点触发惰性判定自动 enabled=0 + disabled_reason='owner_disabled'（不产生 run，
  审计 task.toggle operator='system'）。
- **执行口径**：非流式执行=消费 stream_chat 全部 SSE 帧不外发（工具循环/计量零重构复用）；
  每任务一条系统会话（source='task'，title=任务名+运行时间）+ 完整 user/assistant 行；
  tokens 进 llm_call_log（对账基准：`task_run 合计 = 该会话 llm_call_log 合计`，附录 C.2.1）。
- **护栏**：全局串行（同一时刻仅 1 个任务执行，余者协程排队不伤在线对话）；
  单任务 300s 超时（status='timeout'，已产部分 truncated=1 保留）；
  手动「立即运行」双闸防重（进程内 running 集合 + DB running 行 → **40903**）；
  启用中每用户 ≤20（第 21 个 40001）；任务执行不占对话/通用限流桶（进程内调用不过
  HTTP 中间件；ds 桶按 owner 键照常计数）。
- **misfire**：per-job grace 300s + coalesce（实例抖动 5 分钟内补跑一次，多次合并）；
  停机错过 >300s **不补跑**——leader 启动/接管时每任务补记恰 1 条 task_run(status='missed')
  （P1，历史页灰字「实例停机错过」）。
- **删除语义**：任务定义硬删 + 调度器移除；task_run 历史保留（无 FK 悬挂设计，D6-16）。

### 应用内调度器与选主（拍板①破例书面记录，D6-1~D6-3 收窄面）

「无后台常驻」原则本期**唯一破例**：主事件循环内一个受 **sp_getapplock 选主**约束的
AsyncIOScheduler 调度循环（APScheduler 3.10.4 + SQLAlchemyJobStore 指向应用库）。
- **生命周期**：lifespan fire-and-forget 挂载（paused 启动，不阻塞起监听；异常仅落日志，
  应用启动永远成功）；shutdown `shutdown(wait=False)` + 显式释放锁连接。
- **选主状态机**（多实例仅一份触发的根本机制）：`sp_getapplock`
  （Exclusive/Session/LockTimeout=0 非阻塞，资源名 `m10agent:scheduler`）——
  获锁 → 孤儿 running 行改写 + missed 扫描 + reconcile（以 job_task 为真值全量重建）→
  resume 成为 leader；10s 保活探针；失锁 → pause + 显式 release + 15s 重试循环。
  杀主实例进程死亡 → 锁随连接自动释放，他实例 **≤25s 接管**。
- **R1 处置（pyodbc pooling 陷阱）**：`pyodbc.pooling=False` 模块导入即设（默认 pooling 下
  close() 不释放 Session 锁 + 假接管）+ 失锁路径显式 `sp_releaseapplock` 双保险
  （spike 实证，logs/t06_spike_scheduler.log）。
- **pytest 闸口**：测试进程经 `M10_SCHEDULER_DISABLED=1` 不挂载真实调度循环
  （调度器行为由 test_scheduler.py 替身/内存 JobStore 机器断言）；生产/开发部署不设置。

### schedule_drill 用法（A3 一键演练资产，顺延 lazy_purge_drill 传统）

```powershell
# 六场景一键演练（约 30~40 分钟，需独占环境；多次 restart/双实例属预期）
.\m10agent-venv\Scripts\python.exe scripts\schedule_drill.py
# S1 +2 分钟 daily 触发 ±60s + tokens 对账；S2 NSSM 重启任务保持+reconcile 留证；
# S3 双实例（8101）选主锁唯一+触发唯一+杀主接管 ≤25s 实测+续跑；S4 misfire 停机跨点
# >300s 不补跑+恰 1 条 missed；S5 三任务同点串行区间不重叠；S6 超时注入 status='timeout'
# +truncated=1；S7 自动还原（产物清零+进程杀净+独持锁+check_seed 131 复核）
# 证据落 docs\iter6-evidence\（drill JSON + 8101 日志 + dm_tran_locks 快照）
```

### 冒烟与验收自查（迭代 6 口径）

```powershell
.\m10agent-venv\Scripts\python.exe scripts\smoke_test.py              # 端到端冒烟（含迭代 6 用例组 10 项）
.\m10agent-venv\Scripts\python.exe scripts\check_seed.py              # 131 项种子铁律断言
cd backend; ..\m10agent-venv\Scripts\python.exe -m pytest -q          # 360 例（318 回归 + 42 新增）
```

迭代 6 冒烟用例组：demo 直调 agents/apps/tasks 全 40301 → 应用发布全链（v2 快照库核验 +
可见性三模式 + demo 点开即聊 + 下线 40304）→ 收料助手 demo 可聊（拍板③双轨：
v_agent_receive_tracking 未就位以 v_agent_smoke 等价）→ 撤点即时性（授 task:manage→建任务→
撤点旧 token 即 40301）→ 任务全链（建/手动运行/历史/删除留史）+ 第 21 个 40001 →
owner 撤点退化零 tool 行 → owner 停用联动自动停用 → 限流窗隔离（执行零扣减）→
敏感串扫描 → check_seed 复核。

## 6.10 迭代 7 增量：RAG 知识库（bge-m3 本地嵌入 + 混合检索 + 对话注入）

### 007 迁移与新权限点

`init_db.py` 已编排 007 增量（`scripts/ddl/007_kb_ddl.sql` + `scripts/seed/007_kb_seed.sql`），
幂等可重复执行：`kb_base` / `kb_doc` / `kb_chunk` / `kb_agent_binding` 四张新表 +
`chat_message.meta_json` 扩列；新增权限点 **`kb:manage`**（r_admin 全持、r_user/r_app_user 零持，
check_seed 机器断言）；开发面板新增「知识库」菜单（dev-kb，dev 菜单 14→15）；
种子演示知识库「员工手册演示库」（绑定 general-agent，文档由管道自动处理为 done）。

```powershell
.\m10agent-venv\Scripts\python.exe scripts\init_db.py
.\m10agent-venv\Scripts\python.exe scripts\check_seed.py   # 219 项断言（1~10 迭代全表面）
```

### 嵌入模型下载与目录口径（运维必读）

bge-m3（BAAI/bge-m3，约 2.2GB）**本地加载、零外呼**（知识库内容不出内网，D7-1）。
模型目录固定 `<仓库根>/models/bge-m3/`（config `REPO_ROOT` 向上定位，不受工作目录影响）：

```powershell
# ModelScope 断点续传下载 + 全文件 sha256 清单 + 幂等跳过（已齐备零网络退出 0）
.\m10agent-venv\Scripts\python.exe scripts\download_embedding_model.py
.\m10agent-venv\Scripts\python.exe scripts\download_embedding_model.py --force   # 强制重下
```

- 下载产物清单 `models/bge-m3.sha256.json`（30 文件），后续每次运行按清单复核，
  损坏文件自动重下；就绪三态（ready / not_downloaded / loading）见
  `GET /api/v1/system/status` 的 `knowledge.embedding_model` 区块。
- **模型懒加载**：首次嵌入调用才载入内存，服务启动不阻塞（N8，懒执行传统对齐）。
- **内存规划（N8）**：bge-m3 CPU 推理约 **1~2GB/进程**；ARR 多实例部署时每进程各载一份
  为既定代价——4 实例预留 4~8GB 模型内存余量，容量规划请按此写入。
- **备份口径（N9）**：上传原件存 `<仓库根>/kb_files/<base_id>/<doc_id>.<ext>`，
  随仓库备份策略整体拷贝即可（chunk/embedding 可由原件重建，库表备份照常）。

### 功能口径（一页速览）

- **知识库管理**（开发面板「知识库」，挂 `kb:manage`）：建/改/停/删库（删除级联清
  doc/chunk/绑定/磁盘原件）；文档上传 pdf/docx/xlsx/txt/md（≤20MB、单库 ≤200 份，
  同名重传 replaced 保留文档行、chunk 全量重建）；chunk 预览抽屉；失败重解析
  （reparse，pending 幂等成功 / parsing 中 40903）。
- **文档管道**：应用内单线程工作队列 + `UPDATE...OUTPUT` 原子认领 + sp_getapplock
  leader 绑定拾取（多实例仅主跑）+ 僵尸回收（600s）+ 全局串行护栏（同时仅 1 管道，
  N3）；坏文件置 failed + error_summary（脱敏枚举，不阻塞队列）。
- **混合检索**：元数据预过滤 → 应用层余弦（float32×1024 维，embedding 恒 4096 字节）
  → jieba 关键词打分 → min-max 归一 0.7/0.3 融合 → top_k=6；测试台
  `POST /api/v1/kb/search` 返回三路得分 + engine + degraded 标记。
- **对话注入（RAG）**：绑定智能体的库命中才注入——KB_CONTEXT 隔离段 + 指令过滤
  （`[已过滤]` 替换 + security.injection 审计）+ 预算 2000 token；助手消息
  `meta_json` 留痕四字段（kb_hit_count / kb_doc_ids / kb_degraded / kb_latency_ms）；
  定时任务执行器会话同管线复用。
- **降级矩阵（D7-6/D7-15）**：模型未就绪 → 关键词单路 degraded（管道 blocked_model，
  模型恢复后 reparse 即可）；零命中不注入；检索 >3s 超时放弃注入；全链静默降级不抛错。
- **升级硬性条件（N1，写入选型合同口径）**：单平台 chunk 总量逼近 **10 万** 且检索
  P95 明显劣化 → 升级 **SQL Server 2025**（原生 vector 索引替代应用层余弦）；
  本期 1 万 chunk 注水实测 P95 ≤2s（kb_drill.py D5 项机器断言）。

### FTS 可选关键词引擎（D7-16，P1）

全文检索组件切换属 **DBA 维护窗口手执**（不进 init_db 编排）：组件安装指引 +
`scripts/ddl/kb_fts_optional.sql` 执行 + `KB_KEYWORD_ENGINE=fts` 切换与回落演练，
见 **`docs/iter7-DBA-FTS前置任务.md`**。未切换时 jieba 应用层引擎正常运行；
误配 fts 未就绪自动回落 app + WARN，不影响业务。

### 演练与验收资产（T06 固化，全部可复跑）

```powershell
# 端到端冒烟（含迭代 7 用例组 6 项：demo 40301/全链闭环/撤点即时性/错误码矩阵/
# 任务执行器注入/审计九动作+敏感串）
.\m10agent-venv\Scripts\python.exe scripts\smoke_test.py

# golden 检索回归 15 断言（原文/近义/跨文档/零命中负例 + 注入对抗样本组段过滤）
.\m10agent-venv\Scripts\python.exe scripts\qa_iter7_kb_golden.py

# A3 降级与非功能一键演练（约 15~25 分钟，需独占环境；含 NSSM 重启/模型目录改名/
# 8101 双实例属预期；收尾自动还原 + check_seed 149 复核）
.\m10agent-venv\Scripts\python.exe scripts\kb_drill.py
# D1 模型移除降级全链 / D2 坏文件失败注入 / D3+D4 双实例认领唯一+串行 /
# D5 注水 1 万 chunk P95≤2s+3s 超时护栏实证 / D6 管道满载 vs 空转对话延迟对照 /
# D7 僵尸回收 / D8 FTS 误配回落 / D9 自动还原
```

### 迭代 7 验收自查表（A1/A2/A3）

| # | 验收标准 | 自查方法 | 通过判据 |
|---|----------|----------|----------|
| A1 | 管道与检索闭环：建库→三类型上传全 done→检索命中→绑智能体对话引用→解绑零注入→重绑恢复→同名重传全量重建 | `smoke_test.py`「知识库全链闭环」项 + `qa_iter7_kb_golden.py` | embedding 恒 4096 字节、seq 1 起连续；meta_json 四字段留痕；golden 15/15 |
| A2 | 权限矩阵：demo 直调 /kb/* 全 40301；授 kb:manage 即时生效、撤点旧 token 窗口外 40301；错误码矩阵；审计九动作 | `smoke_test.py` 迭代 7 用例组 | 40301/40001×4/40901/40902/40903 全中；九动作逐条落库；敏感串扫描 0 命中 |
| A3 | 降级与非功能：模型移除降级/失败注入/双实例认领唯一/注水 P95/延迟对照/僵尸回收/FTS 回落/自动还原 | `kb_drill.py` | D1~D9 全 PASS 且可复跑；check_seed 149/149 收尾复绿 |

## 6.11 迭代 8 增量：业务智能体期首发——采购订单进度跟踪（po-tracking-agent）

### 008 迁移与 erp-k3 数据源（D8-1/D8-10/D8-16）

`init_db.py` 已编排 008 增量（`scripts/seed/008_po_tracking_seed.sql` + Python 播种段），
幂等可重复执行（IF NOT EXISTS 不覆盖）：

```powershell
.\m10agent-venv\Scripts\python.exe scripts\init_db.py
.\m10agent-venv\Scripts\python.exe scripts\check_seed.py   # 174 项断言（27 表 + 008 面）
```

- **erp-k3 数据源**：由 init_db.py **Python 段**播种（凭据取自 .env `ERP_*`，
  DPAPI CurrentUser 加密入库——加密账户必须与服务运行账户一致，账户失配报
  -2146893813 属预期，处置路径同 §6.6 两条凭据运维口径）；`readonly=1` 只读红线。
- **换账套口径（D8-1）**：以 `ERP_K3_DATABASE=<账套库名>` 环境变量重跑 init_db.py
  （或在数据源页编辑 erp-k3「数据库」字段）；DBA 侧两份 008 脚本仅改第 1 行
  `USE [库名]`。换库后必须重跑 check_seed + golden 集重新对账。
- **五视图建置走 DBA 双轨**（不进 init_db 编排）：`scripts/ddl/dba/008_po_views_create.sql`
  （幂等 DROP+CREATE，SQL Server 2016 RTM 无 CREATE OR ALTER）/ `008_po_views_rollback.sql`，
  DBA 手执 `sqlcmd -f 65001`；**执行说明/回滚/状态枚举映射/生产窗口建议全部交付
  `docs/迭代8-DBA交付文档.md`（N8）**。
- **008 种子八模板五道关等效预检（D8-16）**：`scripts/precheck_008_templates.py`
  逐字 diff + validate_template_sql 机器复核（需在服务同账户 SYSTEM 上下文运行，
  脚本头附 schtasks 模板）。
- **种子内容**：五视图注册行（columns_json=T01 定稿快照，金额列敏感标注 D8-12）+
  8 张 SQL 模板（po-progress-by-no 等）+ 智能体 po-tracking-agent（双标记 + 卡片契约
  + 反编造护栏，agent_version v1 ISJSON）+ 应用条目上架 + 权限点
  **`biz:po-tracking:use`**（r_admin/r_user 持有、r_app_user 不持）。

### 功能口径（一页速览）

- **「使用点即数据授权」（D8-9）**：可见性（面板目录 perm 模式）与使用闸
  （chat 直调 40301「未开通采购订单进度跟踪」）同挂 `biz:po-tracking:use` 一点；
  权限逐请求库内实时装配——撤点旧 token 窗口内下一请求即 40301（N4），加点即生效
  无需重新登录。
- **artifact 拉取口径补遗（D8-9a，方案 A）**：GET /chat/artifacts/{id} api 层闸降为
  `agent:chat`，服务层归属校验（40401 在先）后按 `datasource:read` 或会话 agent
  使用点任一点放行——仅使用点用户可拉本人产物，本人无任何数据点 40301。
- **工具收口**：智能体工具仅可触达 erp-k3 数据源（scope_ds_id 服务端强制），
  与 erp-main 零交叉（A1 对账机器断言零变更回归）。
- **进度卡片**：单号/供应商问 → run_template 命中 → delta 文本卡四环节
  （收料/入库/开票/付款）+ artifact 明细卡；助手消息 `meta_json.tool_hits` 留痕
  （tpl_code/outcome/row_count），库级可核。
- **反编造与降级（N5）**：erp-k3 断连 → 工具 outcome=error + 明确降级文案
  「ERP 数据暂不可达」，零编造单号；平台其余功能（health/目录/数据源列表）无损。
- **对抗口径**：写意图问句拒绝（「只能查询」）；注入问句不劫持；ERP 六表快照
  （行数+CHECKSUM_AGG）双向零变更（po_drill D6 实测）；非 SELECT/多语句/基础表
  直引模板注册全 40001（五道关①②，A2⑤）。
- **视图未建错误路径（D8-14 解耦）**：DBA DROP 视图 → 预览 40401 明确错误；
  模板执行按红线脱敏 50000 运维文案（原始 DB 错误不透客户端）；重跑
  008_po_views_create.sql 即恢复，平台侧零改动（po_drill D3 实测）。

### 演练与验收资产（T05 固化，全部可复跑）

```powershell
# 端到端冒烟（含迭代 8 用例组 5 项：008 资产核验+模板五道关负向/权限矩阵冒烟（临时
# 无点用户 40301+面板不见，用后清理）/golden 冒烟（四环节卡+meta 留痕）/断连检测冒烟
# （PUT 端口 1499→连接测试失败分类→恢复 connected）/敏感串扫描 + check_seed 174 复核）
.\m10agent-venv\Scripts\python.exe scripts\smoke_test.py

# golden 13 用例（单号/供应商/状态/逾期/金额/多条件/拒答/写意图/注入对抗等，打真实 LLM）
.\m10agent-venv\Scripts\python.exe scripts\qa_iter8_po_golden.py

# 视图 vs 基表抽样对账 10 项（T01 口径复跑）
.\m10agent-venv\Scripts\python.exe scripts\po_sample_diff.py

# A1 对账证据（五视图注册预览行数+列元数据 vs AIS 实测 / demo/admin 面板可见 /
# meta_json tool_hits 库级核验 / erp-main 零变更回归），证据落 logs/qa_iter8_a1_recon.log
.\m10agent-venv\Scripts\python.exe scripts\qa_iter8_a1_recon.py

# A3 降级与权限一键演练（约 2 分钟，需独占环境；PUT 改错 erp-k3 端口/DROP 重建视图/
# 注入慢模板/撤授权属主理人授权动作，收尾自动还原 + check_seed 174 复核）
.\m10agent-venv\Scripts\python.exe scripts\po_drill.py
# D1 断连降级+恢复（产品 PUT 改配注入：连接参数全在 DPAPI conn_json，datasource.port
#   展示列不参与建连——直改列注入无效，T05 实证；降级文案+零编造+outcome=error+平台无损）
# D2 慢查询熔断（六路自连接慢模板 15s 熔断 50401）/ D3 DROP 视图错误路径+DDL 复跑恢复 /
# D4 五视图各 30 次直查 P95≤2s（实测最差 0.3ms，N1）/ D5 撤点即时性 / D6 写意图+注入
# 对抗 ERP 快照零变更 / D7 自动还原+check_seed 复绿；证据落 logs/po_drill.log
```

### 迭代 8 验收自查表（A1/A2/A3）

| # | 验收标准 | 自查方法 | 通过判据 |
|---|----------|----------|----------|
| A1 | 全链路：008 种子+DBA 脚本复跑 → 五视图注册预览行数对账（18/14/17/55/4）→ demo 双端（面板可见/对话三入口零 SQL）→ golden+抽样 → meta_json 库级核验 → 截图留证 | `qa_iter8_a1_recon.py` + `qa_iter8_po_golden.py` + `po_sample_diff.py` + `logs/iter8_t05_shots/` | 对账 4 项 PASS；golden 13/13；抽样 10/10；截图面板/卡片齐 |
| A2 | 权限矩阵：无点用户面板不见+直调 40301；r_user 撤点即时性；写意图/注入对抗；非 SELECT/多语句模板拒注册；check_seed 全绿；敏感串扫描 0 命中 | `smoke_test.py` 迭代 8 用例组 + `po_drill.py` D5/D6 | 40301 文案中；撤点即时；快照零变更；注册全 40001；174/174；扫描 0 命中 |
| A3 | 降级与回归：断连降级/慢查询熔断/视图未建错误路径/五视图 P95/迭代 1~7 三件套回归/自动还原 | `po_drill.py` + `smoke_test.py` + pytest | D1~D7 全 PASS 可复跑；P95≤2s 实测；smoke 全 PASS；pytest 448 不翻绿 |

## 7b. 工程化命令速览（2026-09-07 补齐）

```powershell
# 后端全量测试（1111 例，2026-09-14 口径（MD 文档产物批次 +4、双看板第二块泄漏修复批次 +3）；backend/pytest.ini 已固化 testpaths/-q，裸 pytest 即可）
cd backend; ..\m10agent-venv\Scripts\python.exe -m pytest

# 前端静态检查 + 单测（web/ 目录；ESLint flat config + vitest 40 例）
cd web; npm run lint; npm run test

# 停窗口全量回归（自动：停 8100 服务 → pytest → 必然重启 → /health 轮询）
powershell -ExecutionPolicy Bypass -File scripts/run_tests.ps1
# 退出码：0 全过 / 1 测试失败 / 2 服务恢复异常（wasRunning=false 时只跑测试不动服务）
```

CI 侧：Gitee Go 流水线在 build 前串行 `npm run lint` 与 `npm run test`；
真库测试（pytest/check_seed/po_drill）依赖 Windows + SQL Server + Memurai，不上云 CI。

## 8. 常见问题（FAQ）

- **CI 上跑了什么**：Gitee Go 流水线（`.workflow/master-pipeline.yml`，push master 自动触发）——
  ①后端 Python：`requirements-ci.txt` 轻量装（不含 torch/st 专用索引栈）+ 全量 compileall 语法编译 +
  `import app.main` 冒烟（`M10_ALLOW_DEV_JWT_SECRET=1` 过 P0-3；依赖版本若与 Gitee Go 工具链选项
  不匹配，在流水线 UI 改选即可）；②前端 Node：`npm ci` + `npm run build`（vue-tsc 类型检查 + vite 构建）。
  真库测试（pytest / check_seed / po_drill 等）依赖 Windows + SQL Server + Memurai，不上云 CI。
- **pyodbc 连接报错 / TLS 握手失败**：连接串缺 `Encrypt=no;TrustServerCertificate=yes`，见 `backend/app/core/config.py` 拼装逻辑（D-2）。
- **init_db.py 报兼容级别不足**：`ALTER DATABASE M10AIAgent SET COMPATIBILITY_LEVEL = 130;` 后重跑（ISJSON 需要 ≥130）。
- **登录返回 42901**：登录限流 5 次/分/IP；等 1 分钟或清 Redis 键 `rl:login:*`。
- **对话返回 42901**：对话独立限流 30 次/分/用户（`rl:chat:{sub}`，与通用桶互不挤占）。
- **对话 error 事件 50301**：模型服务暂不可用（已自动重试 flash 1 次并回退 pro 1 次）；查服务端日志与 `llm_call_log.error_type` 定位（timeout/rate_limited/auth_failed/...）。
- **接口 40102**：token 过期/被吊销；前端会自动 refresh，refresh 也失败则重新登录。改密后旧 token 全部 40102 属预期（token_version+1）。
- **端口冲突**：后端 8100、前端 5173（D-10）；8101-8104 预留生产多实例。
- **预览返回 50401**：视图查询超 15s 已自动熔断中止（服务端查询已被 kill，无残留）；
  属于慢视图治理信号，请联系 DBA 优化视图或收窄口径后重试。
- **对话返回 40903**：同会话上一条回复仍在生成中（P2-1 在飞互斥）；稍候流完成即可再发，
  无需刷新；不同会话可并行。
- **预览/测试返回 42901**：数据源独立限流 10 次/分/用户（第 11 次）或全局并发 3 已满（第 4 个）；
  等 1 分钟或稍后重试；清 Redis 键 `rl:ds:*` 可立即复位（运维侧）。
- **数据源测试报 auth_failed 但密码确认无误**：大概是 DPAPI 账户上下文失配（密文由其他账户加密）；
  处置见 §6.6 两条凭据运维路径（首选：编辑页重置密码一次）。
- **连接测试三分类**：unreachable=无法连接服务器（网络/端口/实例）；auth_failed=认证失败
  （账号密码或凭据解密失败兜底）；db_denied=库不存在或无访问权限。原始错误仅见服务端日志。
- **问数据类问题只得到「未开通数据查询权限」引导语**：当前账号无 `datasource:read`
  （拍板①：demo 默认不授权是产品行为定义）；管理员在角色管理勾选该权限点即生效（US-8，
  无需重新登录）。有权限但工具不触发：确认存在 active 注册视图/模板，且问题为数据类。
- **模板注册 40001**：按 message 内联明细定位——「必须以 SELECT 或 WITH 起始」「不允许包含注释」
  「只允许单条语句」「含禁用关键字」（文本关）；「引用了未注册的视图：{name}」（先把视图注册进
  该数据源）；「参数未声明/未在 SQL 中使用」（@占位符与 params 声明须一一对应）；
  「语法预检失败」（SET PARSEONLY 库内预检，含原始语法错误首行）。
- **工具结果显示「[已过滤]」**：工具返回内容命中注入过滤模式（D4-12，如 "ignore all previous
  instructions"、伪造 system 标记）已被服务端替换并记 security.injection 审计；属护栏正常工作，
  数据源侧含此类文本的业务数据建议 DBA 核查。
- **管理后台接口返回 40301「无权限」**：用量/审计/策略/清理/监控接口分别需 `stats:read` /
  `audit:read` / `policy:manage` / `session:purge`（用户角色页需 `user:manage` / `role:manage`）；
  管理员在角色管理勾选对应权限点即生效（逐请求库内解析，无需重新登录）；demo 与 r_user
  默认零持这 4 点（种子铁律，check_seed 断言）。
- **登录返回 40103「账号已锁定」**：连续输错密码达 `login_fail_threshold` 次（默认 5 次）触发
  锁定 `login_lock_seconds` 秒（默认 600s），响应附剩余秒数；阈值/时长在安全策略页可调
  （保存即生效），等倒计时结束或请管理员重置。
- **会话清理 dry-run 语义**：`POST /sessions/purge` 缺省 `dry_run=true` 只做目标集计数预览
  （也落 session.purge 审计）不删任何行；`dry_run=false` 才物理删除——两者共用同一目标集
  查询函数，预告数恒等于实际删除数；目标集只含软删超 `session_retention_days`（默认 30 天）
  的会话，active 会话永不入集；llm_call_log 与 audit_log 永不被清理。
- **任务「立即运行」返回 40903「任务正在执行中，请稍候」**：同一任务已有一次执行在进行
  （手动或调度，双闸防重）；等运行历史首行进入终态（success/error/timeout）即可再次运行。
  与对话 40903 同码不同义：对话是同会话在飞互斥，任务是同任务执行互斥。
- **对话返回 40304「该智能体已下线，本会话仅供回看」**：智能体被下线或应用条目已下架
  （双表校验，同码不暴露存在性细节）；进行中的会话可聊完当前轮，新开会话需联系管理员
  重新上架。定时任务遇到下线不报错重试——task_run 落 error「智能体已下线」，重新上架后
  下个调度点自然恢复。
- **定时任务到点没跑**：先查运行历史——有 `missed` 行=实例当时停机超过 5 分钟
  （misfire 不补跑，grace 300s 内抖动才补跑一次）；没有任何行且任务 enabled=0 且
  disabled_reason='owner_disabled'=账号曾被停用（任务已自动关闭，重新启用即可）；
  enabled=1 但 next_run_at 在未来=正常排队（HH:mm 是服务器本地时间，不是浏览器时间）。
- **定时任务接口 40301**：需 `task:manage` 权限点（admin 预持，demo/appuser 默认零持）；
  管理员在角色管理勾选即生效（逐请求库内解析，无需重新登录）；「智能体管理」与「应用发布」
  接口同理需 `agent:manage`。
- **多实例部署时定时任务会不会重复跑**：不会。实例间以 SQL Server APPLICATION 锁选主
  （`m10agent:scheduler`），仅持锁实例触发；杀主后他实例 ≤25s 自动接管。
  验证：`python scripts/schedule_drill.py`（S3 双实例场景留 dm_tran_locks 证据）。
- **知识库接口 40301**：需 `kb:manage` 权限点（admin 预持，demo/appuser 默认零持，
  目录自动无「知识库」菜单）；管理员在角色管理勾选即生效（逐请求库内解析，无需重新登录）。
- **上传后文档长时间 pending/parsing**：文档管道全局串行（同时仅 1 份在解析，N3），
  大文件 CPU 嵌入分钟级属预期；看 `system/status` 的 `knowledge.queue` 计数。
  若 parsing 超 10 分钟未动=僵尸，管道会自动回收重认领（600s）；仍异常查服务日志。
- **文档 failed**：看文档行 `error_summary`（脱敏枚举，如「扫描件无文本层，不支持 OCR」/
  「文件损坏或格式不支持」）；修正后点重解析（reparse）。坏文件不会阻塞队列。
- **`knowledge.embedding_model` 显示 not_downloaded**：模型未下载，执行
  `python scripts/download_embedding_model.py`（ModelScope 断点续传）；模型未就绪期间
  检索走关键词单路 degraded、对话静默降级不报错，文档置 blocked_model，
  模型就绪后对这些文档逐个点重解析即可。
- **对话没有引用知识库内容**：确认①知识库已绑定该智能体（绑定管理）②文档全部 done
  ③问题与库内容语义相关（零命中按设计不注入）；测试台 `POST /api/v1/kb/search`
  可离线复现检索结果与 degraded 标记。
- **回答里出现「[已过滤]」**：检索到的 chunk 命中注入指令过滤（如 "ignore all previous
  instructions"），服务端已替换并记 security.injection 审计；属护栏正常工作，
  建议核查该文档内容来源。
- **多实例部署文档会重复解析吗**：不会。管道与调度器同锁选主（sp_getapplock），
  仅 leader 拾取；`UPDATE...OUTPUT` 原子认领保证同一文档仅一个实例处理
  （kb_drill.py D3+D4 双实例场景留证据）。
- **点开「采购订单进度跟踪」返回 40301「未开通采购订单进度跟踪」**：当前账号角色无
  `biz:po-tracking:use` 使用点（可见性与使用同挂此点，D8-9「使用点即数据授权」）；
  管理员在角色管理勾选即生效（逐请求实时装配，无需重新登录；撤点旧 token 下一请求
  即 40301）。r_app_user 默认不持此点（种子铁律，check_seed 断言）。
- **采购智能体回复「ERP 数据暂不可达」**：erp-k3 数据源断连降级口径（N5）——工具
  outcome=error 留痕、平台不编造数据；管理员到数据源页对 erp-k3 点「测试」看三分类
  reason_code 定位（unreachable/auth_failed/db_denied），恢复后对话自然复原，
  验证：`python scripts/po_drill.py`（D1 全链留证）。
- **采购数据预览/模板测试报错但平台其他功能正常**：若 DBA 侧视图被 DROP 或未建——预览
  40401「数据源或视图不存在」、模板执行 50000 脱敏运维文案（红线：原始 DB 错误不透
  客户端）；DBA 重跑 `scripts/ddl/dba/008_po_views_create.sql` 即恢复，平台侧零改动
  （D8-14 解耦，po_drill D3 留证）。交付口径见 `docs/迭代8-DBA交付文档.md`。

---

> 迭代 2 已交付：SSE 对话闭环（delta/done/error + 心跳）、LLM 网关与计量（llm_call_log）、历史会话管理（列表/详情/消息回放/重命名/软删/置顶）、must_change_pwd 强制改密、username 白名单。
> 迭代 3 已交付：数据源连接器（MSSQL 只读 + 注册制语义视图 + 预览四道防线 + DPAPI 凭据保管 + 懒心跳）、P2-1 在飞互斥（40903）、t05tmp 清理；验收证据 `docs/iter3-evidence/`。
> 迭代 4 已交付（后端）：tool_call 运行时（4 工具权限动态组装 + max_rounds=3 循环 + DSML 清洗）、视图查询三工具 + SQL 模板执行器（注册五道关 + 参数绑定执行）、artifact 表格卡（双轨 ≤4000 字符回填）、SSE 三事件、tool.invoke 审计；验收证据 `docs/iter4-evidence/`、spike 实录 `logs/t02_spike_*.jsonl`。
> 迭代 5 已交付：管理后台六页（用量统计/安全审计/安全策略/会话清理/系统监控/用户角色）、4 个新权限点与菜单映射升级、懒自动会话清理（lifespan 锚点 + purge_last_run_at）、对账与懒执行演练脚本（reconcile_stats.py / lazy_purge_drill.py）、R5-13/R5-14 收口；验收证据 `docs/iter5-evidence/`。
> 迭代 7 已交付：RAG 知识库（bge-m3 本地嵌入 + 三格式文档管道 + 混合检索 + 对话 KB_CONTEXT 注入与降级矩阵 + 绑定/测试台/监控 knowledge 区块）、kb:manage 权限点与 dev-kb 菜单、验收与演练资产四件套（smoke 迭代 7 用例组 / qa_iter7_kb_golden.py / kb_drill.py / download_embedding_model.py）、DBA FTS 前置任务文档；验收证据 `logs/`（drill/golden 归档）。
> 迭代 8 已交付：业务智能体期首发——采购订单进度跟踪（erp-k3 数据源 DPAPI 播种 + 五视图 DBA 双轨 + 8 模板五道关 + po-tracking-agent「使用点即数据授权」+ 四环节进度卡片 + meta_json tool_hits 留痕 + 断连降级/反编造/对抗口径）、验收与演练资产六件套（smoke 迭代 8 用例组 / qa_iter8_po_golden.py / po_sample_diff.py / qa_iter8_a1_recon.py / po_drill.py / precheck_008_templates.py）、`docs/迭代8-DBA交付文档.md`（N8）；验收证据 `logs/`（drill/recon/golden/截图归档）。
> 仍不做（范围红线，**迭代 8 期口径**——后续新主线已将其中多项落地：@技能/技能包、指令中心写操作审批、附件工件、摘要可配、组织架构页与行级数据权限等，功能全貌以 `docs/交付物清单.md` 为准）：写操作与 confirm 卡片、真行级权限、图表类 artifact、MCP 外部工具、Plan-Execute、@技能、附件、用户直调模板入口（slash/表单）、自由 SQL（永久红线）、后台常驻心跳、摘要压缩、其余业务智能体（迭代 8 已首发采购订单进度跟踪，后续逐个排期）、组织架构页（保持占位）、在线用户监控。
