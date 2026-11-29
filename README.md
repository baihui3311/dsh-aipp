# M10 发布台（DSH 伴侣版 · 单用户）

制造业 ERP 数据/知识资产的**发布与管理系统**：DSH 宿主负责会话与生成，发布台负责
发布 / 分类 / 卡片画廊 / 数据配置 / 知识库管理。单用户、无登录、无授权概念，
本机 `127.0.0.1:8000` 直进画廊。

> 设计基线：《系统功能设计报告（最终版）》+《系统界面设计报告（最终版 · DSH 风格）》（2026-11-29）

## 一键安装

```powershell
powershell -ExecutionPolicy Bypass -File scripts\local_install.ps1
```

1. 建 `.venv` 并安装 `backend/requirements.txt`（已裁剪：无 faster-whisper/av/apscheduler/redis）
2. 生成 `.env`（APP_DB_KIND=sqlite；建议补 ERP_* 占位以便种子数据源注册）
3. `init_db`：最小 schema（~30 表，075 发布台扩列）+ 种子；自检 WARN 仅提示不阻断
4. `check_seed` 铁律复核

可选：嵌入模型 `.\.venv\Scripts\python.exe scripts\download_embedding_model.py`（~2GB；
不装则 KB 检索自动降级关键词）

## 一键启动

```powershell
powershell -ExecutionPolicy Bypass -File scripts\local_run.ps1     # http://127.0.0.1:8000 直进画廊
```

无登录页；顶栏可切组织（sys_dept 三级树）与中/EN 语言；时间戳按显示时区渲染。

## DSH 挂载（伴侣形态）

见 `bundle/README.md`。要点：安装 `bundle` 与 `bundle\glue` 两个包进 profile，
并把二者加入 profile 的 `dsh.profile.bundles` 数组；宿主会话内 `app_publish`
一键发布（三写事务），`m10-preset-*` 直通 agent 会话，`/m10` 命令列清单。

## 目录

- `backend/app/mcp_stdio/` — MCP stdio 薄壳（14 工具 + resources，零依赖）
- `backend/app/services/publish_service.py` — 发布编排（三写事务）
- `bundle/` — DSH bundle（cordis.patch.yml）+ glue 插件 + presets 直通车
- `web/dist/` — 前端单文件 SPA（DSH 风格，由后端托管）
- `scripts/migrate_v2.py` — 旧库存量迁移（五类：数据源/KB/发布物/agent/分类）

## 验收/测试

```powershell
$env:APP_DB_PATH="data/test_m10agent.db"; py scripts/init_db.py
cd backend; ..\.venv\Scripts\python.exe -m pytest tests -q
```

当前基线：24 passed（保留域套件 19 + 发布台自有 5：三写事务/preset 直通/分类兜底/画廊筛选/启停删日志）。

## 红线（实现时不可违反）

1. 画廊/管理查询一律 kind 分流单表口径（禁 list_visible_entries 双表 join）
2. publish_webapp 入口不复用（artifact 强依赖）；发布走 publish_service 三写
3. 口令永不出 M10 侧 DPAPI；bundle patch env 仅非敏感项
