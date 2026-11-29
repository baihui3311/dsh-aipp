# -*- coding: utf-8 -*-
"""迭代 7 T06 前端真实联调（m10_api_mode=real 走 8100）UI 复验脚本。

对照 T05 mock 场景清单逐项在真实接口下复验（playwright + vite dev 5173 /api 代理 8100）：
  1. admin 登录 → /dev/kb 列表页（五/七列表格 + 无模型横幅=ready）
  2. 新建知识库抽屉建库 → 行出现
  3. 详情页上传 docx → 五态徽标状态流转（待处理/解析中→完成，5s 轮询真实生效）
  4. chunk 抽屉：等宽预览含源文件 marker
  5. 检索测试台：三列得分卡片 + 无 degraded 提示条
  6. 绑定面板：绑定 general-agent 成功
  7. 系统监控「知识库与嵌入」区块：嵌入模型 就绪
  8. demo 登录：侧栏无「知识库」菜单 + 直跳 /dev/kb 首接口 40301 统一面板
收尾：API 解绑+删库清零（清理不属 UI 验收面）。

运行环境：WorkBuddy 默认 python（playwright+httpx+python-docx）；
前置：后端 8100 在跑 + `cd web && NODE_OPTIONS= npm run dev`（VITE_API_MODE=real）。
截图证据落 docs/iter7-evidence/ui-real/。
"""
from __future__ import annotations

import re
import sys
import time
from pathlib import Path

import httpx
from playwright.sync_api import sync_playwright, expect

REPO_ROOT = Path(__file__).resolve().parent.parent
SHOT_DIR = REPO_ROOT / "docs" / "iter7-evidence" / "ui-real"
SHOT_DIR.mkdir(parents=True, exist_ok=True)

WEB = "http://localhost:5173"
API = "http://localhost:8100"
BASE_NAME = "前端联调库-ui-real"
MARKER = "REAL_UI_MARKER"
DOCX_PATH = SHOT_DIR / "ui_real_leave.docx"

PASSED: list[str] = []


def step(name: str) -> None:
    PASSED.append(name)
    print(f"[PASS] {name}", flush=True)


def make_docx() -> None:
    from docx import Document

    doc = Document()
    doc.add_heading("请假管理制度（前端联调版）", level=1)
    doc.add_paragraph(
        "请假审批实行分级授权：三天以内由部门负责人批准，超过三天由分管副总批准；"
        "年休假须提前一周申请。REAL_UI_MARKER")
    doc.add_paragraph(
        "请假期间工作交接须书面确认，紧急联系人保持电话畅通；"
        "销假当日向人事专员报备并归档考勤记录。")
    doc.save(str(DOCX_PATH))


def do_change_pwd(page, old_pwd: str, new_pwd: str) -> None:
    """强制改密页填表提交；落地后可能回登录页或直进主界面。"""
    page.get_by_placeholder("请输入旧密码").fill(old_pwd)
    page.get_by_placeholder("至少 8 位，含大小写字母与数字").fill(new_pwd)
    page.get_by_placeholder("请再次输入新密码").fill(new_pwd)
    page.locator('button:has-text("确认修改")').click()
    page.wait_for_timeout(2500)


def login(page, username: str, password: str, temp_password: str) -> str:
    """登录；若落强制改密页则现场改为 temp_password 再继续。返回实际生效密码。"""
    page.goto(WEB, wait_until="networkidle")
    page.get_by_placeholder("请输入账号").fill(username)
    page.get_by_placeholder("请输入密码").fill(password)
    page.locator('button:has-text("登 录")').click()
    page.wait_for_timeout(2500)
    if "change-password" in page.url:
        do_change_pwd(page, password, temp_password)
        if "login" in page.url:  # 改密后回登录页则用新密码重登
            page.get_by_placeholder("请输入账号").fill(username)
            page.get_by_placeholder("请输入密码").fill(temp_password)
            page.locator('button:has-text("登 录")').click()
            page.wait_for_timeout(2500)
        if "change-password" in page.url:
            raise AssertionError(f"{username} 强制改密未通过")
        return temp_password
    return password


