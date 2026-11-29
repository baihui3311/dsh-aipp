// 迭代 8 / T05 · A1 demo/admin 双端截图留证（一次性脚本，证据落 logs/iter8_t05_shots/）
// 用 Edge（channel: msedge）驱动 5173 vite dev（/api 代理 8100 real 模式）。
// 截图：①demo 登录后应用面板（po-tracking-agent 可见）②demo 对话进度卡片
//       ③admin 管理面应用列表（po-tracking-agent published）
const path = require('path');
const fs = require('fs');
const { chromium } = require('C:/Users/Administrator/.workbuddy/binaries/node/versions/22.12.0/node_modules/@playwright/cli/node_modules/playwright-core');

const BASE = 'http://127.0.0.1:5173';
const OUT = path.resolve(__dirname, '..', 'logs', 'iter8_t05_shots');
fs.mkdirSync(OUT, { recursive: true });

async function login(page, user, pwd) {
  await page.goto(BASE + '/login', { waitUntil: 'networkidle' });
  await page.fill('input[placeholder*="账号"], input[name="username"], input[type="text"]', user);
  await page.fill('input[type="password"]', pwd);
  await page.click('button:has-text("登")');
  await page.waitForURL(/chat|apps|admin/, { timeout: 15000 }).catch(() => {});
  await page.waitForTimeout(1500);
}

(async () => {
  const browser = await chromium.launch({ channel: 'msedge', headless: true });
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const page = await ctx.newPage();
  const results = [];

  // ---- ① demo 面板（应用目录可见 po-tracking-agent）----
  await login(page, 'demo', 'Demo@123');
  await page.goto(BASE + '/apps', { waitUntil: 'networkidle' }).catch(() => {});
  await page.waitForTimeout(2000);
  const panelText = await page.textContent('body');
  results.push(['demo_panel_has_agent', panelText.includes('采购订单进度跟踪')]);
  await page.screenshot({ path: path.join(OUT, 'a1_demo_panel.png'), fullPage: true });

  // ---- ② demo 对话：选择智能体 → 单号问 → 进度卡片 ----
  await page.goto(BASE + '/chat', { waitUntil: 'networkidle' });
  await page.waitForTimeout(2000);
  // 选择智能体
  await page.click('text=选择智能体').catch(() => {});
  await page.waitForTimeout(1500);
  const agentItem = page.locator('text=采购订单进度跟踪').first();
  if (await agentItem.count()) {
    await agentItem.click().catch(() => {});
    await page.waitForTimeout(1500);
  }
  // 输入问句并点发送按钮
  const chip = page.locator('text=查询采购订单 CGDD000005 的进度').first();
  if (await chip.count()) {
    await chip.click();
    await page.waitForTimeout(1000);
  }
  const input = page.locator('textarea').first();
  await input.click();
  await input.fill('采购订单 CGDD000005 到哪一步了');
  await page.waitForTimeout(500);
  // 发送：优先右下角蓝色发送钮（输入框容器内最后一个 button）
  const box = input.locator('xpath=ancestor::*[self::div][last()]');
  let sent = false;
  try {
    const container = page.locator('div:has(> textarea)').last();
    await container.locator('button').last().click({ timeout: 3000 });
    sent = true;
  } catch (e) { /* fallthrough */ }
  if (!sent) await input.press('Enter');
  // 等待卡片四环节词出现（SSE 流式，最长 240s；判断依据=回复文本区出现四环节词）
  try {
    await page.waitForFunction(
      () => document.body.innerText.includes('收料') && document.body.innerText.includes('付款'),
      { timeout: 240000, polling: 2000 });
  } catch (e) { /* 截图留证现状 */ }
  // 再等流式收尾（发送钮恢复/不再变化）
  await page.waitForTimeout(25000);
  const chatText = await page.textContent('body');
  results.push(['demo_chat_card_4stages',
    ['收料', '入库', '开票', '付款'].every(k => chatText.includes(k))]);
  await page.screenshot({ path: path.join(OUT, 'a1_demo_chat_card.png'), fullPage: true });

  // ---- ③ admin 管理面 ----
  await ctx.clearCookies();
  await page.goto(BASE + '/login', { waitUntil: 'networkidle' });
  await login(page, 'admin', 'Admin@123');
  // admin 应用发布管理页
  await page.goto(BASE + '/admin/apps', { waitUntil: 'networkidle' }).catch(() => {});
  await page.waitForTimeout(2000);
  let adminText = await page.textContent('body');
  if (!adminText.includes('采购订单进度跟踪')) {
    // 尝试其他可能路径
    for (const p of ['/apps', '/admin', '/dev/apps']) {
      await page.goto(BASE + p, { waitUntil: 'networkidle' }).catch(() => {});
      await page.waitForTimeout(1500);
      adminText = await page.textContent('body');
      if (adminText.includes('采购订单进度跟踪')) break;
    }
  }
  results.push(['admin_panel_has_agent', adminText.includes('采购订单进度跟踪')]);
  await page.screenshot({ path: path.join(OUT, 'a1_admin_panel.png'), fullPage: true });

  await browser.close();
  console.log(JSON.stringify(results));
  const failed = results.filter(([, ok]) => !ok);
  process.exit(failed.length ? 1 : 0);
})().catch(e => { console.error(e); process.exit(2); });
