"""动态目录引擎测试（契约 7.3 / T03 验收 5 条）。

覆盖：
1. admin 全量结构：20 分类（038 改版后 17 业务 + 3 AI大脑，含空分类）、
   dev 24 菜单、sys 7 菜单（039 +sys-catalog、042 +sys-i18n）、3 快捷操作、stats.agents>=3
2. demo 差异：dev_panel.sections=[]、sys_panel.menus=[]，app_panel 与 admin 一致
3. visibility_json 三模式：roles / all_except 改库即生效（无需重启）
4. agent.status → offline：条目消失 + stats.agents=0 + dev-agents 角标=0，改回恢复
5. 认证与性能：无 token 40102；P95 ≤ 300ms（本机种子级数据量）

注意：改库用例均以 try/finally 恢复种子口径，保证用例互不污染、
check_seed.py 在测试后仍可复核通过。
"""
from __future__ import annotations

import time
from typing import Dict, List

from sqlalchemy import text

from app.core.database import SessionLocal

GENERAL_AGENT_CODE = "general-agent"
GENERAL_CATEGORY_CODE = "general"

# 种子口径（6.3~6.6）：分类按 sort,id 升序；dev 24 菜单分 3 节；sys 6 菜单；3 快捷操作
# （迭代 5 / 005 种子：dev 13→14，+dev-monitor「系统监控」，拍板③/D5-10；
#  迭代 7 / 007 种子：dev 14→15，+dev-kb「知识库」section=2/sort=4，dev-apikeys sort 4→5；
#  迭代 10 / 009 种子：dev 15→17，+dev-experts/dev-models；sys 4→5，+sys-config「系统设置」，D10-23；
#  迭代 11 / 011 种子：dev 17→18，+dev-webapps「网页小程序」section=1/sort=4 落「技能」正下方；
#  迭代 12 / 014 种子：7→10，+yunying/pmc/chengben 三分类（AI大脑组 group_code='ai-brain'，sort 8-10）；
#  038 种子：6 改名+10 新增（zongban/yanfa/caiwu/yingxiao/shangwu/tixi/xingzheng/renli/pingtai/xinxi），
#  全量 20 分类 sort 1~17，AI大脑三分类 sort 与业务分类共段（8~10）；
#  039 种子：sys 5→6，+sys-catalog「分类管理」（catalog:manage 闸，sort=6））
CATEGORY_CODES = [
    "zongban", "yanfa", "caiwu", "yingxiao", "shangwu", "jihua", "tixi",
    "caigou", "yunying", "shengchan", "pmc", "zhiliang", "chengben",
    "cangchu", "shebei", "xingzheng", "renli", "pingtai", "xinxi", "general",
]
AI_BRAIN_CODES = ["yunying", "pmc", "chengben"]
DEV_MENU_COUNT = 27  # 024 dev-sessions；028 dev-api-records；029 +dev-sync-users/dev-sync-dataperm；036 +dev-bizalerts；043 +dev-dataapi/dev-mcpconn（资源组 section 2）；057 +dev-workitems「工作项与准入」（dsh 对照 P1 管理面，同 section 2 挂 task:manage）
SYS_MENU_COUNT = 7  # 039 +sys-catalog；042 +sys-i18n「多语言管理」（i18n:manage 闸，sort=7）
QUICK_ACTION_COUNT = 3


def scalar(sql: str) -> int:
    db = SessionLocal()
    try:
        return db.execute(text(sql)).scalar()
    finally:
        db.close()


