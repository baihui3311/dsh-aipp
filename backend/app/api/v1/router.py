"""v1 路由汇总（发布台版：单用户、无鉴权闸）。

保留：catalog（去授权）/ datasources / audit(读) / agents(CRUD) / apps(条目) /
kb / orgs(三级树) / sysconfigs / i18n / sys_catalog / webapps / memory。
新增（P1）：gallery / publish-entries / publish-logs / stats/dashboard / system-info。
移除：对话/技能/专家/通道/调度/告警/工作项/插件/认证/用户/角色/权限点/apikey/
星空(apis)/连接器/同步/客户端安装/数据API开放面/业务MCP双面 等域（详见功能设计报告第七节）。
"""
from fastapi import APIRouter

from app.api.v1 import (
    agents,
    api_connections,
    apps,
    audit,
    catalog,
    datasources,
    discovery,
    i18n,
    kb,
    kb_folder,
    memory,
    orgs,
    publisher,
    sys_catalog,
    sysconfigs,
    webapp_refresh,
    webapps,
)

router = APIRouter()
router.include_router(catalog.router)
router.include_router(datasources.router)
router.include_router(discovery.router)
router.include_router(audit.router)
router.include_router(agents.router)
router.include_router(apps.router)
router.include_router(kb.router)
router.include_router(kb_folder.router)
router.include_router(orgs.router)
router.include_router(sysconfigs.router)
router.include_router(webapps.router)
router.include_router(webapp_refresh.router)
router.include_router(api_connections.router)
router.include_router(sys_catalog.router)
router.include_router(i18n.router)
router.include_router(memory.router)
router.include_router(publisher.router)
