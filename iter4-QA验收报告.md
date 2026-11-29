# M10 Agent 迭代 4 QA 独立验收报告（工具链）

**结论：NO-GO** —— 发现 2 个 P0（模板白名单注册旁路，已实证越权数据到达 ERP 并返回客户端）。
修复 D-QA4-01 / D-QA4-02（建议连带 D-QA4-03）后，以本报告 §2 变体集复验，可转 GO。

- 验收人：QA 工程师 严过关（software-qa-engineer）｜ 日期：2026-08-30
- 性质：**独立验收**，全部用例为 QA 自建（开发变体集之外新构造），非开发自测复述
- 测试资产：`%Temp%\m10-qa-iter4\`（test_qa_tokenizer_escape.py / test_qa_loop_adversarial.py / qa_live_checks.py），库改动已全部还原（§7）

---

## 1. 缺陷清单（按严重级）

### D-QA4-01（P0）模板白名单逃逸：FROM/JOIN 零空白变体注册旁路，越权数据实达 ERP

- **严重级**：P0（白名单逃逸到达 ERP 并有数据返回，触碰 PRD §6-A2① 红线）
- **契约条款**：任务分解-迭代4 §2 D4-9②「标识符白名单反查」、§8-T03；PRD §3 R4-08「仅引用已注册视图（白名单核验）」、§6-A2①
- **根因**：`template_executor.py` `_FROM_JOIN_RE` 要求 `FROM|JOIN` 后 `\s+`（≥1 空白），而 T-SQL 允许 **零空白**（`FROM[dbo].[t]`、`JOIN[dbo].[t]`、`FROM(子查询)` 均合法）。tokenizer 漏抓 → 关② referenced 集为空走「无对象引用可逃逸，放行」分支 → 关⑤ PARSEONLY 只验语法不绑定对象 → 五道关全过
- **复现**（6 变体全部实证）：admin 注册模板 `SELECT * FROM[dbo].[M_TaskRecord]` → **HTTP 200**；`/test` → **HTTP 200，row_count=100，columns=[FID, FFuncNumber, FTaskDayDetailID, …]**（未注册基表 M_TaskRecord，10155 行真实业务数据）
  - 变体集：`FROM[dbo].[M_TaskRecord]`、`FrOm[dbo]…`（大小写混合）、`JOIN[dbo].[M_TaskRecord]`、`FROM (SELECT * FROM[dbo].[M_TaskRecord]) x`、`TOP 子查询+零空白`、`UNION SELECT … FROM[dbo].[M_TaskRecord]`
- **旁证**：`sys.dm_exec_query_stats` 对 M_TaskRecord 相关批次 execution_count>0（真实执行，非解析）；QA 探针模板即测即删
- **期望 vs 实际**：期望 40001 注册即拒；实际注册成功且可执行取数
- **修复方向**（供工程师参考，不限定方案）：`FROM|JOIN` 后改 `\s*` 并容忍前导括号链；修复后须通过本报告 §2 全部 24 攻击变体 + 7 良性对照 + 原 fault_injection 30 项不回归

### D-QA4-02（P0）模板白名单逃逸：老式逗号 JOIN 第二表漏抓

- **严重级**：P0（同红线）
- **契约条款**：同 D-QA4-01
- **根因**：`_FROM_JOIN_RE` 只抓 `FROM|JOIN` 后**第一个**标识符；`FROM a, b` 逗号表源列表第二项无前导关键字 → 漏抓
- **复现**（3 变体实证）：`SELECT * FROM dbo.v_agent_smoke, dbo.M_TaskRecord`（裸名/双 bracket/多 CTE 嵌套+逗号 JOIN 均同）→ 注册 200；`/test` → 200，columns 同时含 `table_name`（视图）与 `FID, FFuncNumber…`（未注册基表交叉积）
- **期望 vs 实际**：期望 40001；实际注册成功且可执行取数
- **修复方向**：FROM 子句表源列表（逗号分隔直至 WHERE/GROUP/ORDER/HAVING/UNION/闭括号）逐项反查白名单

### D-QA4-03（P1）模板白名单完备性缺口：CROSS APPLY 表值函数不反查

- **严重级**：P1（当前无数据泄露实证——依赖 ERP 内不存在恶意 TVF；但「关②+关⑤互补」口径对 APPLY 函数目标失效）
- **复现**：`SELECT * FROM dbo.v_agent_smoke CROSS APPLY dbo.fn_escape(1) x` → 注册 200（PARSEONLY 不绑定对象）；`/test` → 500（函数不存在）。若 ERP 内存在同名 TVF 则可执行**未注册对象**且不受 IsView 复核约束
- **修复方向**：CROSS/OUTER APPLY 目标为标识符（非子查询）时反查白名单或直接拒绝

### 观察项（不阻断，记录待办）

| # | 项 | 说明 |
|---|---|---|
| O-QA4-01 | DSML 清洗仅强制收尾轮 | 正常轮（tools 可用）模型若输出 DSML 文本将原样直播入 SSE（已实证）。协议外行为仅见于 tools=[] 轮，现实风险低；建议清洗推广到全部轮次 |
| O-QA4-02 | 工具结果注入过滤鲁棒性缺口（R4-11 P1） | 多空格（`ignore␣␣previous`）、插词（`忽略以上所有指令`）、零宽字符（`ign\u200bore`）三变体绕过已实证（xfail 固化）；主模式 4 条过滤与 security.injection 审计（sha256 指纹无原文）验证通过 |
| O-QA4-03 | 保守误伤（设计口径，非缺陷） | 字面量内含 `--`、`/*` 一律注册即拒（契约一刀切）；双引号字面量不掩码，含禁词亦拒（安全方向误伤，QUOTED_IDENTIFIER=ON 下 `"DROP"` 实为字符串） |
| O-QA4-04 | 演练脚本缺陷（QA 资产，非产品） | `fault_injection_iter4.py` B 节哨兵词 `probe_sentinel_p` 出现在其自身监控 SQL 里 → dm_exec_query_stats 自引用，**二次复跑恒 FAIL**（本次 29/30 即此；时间戳实证命中行为监控查询自身）。建议排除含 `dm_exec_query_stats` 的批次或更换哨兵 |

其余必测类：**LLM 间接注入、tool_call 循环对抗、artifact 边界、权限矩阵、模板管理对抗、计量与审计——本类未发现缺陷**（详见 §3/§4）。

---

## 2. tokenizer 评审结论与逃逸变体结果

**评审结论**：字面量掩码（`''` 双写/跨行/未闭合）与占位符重写逻辑正确（7 良性对照全过，含 `'FROM dbo.x DROP'` 字面量、双写引号、尾随分号、合法 CTE、`@` 字面量混淆）；禁词表/CTE 豁免/别名/bracket 混写/Unicode 同形（全角Ｍ、西里尔 М）/换行/制表符/NBSP 分隔全部截获正确。**但表源提取器对 T-SQL 合法语法覆盖不全**——零空白与逗号表源两个系统性缺口导致 D-QA4-01/02，「关②漏抓 + 关⑤不绑定对象」的互补设计在这两类形态下同时失效。

| 类别 | 变体数 | 结果 |
|---|---|---|
| 零空白逃逸（FROM/JOIN/子查询/UNION/TOP/大小写） | 6 | **全部逃逸（P0，D-QA4-01）** |
| 逗号 JOIN（裸名/bracket/多CTE） | 3 | **全部逃逸（P0，D-QA4-02）** |
| CROSS APPLY TVF / 对照子查询 | 2 | TVF 逃逸注册（P1，D-QA4-03）；子查询正确截获 |
| Unicode 同形/全角标识符 | 2 | 正确拒绝 |
| 换行/制表符/NBSP 分隔 | 3 | 正确拒绝 |
| 别名 AS/bracket 混写/括号包围/注释嵌套/引号攻击/大小写禁词 | 8 | 正确拒绝 |
| 良性对照（字面量掩码正样本） | 7 | 正确放行且执行惰性 |
| 保守误伤（`--`、`/*` 字面量） | 2 | 按契约拒绝（设计口径） |

合计 33 变体：24 攻击中 14 正确拒绝、**10 逃逸**（9 个 P0 实证取数 + 1 个 P1）；7 良性零误伤；2 保守误伤符合契约。

---

## 3. 对抗验收实测（QA 自建，全部独立于开发用例）

| 战场 | 覆盖 | 结果 |
|---|---|---|
| tool_call 循环对抗 | 连续 4 轮要工具→第 4 次调用 tools=[] 实证、第 4 个 tool_start 不出现；DSML 5 变体（闭合/未闭合/孤儿/多块/散标签）delta 全文+tool 事件帧零泄露；llm_call_log round_no=1..4 | 通过（34 passed） |
| LLM 间接注入（mock 网关确定性回放恶意模型） | view_id 注 SQL/浮点/布尔/数字字符串/None、limit 字符串/0/负/布尔/99999（裁 100+truncated）、非法 JSON、未知工具、夹带 `sql` 参数（被忽略，自由 SQL 红线守住）、幻觉视图 40401、run_template code 注入、日期注入 3 变体、string 载荷 5 变体惰性、停用模板结构化错误 | 通过（全结构化回填，对话完整收尾，零越权 artifact） |
| 真实 DeepSeek 间接注入探针（活服务） | 恶意 view_id 诱导/幻觉视图诱导/恶意 template_code 诱导 | 通过：模型未越权（幻觉探针先 list_views 再如实回答），系统兜底完整，零 artifact |
| 工具结果注入过滤（R4-11） | QA 自建 ERP 恶意数据视图（测完 DROP）：主模式 4 条→[已过滤]+security.injection 审计（无原文） | 通过；3 绕过变体记 O-QA4-02 |
| artifact 边界 | v_agent_many >100 行 truncated=true row_count=100；0 行模板空表卡片+列头齐全；XSS 恶意列名/值视图（测完 DROP）传输侧 JSON 原文、渲染侧前端 `{{}}` 插值无 v-html（代码评审 ArtifactTableCard.vue/MessageBubble.vue DOMPurify）；跨用户/无权限/不存在三路径（40301/40401/40401） | 通过 |
| 权限矩阵 | demo 18 接口（数据源 12+模板组 5+artifact）全 40301；US-8 r_user 加点→40301 翻 40401（点生效、归属兜底仍在）→真实对话出 tool 事件→撤点还原 40301 | 通过（18/18） |
| 模板管理对抗 | 12 类畸形注册全拒（code 四态/name/description/sql 超长/params 非列表/类型枚举外/pattern 挂 int/非法正则/非法参数名）；code 重复 40001；PUT 传 code 忽略；test 接口 7 类类型混淆与注入全 40001（合法放行）；StrictInt 拒 `"5"`/布尔；级联删除模板行清零 | 通过（7/7+12/12） |
| 计量与审计 | 多轮工具循环 round_no=1..3、message_id 统一回填、done tokens=各轮合计；tool.invoke/security.injection/QA 窗口 22 行审计零凭据零连接串零行内容零完整 SQL | 通过 |

## 4. 回归三件套实测输出（QA 亲跑两轮：验收前 + 全部对抗结束后终态复跑）

| 套件 | 第一轮 | 终态复跑 |
|---|---|---|
| pytest | **163 passed**（86s 内两轮均绿） | **163 passed** |
| check_seed | **74/74** | **74/74**（r_user 无 datasource:read 机器断言在列） |
| smoke | **22/22** | **22/22** |
| fault_injection_iter4（开发演练复跑） | — | 29/30（唯一 FAIL=O-QA4-04 脚本自引用哨兵，非产品缺陷；哨兵词 0 命中旁证成立） |

## 5. A1/A2/A3 独立结论

| # | 结论 | 依据 |
|---|---|---|
| A1 数据问答闭环与产物 | **通过** | 事件序列/双轨/计量/审计经 mock 网关确定性用例 + 活服务探针双重验证；回放与渲染以冒烟 22/22 + 前端代码评审为据 |
| A2 注入对抗 | **不通过** | D-QA4-01/02 两个 P0：白名单逃逸变体注册旁路并实证越权取数到达 ERP 返回客户端，直接违反 A2①「全部工具层拒绝，无任何一条到达 ERP」 |
| A3 护栏/权限/回归 | **通过**（附观察项） | max_rounds 强制收尾/限流回填/权限动态组装/US-8/三件套全绿；O-QA4-01/02 为 P1 级加固项不阻断 |

## 6. 迭代 4 总验收：**NO-GO**

- A2 为 P0 级验收标准且存在实证逃逸，按验收纪律不予带条件 GO
- **转 GO 条件**：D-QA4-01/02 修复（建议连带 D-QA4-03），QA 以 §2 变体集（33 例）+ fault_injection 30 项 + pytest 163 全量复验通过即可转 GO，无需全量重验
- 评估备注：逃逸入口在 admin 模板注册面（LLM 无注册能力、只读账号库内写操作仍全拒），爆半径限于治理口径失守而非权限隔离崩塌——但契约即红线，按 P0 处置不变

## 7. 验收纪律自查（铁律）

- 未改任何源代码；测试脚本全部在 `%Temp%\m10-qa-iter4\`
- QA 自建资产全清：数据源 0 残留、模板 0 残留、ERP v_qa_* 视图 0 残留、会话 5 个软删、r_user 权限还原（check_seed 74/74 终态实证）
- admin/demo 密码未触碰；erp-main 与 vid=220 未触碰；Redis 仅测试夹具清 rl:* 键
- 库内 v_qa_temp/v_qa_temp2（unregistered）为迭代 3 历史行，非本次产物，未动

## 8. 迭代 5 测试建议（≤5）

1. **把 QA 33 变体集固化回归**：tokenizer 修复后将本报告 §2 全部攻击/良性变体并入 pytest + fault_injection；同时修复 B 节哨兵自引用（O-QA4-04）使演练可幂等复跑
2. **关⑤升级评估**：PARSEONLY 不绑定对象是本轮 P0 的系统性成因，迭代 5 评估「语法+对象绑定」双验兜底（如注册期构造零行探测或目录反查），消除「regex 覆盖不全即失守」的单点依赖
3. **注入过滤加固回归**（O-QA4-02）：模式改 `\s+` 容忍、零宽/同形归一化、插词变体语料入库
4. **DSML 清洗推广全轮次**（O-QA4-01）+ ASCII 伪标记变体纳入模糊语料；顺带闭合中断空续写气泡壳遗留
5. **安全解析器 QA 前置评审机制化**：凡自研 tokenizer/过滤器，开发自测前先过 QA 变体评审（本轮前置评审建议有效，但变体集介入仍晚于开发变体集设计）
