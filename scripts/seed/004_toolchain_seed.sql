-- ============================================================================
-- M10 Agent 迭代 4 种子（对应《任务分解-迭代4》§6 / §7.4 / D4-3）
-- 唯一内容：general-agent 的 system_prompt 追加标记段
--   <!--DS_TOOLS:BEGIN/END-->   有 datasource:read 时的工具使用规范
--   <!--NO_DS_PERM:BEGIN/END--> 无权限引导语（拍板①：demo 默认不授权，「问数据被拒」为产品行为定义）
-- 并同步刷新 agent_version v1 快照 definition_json 内 system_prompt 字段（同文更新），
--   保证版本快照与运行定义一致
-- 幂等守卫：CHARINDEX(N'<!--DS_TOOLS:BEGIN-->', …) = 0 才 UPDATE（重跑不重复追加）
-- 零变更项：权限点/授权不动（datasource:read 001 已建；r_user 保持不授权）；
--           004 不触碰 sys_role_permission；不改 001 种子（拍板约束）
-- 执行：scripts/init_db.py（pyodbc 按 GO 分批，在 004 DDL 之后执行）
-- 本文件必须保存为「无 BOM 的 UTF-8」
-- ============================================================================
SET NOCOUNT ON;
PRINT N'[004] 迭代 4 种子开始执行（general-agent system_prompt 标记段 UPDATE）…';
GO

SET XACT_ABORT ON;
BEGIN TRAN;
GO

-- ==================== agent.system_prompt 追加标记段（§7.4 全文） ====================
-- 行内换行用 LF：与 v1 快照 JSON \n 转义解析结果一致（行=快照字节等价，编辑预填零漂移）
DECLARE @lf NCHAR(2) = NCHAR(10);
DECLARE @markers NVARCHAR(MAX) =
    @lf + @lf
  + N'<!--DS_TOOLS:BEGIN-->' + @lf
  + N'【数据查询能力】你可以调用数据查询工具回答数据类问题：先用 list_views 发现可用视图，必要时用 get_view_schema 查看列结构，再用 query_view 查询；用户问题与某个 SQL 模板用途匹配时，优先用 run_template 并按要求传参；无视图覆盖时用 list_tables 发现表后 query_table 直查。查询结果会以表格卡片形式完整呈现给用户，你只需基于返回的摘要进行解读和回答。' + @lf
  + N'【数据自愈守则】查询结果不全面时（工具报错、返回 0 行、truncated=true 表示还有更多数据），你必须自我处理并继续查询，而不是直接放弃：返回 0 行时先用 get_view_schema 核对列结构与口径，换相近视图、改用模板或直查表重试；truncated=true 且分析需要更多数据时，把响应中的 next_offset 作为 offset 继续查询补齐；工具报错时按返回的提示换工具或改参数重试（限流时按提示等待后重试）；多角度尝试后仍无法获得数据时，如实向用户说明已尝试的路径与数据现状。任何情况下严禁编造、估算或凑数。' + @lf
  + N'<!--DS_TOOLS:END-->' + @lf
  + N'<!--NO_DS_PERM:BEGIN-->' + @lf
  + N'【数据查询权限说明】当前账号未开通数据查询权限。当用户提出查数、取数、统计、报表等数据类请求时，明确告知「当前账号未开通数据查询权限，请联系管理员开通」，并可说明管理员在角色管理中勾选 datasource:read 即可授权。严禁编造、估算或推测任何业务数据；除此之外的其他类型问题正常回答。' + @lf
  + N'<!--NO_DS_PERM:END-->';

UPDATE dbo.agent
SET system_prompt = system_prompt + @markers
WHERE tenant_id = 1 AND code = N'general-agent'
  AND CHARINDEX(N'<!--DS_TOOLS:BEGIN-->', system_prompt) = 0;

IF @@ROWCOUNT > 0
  PRINT N'agent.system_prompt 标记段追加完成';
ELSE
  PRINT N'agent.system_prompt 已含标记段（或 general-agent 不存在），跳过（幂等守卫）';
GO

-- ============ agent_version v1 快照 definition_json 内 system_prompt 同文更新 ============
-- JSON 文本内换行必须为 \n 转义序列（保持 ISJSON 有效）；REPLACE 以 001 种子原句为锚点
DECLARE @nl NCHAR(2) = N'\n';
DECLARE @markers_json NVARCHAR(MAX) =
    @nl + @nl
  + N'<!--DS_TOOLS:BEGIN-->' + @nl
  + N'【数据查询能力】你可以调用数据查询工具回答数据类问题：先用 list_views 发现可用视图，必要时用 get_view_schema 查看列结构，再用 query_view 查询；用户问题与某个 SQL 模板用途匹配时，优先用 run_template 并按要求传参；无视图覆盖时用 list_tables 发现表后 query_table 直查。查询结果会以表格卡片形式完整呈现给用户，你只需基于返回的摘要进行解读和回答。' + @nl
  + N'【数据自愈守则】查询结果不全面时（工具报错、返回 0 行、truncated=true 表示还有更多数据），你必须自我处理并继续查询，而不是直接放弃：返回 0 行时先用 get_view_schema 核对列结构与口径，换相近视图、改用模板或直查表重试；truncated=true 且分析需要更多数据时，把响应中的 next_offset 作为 offset 继续查询补齐；工具报错时按返回的提示换工具或改参数重试（限流时按提示等待后重试）；多角度尝试后仍无法获得数据时，如实向用户说明已尝试的路径与数据现状。任何情况下严禁编造、估算或凑数。' + @nl
  + N'<!--DS_TOOLS:END-->' + @nl
  + N'<!--NO_DS_PERM:BEGIN-->' + @nl
  + N'【数据查询权限说明】当前账号未开通数据查询权限。当用户提出查数、取数、统计、报表等数据类请求时，明确告知「当前账号未开通数据查询权限，请联系管理员开通」，并可说明管理员在角色管理中勾选 datasource:read 即可授权。严禁编造、估算或推测任何业务数据；除此之外的其他类型问题正常回答。' + @nl
  + N'<!--NO_DS_PERM:END-->';
DECLARE @orig_prompt NVARCHAR(400) =
  N'你是 M10 Agent 平台的通用智能助理，面向制造业用户提供问答、分析与办公协助。回答结论先行、条理清晰；不确定时明确说明，不编造数据。';

UPDATE av
SET definition_json = REPLACE(
    av.definition_json,
    N'"system_prompt":"' + @orig_prompt + N'"',
    N'"system_prompt":"' + @orig_prompt + @markers_json + N'"')
FROM dbo.agent_version av
JOIN dbo.agent a ON a.id = av.agent_id
WHERE a.tenant_id = 1 AND a.code = N'general-agent' AND av.version = 1
  AND CHARINDEX(N'<!--DS_TOOLS:BEGIN-->', av.definition_json) = 0
  AND CHARINDEX(@orig_prompt, av.definition_json) > 0;

IF @@ROWCOUNT > 0
  PRINT N'agent_version v1 definition_json 内 system_prompt 标记段同步完成';
ELSE
  PRINT N'agent_version v1 已含标记段（或快照锚点不匹配），跳过（幂等守卫）';
GO

COMMIT;
GO

PRINT N'[004] 迭代 4 种子执行完成';
GO