def _get_catalog(client, headers: Dict[str, str]) -> dict:
    """调 GET /app-catalog 并断言成功封装，返回 data。"""
    resp = client.get("/api/v1/app-catalog", headers=headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["code"] == 0, body
    return body["data"]


def _dev_menus(data: dict) -> List[dict]:
    """展开 dev 面板全部分节菜单（保持节内顺序）。"""
    return [menu for section in data["dev_panel"]["sections"] for menu in section["menus"]]


def _update_db(sql: str, params: dict) -> None:
    """直改库内目录元数据（验证「改库即生效，无需重启」）。"""
    db = SessionLocal()
    try:
        db.execute(text(sql), params)
        db.commit()
    finally:
        db.close()


class TestAdminCatalog:
    """验收 1：admin 全量结构。"""

    def test_user_card(self, client, admin_headers):
        data = _get_catalog(client, admin_headers)
        user = data["user"]
        assert user["id"] == 1
        assert user["name"] == "系统管理员"
        assert user["role_label"] == "系统管理员"  # 首个角色 r_admin 的显示名
        assert user["avatar_text"] == "系"  # 姓名首字

    def test_categories_seven_with_empty(self, client, admin_headers):
        data = _get_catalog(client, admin_headers)
        categories = data["app_panel"]["categories"]
        assert [c["code"] for c in categories] == CATEGORY_CODES
        assert [c["sort"] for c in categories] == sorted(c["sort"] for c in categories)
        # 迭代 12 / 014 种子：group_code 分组——AI大脑组（yunying/pmc/chengben）
        # additive 下发；存量 7 业务分类 group_code=null 零漂移
        assert [c["code"] for c in categories if c["group_code"] == "ai-brain"] == AI_BRAIN_CODES
        assert all(c["group_code"] is None for c in categories if c["code"] not in AI_BRAIN_CODES)
        # 空分类允许下发（渲染空态）：caigou（迭代 8 / 008 种子采购订单进度跟踪）、
        # cangchu（迭代 6 / 006 种子收料跟踪助手）与 general 必有条目；AI 大脑三分类
        # 在演示库含手动发布的岗位大脑应用（014 之后）亦可为非空——
        # 除上述六个分类外不得再出现其他非空分类（2026-09-14 演示库漂移修容）
        must_have = {"caigou", "cangchu", GENERAL_CATEGORY_CODE}
        allowed = must_have | set(AI_BRAIN_CODES)
        non_empty = [c["code"] for c in categories if c["entries"]]
        assert set(non_empty) <= allowed, non_empty
        assert must_have <= set(non_empty)
        for category in categories:
            assert category["icon_svg"], "分类图标不得为空"
            assert isinstance(category["entries"], list)

    def test_general_agent_entry(self, client, admin_headers):
        data = _get_catalog(client, admin_headers)
        general = next(
            c for c in data["app_panel"]["categories"] if c["code"] == GENERAL_CATEGORY_CODE
        )
        assert len(general["entries"]) == 1
        entry = general["entries"][0]
        assert entry["agent_code"] == GENERAL_AGENT_CODE
        assert entry["name"] == "通用智能体"
        assert entry["entry_id"] >= 1
        assert entry["welcome_prompt"]  # 引导词预填依赖，不得为空
        assert entry["sort"] == 1

    def test_dev_panel_sections_and_badges(self, client, admin_headers):
        data = _get_catalog(client, admin_headers)
        sections = data["dev_panel"]["sections"]
        assert [s["section"] for s in sections] == [1, 2, 3, 4]  # 029：+section 4 同步组（构建/资源/观测/同步）
        menus = _dev_menus(data)
        assert len(menus) == DEV_MENU_COUNT
        badges = {m["code"]: m["badge"] for m in menus}
        # count:agents 已注册 → 已发布智能体数（迭代 6 / 006 种子：+收料跟踪助手，1 → 2；
        # 迭代 8 / 008 种子：+采购订单进度跟踪，2 → 3）；与 stats.agents 恒一致，
        # ≥ 3 容忍运行期发布漂移（test_stats 同口径）
        assert badges["dev-agents"] >= 3
        assert badges["dev-agents"] == data["stats"]["agents"]
        assert badges["dev-skills"] is None  # count:skills 未注册 → null（前端隐藏）
        assert badges["dev-new-chat"] is None  # 无 badge_source → null
        # 迭代 6 / 006 种子（P1 R6-14）：badge_source=count:task_failed_recent，
        # resolver 已注册（T02）——admin 名下 24h 失败/超时 run 计数，0 → null 隐藏。
        # 共享库现场采集任务可能因限流互挤产生失败 run（非本套件产物），按同一契约
        # 对账而非钉死 null。
        failed_runs = int(scalar(
            "SELECT COUNT(*) FROM dbo.task_run r "
            "JOIN dbo.job_task t ON t.id = r.job_task_id "
            "JOIN dbo.sys_user u ON u.id = t.owner_user_id "
            "WHERE u.username = N'admin' AND r.status IN (N'error', N'timeout') "
            "AND r.started_at >= DATEADD(hour, -24, SYSUTCDATETIME())"
        ))
        assert badges["dev-cron"] == (failed_runs if failed_runs > 0 else None)
        # 迭代 7 / 007 种子：dev-kb badge_source=count:kb_doc_failed_recent（T02 已注册），
        # 当前全库 failed 文档计数=0 → null（0→null 前端隐藏，附录 D 复核点①无时间窗口）
        assert badges["dev-kb"] is None

    def test_sys_panel_and_quick_actions(self, client, admin_headers):
        data = _get_catalog(client, admin_headers)
        sys_menus = data["sys_panel"]["menus"]
        assert len(sys_menus) == SYS_MENU_COUNT
        assert {m["code"] for m in sys_menus} == {
            "sys-users",
            "sys-roles",
            "sys-orgs",
            "sys-security",
            "sys-config",  # 迭代 10 / 009 种子：+sys-config「系统设置」（D10-23）
            "sys-catalog",  # 039 种子：+sys-catalog「分类管理」（catalog:manage 闸，sort=6）
            "sys-i18n",  # 042 种子：+sys-i18n「多语言管理」（i18n:manage 闸，sort=7）
        }
        quick_actions = data["quick_actions"]
        assert len(quick_actions) == QUICK_ACTION_COUNT
        for action in quick_actions:
            assert action["action"]["type"] == "fill_input"
            assert action["action"]["text"]

    def test_stats(self, client, admin_headers):
        data = _get_catalog(client, admin_headers)
        # 迭代 6 / 006 种子：+收料跟踪助手 published（1 → 2）；
        # 迭代 8 / 008 种子：+采购订单进度跟踪 published（2 → 3）。
        # ≥ 3：运行期经智能体管理页发布的智能体合法漂移（同权限点计数放宽先例，
        # proc-dash-agent 2026-09-08 运行期发布实证 4）
        assert data["stats"]["agents"] >= 3
        assert data["stats"]["skills"] is None


class TestDemoCatalog:
    """验收 2：demo（r_user，仅 menu:app + agent:chat）目录差异。"""

    def test_dev_and_sys_panels_empty(self, client, demo_headers):
        data = _get_catalog(client, demo_headers)
        # 2026-10-03 口径：业务用户只持企业应用态权限——command:confirm 收归
        # r_admin（009 种子③同步收回），dev-commands 菜单对该点 fail-closed
        # → demo 的 dev 面板零菜单；无 menu:dev / menu:sys，sys 面板也不可见
        demo_dev_menus = _dev_menus(data)
        assert [m["code"] for m in demo_dev_menus] == []
        assert data["sys_panel"]["menus"] == []  # 无 menu:sys

    def test_app_panel_same_as_admin(self, client, admin_headers, demo_headers):
        admin_data = _get_catalog(client, admin_headers)
        demo_data = _get_catalog(client, demo_headers)
        # 通用智能体 visibility=all，双方面板一致（含分类顺序与条目内容）
        assert demo_data["app_panel"] == admin_data["app_panel"]
        assert demo_data["quick_actions"] == admin_data["quick_actions"]
        assert demo_data["stats"] == admin_data["stats"]

    def test_demo_user_card(self, client, demo_headers):
        data = _get_catalog(client, demo_headers)
        assert data["user"]["name"] == "演示用户"
        assert data["user"]["role_label"] == "业务用户"
        assert data["user"]["avatar_text"] == "演"


class TestVisibilityModes:
    """验收 3：visibility_json 三模式，改库即生效（无需重启）。"""

    def test_roles_mode_hides_entry_from_demo(self, client, admin_headers, demo_headers):
        _update_db(
            "UPDATE dbo.app_entry SET visibility_json = :vis "
            "WHERE tenant_id = 1 AND agent_code = :code",
            {"vis": '{"mode":"roles","role_codes":["r_admin"]}', "code": GENERAL_AGENT_CODE},
        )
        try:
            # demo 角色交集为空 → 条目消失（分类仍在，渲染空态）
            demo_data = _get_catalog(client, demo_headers)
            general = next(
                c for c in demo_data["app_panel"]["categories"] if c["code"] == GENERAL_CATEGORY_CODE
            )
            assert general["entries"] == []
            # admin 命中 r_admin → 仍可见
            admin_data = _get_catalog(client, admin_headers)
            general_admin = next(
                c
                for c in admin_data["app_panel"]["categories"]
                if c["code"] == GENERAL_CATEGORY_CODE
            )
            assert len(general_admin["entries"]) == 1
        finally:
            _update_db(
                "UPDATE dbo.app_entry SET visibility_json = :vis "
                "WHERE tenant_id = 1 AND agent_code = :code",
                {"vis": '{"mode":"all"}', "code": GENERAL_AGENT_CODE},
            )
        # 改回即恢复
        demo_data = _get_catalog(client, demo_headers)
        general = next(
            c for c in demo_data["app_panel"]["categories"] if c["code"] == GENERAL_CATEGORY_CODE
        )
        assert len(general["entries"]) == 1

    def test_all_except_mode_excludes_demo(self, client, admin_headers, demo_headers):
        _update_db(
            "UPDATE dbo.app_entry SET visibility_json = :vis "
            "WHERE tenant_id = 1 AND agent_code = :code",
            {
                "vis": '{"mode":"all_except","exclude_role_codes":["r_user"]}',
                "code": GENERAL_AGENT_CODE,
            },
        )
        try:
            demo_data = _get_catalog(client, demo_headers)
            general = next(
                c for c in demo_data["app_panel"]["categories"] if c["code"] == GENERAL_CATEGORY_CODE
            )
            assert general["entries"] == []  # demo 命中排除角色
            admin_data = _get_catalog(client, admin_headers)
            general_admin = next(
                c
                for c in admin_data["app_panel"]["categories"]
                if c["code"] == GENERAL_CATEGORY_CODE
            )
            assert len(general_admin["entries"]) == 1  # admin 未命中排除
        finally:
            _update_db(
                "UPDATE dbo.app_entry SET visibility_json = :vis "
                "WHERE tenant_id = 1 AND agent_code = :code",
                {"vis": '{"mode":"all"}', "code": GENERAL_AGENT_CODE},
            )
        demo_data = _get_catalog(client, demo_headers)
        general = next(
            c for c in demo_data["app_panel"]["categories"] if c["code"] == GENERAL_CATEGORY_CODE
        )
        assert len(general["entries"]) == 1


class TestAgentOffline:
    """验收 4：智能体下线 → 目录消失 + stats.agents=0，改回恢复。"""

    def test_agent_offline_hides_entry_and_zeroes_stats(self, client, admin_headers):
        # 基线先取（运行期发布智能体合法漂移，proc-dash-agent 实证；核心语义=下线 -1）
        stats_before = _get_catalog(client, admin_headers)["stats"]["agents"]
        _update_db(
            "UPDATE dbo.agent SET status = N'offline' "
            "WHERE tenant_id = 1 AND code = :code",
            {"code": GENERAL_AGENT_CODE},
        )
        try:
            data = _get_catalog(client, admin_headers)
            general = next(
                c for c in data["app_panel"]["categories"] if c["code"] == GENERAL_CATEGORY_CODE
            )
            assert general["entries"] == []  # 条目消失（分类空态仍在）
            # 角标统计 -1（基线含运行期漂移；语义=通用智能体下线后余数）
            assert data["stats"]["agents"] == stats_before - 1
            badges = {m["code"]: m["badge"] for m in _dev_menus(data)}
            assert badges["dev-agents"] == stats_before - 1
        finally:
            _update_db(
                "UPDATE dbo.agent SET status = N'published' "
                "WHERE tenant_id = 1 AND code = :code",
                {"code": GENERAL_AGENT_CODE},
            )
        # 改回即恢复
        data = _get_catalog(client, admin_headers)
        general = next(
            c for c in data["app_panel"]["categories"] if c["code"] == GENERAL_CATEGORY_CODE
        )
        assert len(general["entries"]) == 1
        # 恢复段同漂移口径：回到测试前基线（运行期可能已发布 proc-dash-agent 等演示智能体）
        assert data["stats"]["agents"] == stats_before


class TestEntryBindingRefs:
    """迭代 11：EntryOut additive 绑定字段（skills/webapp）——企业应用入口呈现数据面。

    临时造 skill/webapp 行 + general-agent 绑定（改库即生效，目录实时组装），
    finally 全量清理保证 check_seed 与后续用例零污染。
    """

    TEST_SKILL_CODE = "cat-test-skill"

    @staticmethod
    def _general_entry(data: dict) -> dict:
        general = next(
            c for c in data["app_panel"]["categories"] if c["code"] == GENERAL_CATEGORY_CODE
        )
        assert len(general["entries"]) == 1
        return general["entries"][0]

    def _make_fixtures(self) -> Dict[int, int]:
        """插临时 skill/webapp 行 + general-agent 绑定，返回 {skill_id, webapp_id}。"""
        db = SessionLocal()
        try:
            agent_id = db.execute(
                text("SELECT id FROM dbo.agent WHERE tenant_id = 1 AND code = :code"),
                {"code": GENERAL_AGENT_CODE},
            ).scalar_one()
            db.execute(
                text(
                    "INSERT INTO dbo.skill (tenant_id, code, name, version, description, "
                    "source, install_path, has_scripts, status, created_at, updated_at) "
                    "VALUES (1, :code, N'目录呈现测试技能', N'1.0.0', N'目录绑定呈现冒烟', "
                    "N'upload', N'skills/cat-test-skill', 0, N'enabled', SYSUTCDATETIME(), SYSUTCDATETIME())"
                ),
                {"code": self.TEST_SKILL_CODE},
            )
            skill_id = db.execute(
                text("SELECT id FROM dbo.skill WHERE tenant_id = 1 AND code = :code"),
                {"code": self.TEST_SKILL_CODE},
            ).scalar_one()
            db.execute(
                text(
                    "INSERT INTO dbo.webapp (tenant_id, title, description, source_agent_code, "
                    "source_artifact_id, html, created_by, created_at, updated_at) "
                    "VALUES (1, N'目录呈现测试看板', NULL, N'general-agent', NULL, N'<html></html>', "
                    "1, SYSUTCDATETIME(), SYSUTCDATETIME())"
                )
            )
            webapp_id = db.execute(
                text("SELECT MAX(id) FROM dbo.webapp WHERE tenant_id = 1")
            ).scalar_one()
            db.execute(
                text(
                    "INSERT INTO dbo.agent_skill_binding (tenant_id, agent_id, skill_id, created_by) "
                    "VALUES (1, :aid, :sid, 1)"
                ),
                {"aid": agent_id, "sid": skill_id},
            )
            db.execute(
                text(
                    "INSERT INTO dbo.agent_webapp_binding (tenant_id, agent_id, webapp_id, created_by) "
                    "VALUES (1, :aid, :wid, 1)"
                ),
                {"aid": agent_id, "wid": webapp_id},
            )
            db.commit()
            return {"agent_id": agent_id, "skill_id": skill_id, "webapp_id": webapp_id}
        finally:
            db.close()

    def _cleanup(self, ids: Dict[int, int]) -> None:
        db = SessionLocal()
        try:
            db.execute(
                text("DELETE FROM dbo.agent_skill_binding WHERE skill_id = :sid"),
                {"sid": ids["skill_id"]},
            )
            db.execute(
                text("DELETE FROM dbo.agent_webapp_binding WHERE webapp_id = :wid"),
                {"wid": ids["webapp_id"]},
            )
            db.execute(
                text("DELETE FROM dbo.skill WHERE id = :sid"), {"sid": ids["skill_id"]}
            )
            db.execute(
                text("DELETE FROM dbo.webapp WHERE id = :wid"), {"wid": ids["webapp_id"]}
            )
            db.commit()
        finally:
            db.close()

    def test_entry_additive_shape(self, client, admin_headers):
        data = _get_catalog(client, admin_headers)
        entries = [e for c in data["app_panel"]["categories"] for e in c["entries"]]
        assert entries, "种子库应至少有一个上架条目"
        for entry in entries:
            assert isinstance(entry["skills"], list)
            for s in entry["skills"]:
                assert set(s.keys()) == {"code", "name", "description"}
            assert entry["webapp"] is None or set(entry["webapp"].keys()) == {"id", "title"}

    def test_skill_binding_surfaced_and_disabled_filtered(self, client, admin_headers):
        ids = self._make_fixtures()
        try:
            entry = self._general_entry(_get_catalog(client, admin_headers))
            rows = [s for s in entry["skills"] if s["code"] == self.TEST_SKILL_CODE]
            assert len(rows) == 1
            assert rows[0]["name"] == "目录呈现测试技能"
            assert rows[0]["description"] == "目录绑定呈现冒烟"
            # 禁用技能不下发（对话侧 resolve_skill_set 同口径：disabled 不可用）
            _update_db(
                "UPDATE dbo.skill SET status = N'disabled' WHERE id = :sid",
                {"sid": ids["skill_id"]},
            )
            entry = self._general_entry(_get_catalog(client, admin_headers))
            assert self.TEST_SKILL_CODE not in [s["code"] for s in entry["skills"]]
        finally:
            self._cleanup(ids)

    def test_webapp_binding_surfaced(self, client, admin_headers):
        ids = self._make_fixtures()
        try:
            entry = self._general_entry(_get_catalog(client, admin_headers))
            # 绑定序首个下发：id 必属该 agent 绑定集合，title 与库内一致
            assert entry["webapp"] is not None
            webapp = entry["webapp"]
            bound_ids = set(
                SessionLocal()
                .execute(
                    text(
                        "SELECT webapp_id FROM dbo.agent_webapp_binding "
                        "WHERE agent_id = :aid"
                    ),
                    {"aid": ids["agent_id"]},
                )
                .scalars()
            )
            assert webapp["id"] in bound_ids
            db = SessionLocal()
            try:
                title = db.execute(
                    text("SELECT title FROM dbo.webapp WHERE id = :wid"),
                    {"wid": webapp["id"]},
                ).scalar_one()
            finally:
                db.close()
            assert webapp["title"] == title
        finally:
            self._cleanup(ids)


class TestCatalogAuthAndPerformance:
    """认证边界 + 验收 5：P95 ≤ 300ms。"""

    def test_no_token_40102(self, client):
        resp = client.get("/api/v1/app-catalog")
        assert resp.status_code == 401
        assert resp.json()["code"] == 40102

    def test_p95_under_300ms(self, client, admin_headers):
        samples: List[float] = []
        for _ in range(20):
            start = time.perf_counter()
            resp = client.get("/api/v1/app-catalog", headers=admin_headers)
            assert resp.status_code == 200
            samples.append(time.perf_counter() - start)
        samples.sort()
        p95 = samples[int(len(samples) * 0.95) - 1]
        assert p95 <= 0.3, f"P95={p95 * 1000:.1f}ms 超过 300ms 阈值"