def _req_with_retry(method: str, url: str, **kw) -> httpx.Response:
    """429 退避重试（场景高频请求后收尾调用必撞限流窗口，T06 复跑实证）。"""
    resp = httpx.Response(500)
    for attempt in range(4):
        resp = httpx.request(method, url, timeout=15.0, **kw)
        if resp.status_code != 429:
            return resp
        time.sleep(15 * (attempt + 1))
    return resp


def admin_token(password: str) -> str:
    resp = _req_with_retry("POST", f"{API}/api/v1/auth/login",
                           json={"username": "admin", "password": password})
    resp.raise_for_status()
    return resp.json()["data"]["access_token"]


def change_pwd_api(username: str, old_pwd: str, new_pwd: str) -> None:
    """改密（finally 复原路径，必达诉求）：登录遇 429/失败按退避重试，
    全程失败则抛可读错误——杜绝 data=None 裸 TypeError 导致种子密码未复原。
    （T06 复跑实证：8 场景高频请求后 finally 改密撞 42901 限流，demo 险些滞留临时密码）"""
    token: str | None = None
    last = ""
    for attempt in range(4):
        resp = httpx.post(f"{API}/api/v1/auth/login",
                          json={"username": username, "password": old_pwd}, timeout=15.0)
        body = resp.json()
        if resp.status_code == 200 and body.get("data"):
            token = body["data"]["access_token"]
            break
        last = f"login {username} -> http={resp.status_code} body={body}"
        time.sleep(15 * (attempt + 1))  # 限流窗口退避（42901/40101 均等待重试）
    if token is None:
        raise RuntimeError(f"改密复原失败（登录连续受阻）：{last}")
    resp = _req_with_retry("POST", f"{API}/api/v1/auth/change-password",
                           json={"old_password": old_pwd, "new_password": new_pwd},
                           headers={"Authorization": f"Bearer {token}"})
    if resp.status_code != 200:
        raise RuntimeError(f"改密复原失败（change-password）：http={resp.status_code} body={resp.text[:200]}")


def cleanup_base(admin_pwd: str = "Admin@123") -> None:
    """幂等清理：按名字找库 → 解绑全部 → 删库。DELETE 必核验状态（429 退避重试），
    未删除成功打 WARN——复跑实证：静默忽略 429 会留下残留库+孤儿绑定。"""
    token = admin_token(admin_pwd)
    h = {"Authorization": f"Bearer {token}"}
    resp = _req_with_retry("GET", f"{API}/api/v1/kb/bases",
                           params={"page": 1, "page_size": 100}, headers=h)
    for item in resp.json()["data"]["items"]:
        if item["name"] != BASE_NAME:
            continue
        bid = item["id"]
        binds = _req_with_retry("GET", f"{API}/api/v1/kb/bases/{bid}/bindings", headers=h)
        if binds.status_code == 200:
            for b in binds.json()["data"]["items"]:
                r = _req_with_retry("DELETE", f"{API}/api/v1/kb/bases/{bid}/bindings/{b['agent_code']}",
                                    headers=h)
                if r.status_code != 200:
                    print(f"[WARN] 解绑失败 base={bid} agent={b['agent_code']} http={r.status_code}", flush=True)
        r = _req_with_retry("DELETE", f"{API}/api/v1/kb/bases/{bid}", headers=h)
        if r.status_code == 200:
            print(f"[INFO] 清理遗留库 id={bid}", flush=True)
        else:
            print(f"[WARN] 删库失败 id={bid} http={r.status_code} body={r.text[:200]}", flush=True)


def main() -> int:
    make_docx()
    cleanup_base()  # 先手清遗留，保证「行出现」断言确定性
    # 种子账号 must_change_pwd=1：UI 强制改密页现场改临时密码，收尾改回种子口径
    actual_pwd = {"admin": "Admin@123", "demo": "Demo@123"}
    TEMP = {"admin": "Admin@124", "demo": "Demo@124x"}

    try:
        _run_ui(actual_pwd, TEMP)
    finally:
        # 改回种子密码口径（smoke/pytest 依赖 Admin@123 / Demo@123；失败也必须复原）
        for username, seed_pwd in (("admin", "Admin@123"), ("demo", "Demo@123")):
            if actual_pwd[username] != seed_pwd:
                change_pwd_api(username, actual_pwd[username], seed_pwd)
                print(f"[INFO] {username} 密码已改回种子口径", flush=True)
    print(f"\n前端真实联调 {len(PASSED)}/8 场景全 PASS；截图 {SHOT_DIR}")
    return 0


