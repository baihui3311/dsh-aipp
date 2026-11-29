"""v1 路由汇总（挂载于 /api/v1，契约 7.1）。

T02 已挂：auth / users / roles / permissions。
T03 已挂：catalog（GET /app-catalog）。
迭代 2 / T02 已挂：chat（POST /chat/completions，SSE）。
迭代 3 / T02 已挂：datasources（数据源 6 接口 + 视图 5 接口，全挂 datasource:manage）。
迭代 5 / T02 已挂：security（GET/PUT /security/policy + POST /sessions/purge）。
迭代 5 / T03 已挂：stats（GET /stats/usage + GET /system/status，stats:read）、
audit（GET /audit/logs + /audit/logs/export + /audit/operators，audit:read）。
迭代 6 / T02 已挂：agents（智能体管理 6 接口）、apps（应用发布 5 接口），全挂 agent:manage。
迭代 6 / T03 已挂：tasks（定时任务 8 接口，全挂 task:manage，数据范围=本人）。
迭代 7 / T02 已挂：kb（知识库 bases/docs/chunks/bindings/agent-options，全挂 kb:manage）。
迭代 10 / T02 已挂（空壳先行，D10-25③，实现权按任务卡让渡）：
orgs（T03，org:manage）、skills（T05/T06，skill:manage）、commands（T07，command:confirm）、
sysconfigs（T04，config:manage）、mcp（T08，mcp:manage）、apikeys（T13，apikey:manage）、
plugins（T14，plugin:manage）、experts（T16，expert:manage）、
channels（T09，model:manage）、scopes（T15，scope:manage）。
"""
from fastapi import APIRouter

from app.api.v1 import (
    agents,
    apikeys,
    apis,
    apps,
    audit,
    auth,
    bizalerts,
    catalog,
    channels,
    chat,
    client_setup,
    commands,
    connectors,
    data_apis,
    datasources,
    experts,
    i18n,
    kb,
    mcp,
    mcp_connections,
    mcp_server,
    memory,
    workitems,
    open_data,
    orgs,
    permissions,
    plugins,
    roles,
    scopes,
    security,
    skills,
    stats,
    syncs,
    sys_catalog,
    sysconfigs,
    tasks,
    users,
    webapps,
)

router = APIRouter()
router.include_router(auth.router)
router.include_router(users.router)
router.include_router(roles.router)
router.include_router(permissions.router)
router.include_router(catalog.router)
router.include_router(chat.router)
router.include_router(datasources.router)
router.include_router(security.router)
router.include_router(stats.router)
router.include_router(audit.router)
router.include_router(agents.router)
router.include_router(apps.router)
router.include_router(tasks.router)
router.include_router(kb.router)
# ---- 迭代 10 空壳挂载（D10-25③：T02 落全部 include 行，此后不再碰这些模块文件） ----
router.include_router(orgs.router)
router.include_router(skills.router)
router.include_router(commands.router)
router.include_router(sysconfigs.router)
router.include_router(mcp.router)
router.include_router(apikeys.router)
router.include_router(plugins.router)
router.include_router(experts.router)
router.include_router(channels.router)
router.include_router(scopes.router)
# ---- 迭代 11：网页小程序（发布=webapp:manage，详情=agent:chat 登录即可看） ----
router.include_router(webapps.router)
# ---- 迭代 13：API 管理（管理=api:manage；执行=api:invoke + 接口级授权双闸） ----
router.include_router(apis.router)
# ---- 腾讯文档扫码连接器（发起=mcp:manage 守门；回调=免鉴权 + state 单次防 CSRF） ----
router.include_router(connectors.router)
# ---- 迭代 15：同步（星空用户同步执行/名单=sync:manage；数据权限同步占位无端点） ----
router.include_router(syncs.router)
# ---- C/S 客户端安装包下载（免鉴权：安装器/锚点无 Bearer；公开产品物料） ----
router.include_router(client_setup.router)
# ---- 业务预警（036：管理面全挂 bizalert:manage；对话生成走 save_alert 工具链） ----
router.include_router(bizalerts.router)
# ---- 039 分类管理（企业应用态分类 CRUD/导入 + 用户分类授权，全挂 catalog:manage） ----
router.include_router(sys_catalog.router)
# ---- 042 多语言（bundle 免鉴权；条目管理/种子/导入挂 i18n:manage） ----
router.include_router(i18n.router)
# ---- 043 数据 API（管理=dataapi:manage；对外数据面=双通道认证+双闸，open 前缀） ----
router.include_router(data_apis.router)
router.include_router(open_data.router)
# ---- 043 MCP 连接（管理=mcpconn:manage；自助=登录态 owner=self；数据面=JSON-RPC） ----
router.include_router(mcp_connections.router)
router.include_router(mcp_server.router)
# ---- 2.1.47 记忆生命周期（个人设置：列表/删除/清空/整合，登录态 owner=self） ----
router.include_router(memory.router)
# ---- 2.1.74 工作项与准入（dsh 对照 P1；task:manage 复用权限点） ----
router.include_router(workitems.router)