def _run_ui(actual_pwd: dict, TEMP: dict) -> None:
    with sync_playwright() as pw:
        # 本机既有 chromium-1234（wb-env playwright 1.62 默认 headless-shell 未装，
        # 显式指定全量 chrome.exe，headless 走 --headless=new）
        chrome_exe = (Path.home() / "AppData" / "Local" / "ms-playwright"
                      / "chromium-1234" / "chrome-win64" / "chrome.exe")
        browser = pw.chromium.launch(headless=True, executable_path=str(chrome_exe))
        ctx = browser.new_context(viewport={"width": 1440, "height": 900},
                                  locale="zh-CN")
        page = ctx.new_page()

        # ---- 1. admin 登录 → 知识库列表页 ----
        actual_pwd["admin"] = login(page, "admin", "Admin@123", TEMP["admin"])
        page.goto(f"{WEB}/dev/kb", wait_until="networkidle")
        expect(page.locator('div.text-title', has_text="知识库")).to_be_visible(
            timeout=15000)
        expect(page.locator('button:has-text("新建知识库")')).to_be_visible()
        # 模型 ready → 琥珀色横幅不显示（列表页 banner 数据来自 system/status knowledge 区块）
        assert page.locator('text=嵌入模型未就绪：向量检索降级中').count() == 0, \
            "模型 ready 时横幅不应显示"
        page.screenshot(path=str(SHOT_DIR / "01_list.png"), full_page=False)
        step("1 列表页（表格+新建按钮；模型 ready 无降级横幅）")

        # ---- 2. 新建知识库 ----
        page.locator('button:has-text("新建知识库")').click()
        drawer = page.locator("aside")
        expect(drawer.get_by_text("新建知识库").first).to_be_visible()
        drawer.locator('input[type="text"]').first.fill(BASE_NAME)
        drawer.locator("textarea").fill("T06 前端真实联调建库，用完即删")
        # 嵌入模型只读字段固定 bge-m3（契约 §7.2）
        assert drawer.locator('input[value="bge-m3"][disabled]').count() == 1
        drawer.locator('button:has-text("保存")').click()
        expect(page.locator(f'td:has-text("{BASE_NAME}")').first).to_be_visible(
            timeout=10000)
        page.screenshot(path=str(SHOT_DIR / "02_created.png"))
        step("2 新建抽屉建库（bge-m3 只读字段；行出现）")

        # ---- 3. 详情页上传 docx → 状态流转到完成 ----
        page.locator('tr', has_text=BASE_NAME).locator(
            'button:has-text("管理")').click()
        page.wait_for_url(re.compile(r".*/dev/kb/\d+$"), timeout=10000)
        expect(page.locator('text=拖拽文件到此处，或点击选择')).to_be_visible()
        page.locator('input[type="file"]').set_input_files(str(DOCX_PATH))
        # 上传 toast + 行出现（待处理/解析中 五态徽标其一）
        expect(page.locator('td:has-text("ui_real_leave.docx")')).to_be_visible(
            timeout=10000)
        badge = page.locator(
            'tr:has-text("ui_real_leave.docx") span.rounded-full')
        first_state = badge.inner_text()
        assert first_state in ("待处理", "解析中"), f"上传后徽标异常：{first_state}"
        page.screenshot(path=str(SHOT_DIR / "03_uploaded.png"))
        # 5s 轮询真实生效：等待 完成 徽标（CPU 嵌入秒级~分钟级，放宽 180s）
        expect(page.locator(
            'tr:has-text("ui_real_leave.docx") span:has-text("完成")')
        ).to_be_visible(timeout=180000)
        page.screenshot(path=str(SHOT_DIR / "04_doc_done.png"))
        step(f"3 上传状态流转（{first_state}→完成，页面 5s 轮询真实驱动）")

        # ---- 4. chunk 抽屉 ----
        page.locator('tr:has-text("ui_real_leave.docx")').locator(
            'button:has-text("查看分块")').click()
        drawer = page.locator("aside")
        expect(drawer.get_by_text(re.compile("分块预览 · ui_real_leave.docx"))
               ).to_be_visible(timeout=10000)
        expect(drawer.get_by_text(re.compile(MARKER)).first).to_be_visible(
            timeout=10000)
        page.screenshot(path=str(SHOT_DIR / "05_chunks.png"))
        step("4 chunk 抽屉（标题计数 + 等宽预览含源文件 marker）")
        page.locator("div.fixed.inset-0.z-40").click()  # 遮罩关闭

        # ---- 5. 检索测试台：三列得分 + 无 degraded ----
        page.locator('button:has-text("检索测试台")').click()
        page.get_by_placeholder("输入测试问题…").fill("请假需要谁来批准")
        page.locator('button:text-is("检索")').click()
        expect(page.get_by_text("融合分").first).to_be_visible(timeout=30000)
        expect(page.get_by_text("向量分").first).to_be_visible()
        expect(page.get_by_text("关键词分").first).to_be_visible()
        expect(page.get_by_text(re.compile(MARKER)).first).to_be_visible()
        assert page.locator('text=嵌入模型未就绪，当前仅关键词检索').count() == 0, \
            "非降级时不应出现 degraded 提示条"
        expect(page.get_by_text(re.compile(r"耗时 \d+ ms"))).to_be_visible()
        page.screenshot(path=str(SHOT_DIR / "06_search.png"))
        step("5 测试台三列得分卡片 + 耗时行 + 无 degraded 提示条")

        # ---- 6. 绑定面板：绑定 general-agent ----
        page.locator('button:has-text("绑定智能体")').click()
        page.locator('button:has-text("添加绑定")').click()
        page.locator('label:has-text("general-agent")').first.click()
        page.locator('button:has-text("确认绑定")').click()
        expect(page.locator('td:has-text("general-agent")')).to_be_visible(
            timeout=10000)
        page.screenshot(path=str(SHOT_DIR / "07_binding.png"))
        step("6 绑定面板（多选勾选→确认绑定→行出现）")

        # ---- 7. 系统监控「知识库与嵌入」区块 ----
        page.goto(f"{WEB}/dev/monitor", wait_until="networkidle")
        expect(page.get_by_text("知识库与嵌入")).to_be_visible(timeout=15000)
        expect(page.get_by_text("嵌入模型")).to_be_visible()
        expect(page.get_by_text("就绪").first).to_be_visible()
        page.screenshot(path=str(SHOT_DIR / "08_monitor.png"), full_page=True)
        step("7 监控区块（嵌入模型 就绪 + 各库明细）")

        # ---- 8. demo：菜单不可见 + 直跳 40301 统一面板 ----
        demo_ctx = browser.new_context(viewport={"width": 1440, "height": 900},
                                       locale="zh-CN")
        demo = demo_ctx.new_page()
        actual_pwd["demo"] = login(demo, "demo", "Demo@123", TEMP["demo"])
        demo.wait_for_timeout(1500)  # 等目录渲染
        # 侧栏（aside.w-sidebar）无 dev-kb 菜单；头部「知识库」占位 Tab 是迭代 1
        # 原型框架文本（HeaderTabs /knowledge 占位页，全用户可见），不属于菜单面
        sidebar = demo.locator('aside.flex.w-sidebar')
        assert sidebar.get_by_text('知识库', exact=True).count() == 0, \
            "demo 侧栏不应出现「知识库」菜单"
        demo.goto(f"{WEB}/dev/kb", wait_until="networkidle")
        expect(demo.get_by_text("当前账号无此管理权限，请联系管理员")
               ).to_be_visible(timeout=10000)
        demo.screenshot(path=str(SHOT_DIR / "09_demo_40301.png"))
        step("8 demo 零菜单 + 直跳 /dev/kb 首接口 40301 统一面板")

        demo_ctx.close()
        ctx.close()
        browser.close()

    cleanup_base(actual_pwd["admin"])


if __name__ == "__main__":
    sys.exit(main())
