/**
 * M10 Agent 桌面客户端主进程（CS 架构，千问办公式形态）。
 *
 * 形态：无边框一体窗口（2.1.67 起系统窗控整排移除，最小化/最大化/关闭由页面自绘）+ 注入式拖拽区
 * （自适应侧栏品牌行/各页顶栏/登录页顶部条，SPA 路由变更自动重算）、
 * 关窗最小化到托盘（托盘菜单退出）、记忆窗口大小位置、单实例。
 *
 * 职责：加载后端服务下发的 Web UI（与 BS 版同源，功能界面一模一样），
 * 提供首启/失联时的「连接服务器」设置窗。
 *
 * 配置解析顺序：exe 目录 config.json > %APPDATA%/M10 Agent/config.json；
 * 字段 { "serverUrl": "https://<host>[:<port>]" }。写盘优先 exe 目录，
 * 失败（Program Files 权限/portable 临时目录）落 userData。
 */
const { app, BrowserWindow, Tray, Menu, ipcMain, shell, dialog, session } = require('electron')
const fs = require('fs')
const path = require('path')
const httpMod = require('http')
const httpsMod = require('https')
const bridge = require('./bridge.cjs')

const APP_TITLE = 'M10 Agent'
const DEVTOOLS = process.env.M10_CLIENT_DEV === '1'

let mainWindow = null
let setupWindow = null
let tray = null
let serverUrl = null
let isQuitting = false

// ---------- 配置 ----------
function normalizeServerUrl(input) {
  let raw = String(input || '').trim()
  if (!raw) return null
  // 2.1.61 起部署只留 HTTPS：裸地址默认按 https 补前缀（http:// 显式输入仍可用，便于连 8100 直连口）
  if (!/^https?:\/\//i.test(raw)) raw = 'https://' + raw
  try {
    return new URL(raw).origin
  } catch {
    return null
  }
}

function readConfig() {
  for (const dir of [path.dirname(app.getPath('exe')), app.getPath('userData')]) {
    try {
      const file = path.join(dir, 'config.json')
      if (!fs.existsSync(file)) continue
      const raw = JSON.parse(fs.readFileSync(file, 'utf8'))
      const url = normalizeServerUrl(raw && raw.serverUrl)
      if (url) return url
    } catch {
      /* 单个配置文件损坏继续找下一处 */
    }
  }
  return null
}

function writeConfig(url) {
  const payload = JSON.stringify({ serverUrl: url }, null, 2) + '\n'
  for (const dir of [path.dirname(app.getPath('exe')), app.getPath('userData')]) {
    try {
      fs.writeFileSync(path.join(dir, 'config.json'), payload, 'utf8')
      return dir
    } catch {
      /* 不可写继续落 userData */
    }
  }
  return null
}

/** /health 探测：https 走 http(s) 模块并容忍自签名证书（rejectUnauthorized=false） */
function fetchHealth(url) {
  return new Promise((resolve, reject) => {
    try {
      const u = new URL(url + '/health')
      const mod = u.protocol === 'https:' ? httpsMod : httpMod
      const req = mod.request(
        u,
        { method: 'GET', rejectUnauthorized: false },
        (res) => {
          let data = ''
          res.on('data', (c) => {
            data += c
            if (data.length > 65536) req.destroy()
          })
          res.on('end', () => resolve({ status: res.statusCode, body: data }))
        },
      )
      req.setTimeout(4000, () => req.destroy(new Error('timeout')))
      req.on('error', reject)
      req.end()
    } catch (e) {
      reject(e)
    }
  })
}

async function probe(url) {
  try {
    const res = await fetchHealth(url)
    if (res.status < 200 || res.status >= 300) {
      return { ok: false, msg: '服务返回 HTTP ' + res.status + '，请确认地址指向 M10 Agent 后端' }
    }
    let body = null
    try {
      body = JSON.parse(res.body)
    } catch {
      /* 非 JSON 在下方判定 */
    }
    if (!body || typeof body.status !== 'string') {
      return { ok: false, msg: '响应不是 M10 Agent 服务' }
    }
    return { ok: true, degraded: body.status !== 'ok', msg: body.status }
  } catch {
    return { ok: false, msg: '无法连接服务器，请检查地址、端口与网络' }
  }
}

// ---------- 文件代理桥诊断日志（2.1.64，现场定位「连上即断」用） ----------
// 落 userData/m10-bridge.log，超 512KB 截半保留近期；写失败静默（不反噬主流程）
function bridgeLogFile() {
  return path.join(app.getPath('userData'), 'm10-bridge.log')
}

function bridgeDiagLine(line) {
  try {
    const f = bridgeLogFile()
    try {
      if (fs.existsSync(f) && fs.statSync(f).size > 512 * 1024) {
        const tail = fs.readFileSync(f, 'utf8').slice(-256 * 1024)
        fs.writeFileSync(f, tail, 'utf8')
      }
    } catch { /* 轮询失败不影响追加 */ }
    fs.appendFileSync(f, line + '\n', 'utf8')
  } catch {
    /* 忽略 */
  }
}

// ---------- 窗口位置记忆 ----------
function boundsFile() {
  return path.join(app.getPath('userData'), 'window-bounds.json')
}

function readBounds() {
  try {
    const raw = JSON.parse(fs.readFileSync(boundsFile(), 'utf8'))
    if (raw && Number.isFinite(raw.x) && Number.isFinite(raw.y) && Number.isFinite(raw.width) && raw.width >= 900) {
      return raw
    }
  } catch {
    /* 首次启动无文件 */
  }
  return null
}

let saveBoundsTimer = null
function scheduleSaveBounds(win) {
  clearTimeout(saveBoundsTimer)
  saveBoundsTimer = setTimeout(() => {
    try {
      if (!win || win.isDestroyed() || win.isMinimized()) return
      const data = win.isMaximized() ? { ...(readBounds() || {}), maximized: true } : { ...win.getBounds(), maximized: false }
      fs.writeFileSync(boundsFile(), JSON.stringify(data, null, 2), 'utf8')
    } catch {
      /* 记不住位置不致命 */
    }
  }, 400)
}

// ---------- 无边框拖拽区注入（千问式一体标题） ----------
// 原生窗控条曾是窗口管理器合成的不透明子窗（2.1.67 起已整体移除），拖拽区由 web 层 -webkit-app-region 承担，
// 所以深色主题 / 48px 顶栏必须由主进程去对齐它的底色、符号色与高度，不能写死白。
const INJECT_JS = `;(function(){
  if (window.__m10Titlebar) return
  window.__m10Titlebar = true
  var INTERACTIVE = 'button,input,textarea,select,a,label,[role="button"],[contenteditable="true"]'
  var marked = []
  function mark(el, region){
    if (el.style.webkitAppRegion !== region) el.style.webkitAppRegion = region
    if (marked.indexOf(el) === -1) marked.push(el)
  }
  function clear(){
    for (var i = 0; i < marked.length; i++){
      var el = marked[i]
      if (el.isConnected && el.style.webkitAppRegion) el.style.webkitAppRegion = ''
    }
    marked.length = 0
  }
  function inScrollable(el){
    for (var n = el.parentElement; n && n !== document.documentElement; n = n.parentElement){
      var o = getComputedStyle(n).overflowY
      if (o === 'auto' || o === 'scroll') return true
    }
    return false
  }
  function isStrip(el, top){
    var r = el.getBoundingClientRect()
    if (r.height < 30 || r.height > 78 || Math.abs(r.top - top) > 8 || r.width < 120) return false
    // 2.1.68：固定定位元素（抽屉/弹层/浮层）永不标注——它们浮在页面之上，
    // 标成 drag 会吞掉其内部按钮的点击（智能体抽屉顶栏实测中招）
    if (getComputedStyle(el).position === 'fixed') return false
    return true
  }
  function noDragDescendants(el){
    var list = el.querySelectorAll(INTERACTIVE)
    for (var i = 0; i < list.length; i++) mark(list[i], 'no-drag')
    list = el.querySelectorAll('[class*="cursor-pointer"]')
    for (var j = 0; j < list.length; j++) mark(list[j], 'no-drag')
  }
  function apply(){
    clear()
    var aside = document.querySelector('aside')
    var main = document.querySelector('main')
    var header = document.querySelector('header')
    // 2.1.65：应用页（有 header/main）里绝不能留全宽拖拽条——它盖在顶栏上会把
    // 顶部按钮的点击全部吞掉（中/EN 切换、侧栏折叠实测均失效）。仅在无 header 的
    // 裸页（登录/设置）才用条兜底拖拽。
    var stripEl = document.getElementById('m10-drag-strip')
    if (stripEl && (header || main)) { stripEl.remove(); stripEl = null }
    if (aside){
      var brand = aside.firstElementChild
      if (brand && isStrip(brand, aside.getBoundingClientRect().top) && !inScrollable(brand)){
        mark(brand, 'drag')
        noDragDescendants(brand)
      }
    }
    if (main){
      var top = main.getBoundingClientRect().top
      var claimed = []
      var all = main.querySelectorAll('*')
      for (var k = 0; k < all.length; k++){
        var el = all[k]
        if (!isStrip(el, top)) continue
        var covered = false
        for (var m = 0; m < claimed.length; m++){
          if (claimed[m].contains(el)) { covered = true; break }
        }
        if (covered || inScrollable(el)) continue
        claimed.push(el)
        mark(el, 'drag')
        noDragDescendants(el)
      }
    } else if (!header){
      var strip = document.getElementById('m10-drag-strip')
      if (!strip){
        strip = document.createElement('div')
        strip.id = 'm10-drag-strip'
        strip.style.cssText = 'position:fixed;top:0;left:0;right:0;height:36px;z-index:2147483000;-webkit-app-region:drag;'
        document.body.appendChild(strip)
      }
    }
  }
  var t = null
  var mo = new MutationObserver(function(){ clearTimeout(t); t = setTimeout(apply, 200) })
  mo.observe(document.documentElement, { childList: true, subtree: true })
  apply()
})()`

function injectTitlebar(win) {
  win.webContents
    .executeJavaScript(INJECT_JS, true)
    .then(() => console.log('[m10] 无边框拖拽区已注入'))
    .catch((e) => console.log('[m10] 拖拽区注入失败（不阻断）:', e.message))
}

// ---------- 主窗口 ----------
function createMainWindow() {
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.show()
    mainWindow.focus()
    return
  }
  const saved = readBounds()
  mainWindow = new BrowserWindow({
    width: saved?.width || 1360,
    height: saved?.height || 860,
    x: saved?.x,
    y: saved?.y,
    minWidth: 1080,
    minHeight: 680,
    title: APP_TITLE,
    show: false,
    backgroundColor: '#ffffff',
    frame: false,
    webPreferences: {
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      spellcheck: false,
      preload: path.join(__dirname, 'preload.cjs'),
    },
  })
  if (saved?.maximized) mainWindow.maximize()

  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    // 报告卡「新窗口打开」走 blob: URL（渲染进程生成，同源）——放行为带原生边框的子窗口
    if (/^blob:/i.test(url)) {
      return {
        action: 'allow',
        overrideBrowserWindowOptions: {
          autoHideMenuBar: true,
          backgroundColor: '#ffffff',
          minWidth: 480,
          minHeight: 360,
        },
      }
    }
    if (/^https?:/i.test(url)) shell.openExternal(url)
    return { action: 'deny' }
  })
  mainWindow.webContents.on('will-navigate', (event, url) => {
    if (serverUrl && !url.startsWith(serverUrl)) {
      event.preventDefault()
      if (/^https?:/i.test(url)) shell.openExternal(url)
    }
  })
  mainWindow.webContents.on('did-finish-load', () => {
    injectTitlebar(mainWindow)
  })
  mainWindow.webContents.on('did-fail-load', (_e, code, desc, url, isMainFrame) => {
    if (!isMainFrame || code === -3) return
    console.log('[m10] 主窗口加载失败 code=%s desc=%s url=%s，转服务器设置', code, desc, url)
    closeWindow(mainWindow)
    openSetupWindow()
  })
  if (DEVTOOLS) mainWindow.webContents.openDevTools({ mode: 'detach' })

  mainWindow.once('ready-to-show', () => {
    mainWindow.show()
    console.log('[m10] 主窗口已加载:', serverUrl)
  })
  mainWindow.on('resize', () => scheduleSaveBounds(mainWindow))
  mainWindow.on('move', () => scheduleSaveBounds(mainWindow))
  // 千问办公式关窗：最小化到托盘常驻，托盘菜单「退出」才真正退出
  mainWindow.on('close', (event) => {
    if (isQuitting) return
    event.preventDefault()
    mainWindow.hide()
    try {
      const bounds = readBounds() || {}
      if (!bounds.trayHinted) {
        tray?.displayBalloon?.({
          iconType: 'info',
          title: APP_TITLE,
          content: '已最小化到托盘，点击托盘图标可再次打开；右键托盘图标可退出。',
        })
        fs.writeFileSync(boundsFile(), JSON.stringify({ ...bounds, trayHinted: true }, null, 2), 'utf8')
      }
    } catch {
      /* 提示失败不致命 */
    }
  })
  const thisWin = mainWindow
  mainWindow.on('closed', () => {
    // 只清自己的引用：旧窗口迟到的 closed 事件不得把 mainWindow 置空——
    // 那会让 getToken 永久读空、桥被拆后再也建不起来（重复建窗场景实测可触发）
    if (mainWindow === thisWin) mainWindow = null
  })

  mainWindow.loadURL(serverUrl)
  // 2.1.55 方案A阶段1：登录后建立本地文件代理长连接（token 从同源 localStorage 读取）
  // 2.1.58 阶段2：注入写前确认弹窗回调（write_local_file 弹窗确认后落盘）
  // 2.1.64：注入桥诊断日志落盘（现场「连上即断」定位）
  bridge.startBridge(serverUrl, () => (
    mainWindow && !mainWindow.isDestroyed()
      ? mainWindow.webContents.executeJavaScript(
        '(localStorage.getItem("m10.access_token")||"")', true)
      : Promise.resolve('')
  ), requestWriteApproval, bridgeDiagLine)
}

// ---------- 写前确认弹窗（2.1.58 阶段2，bridge.cjs 经钩子回调） ----------
// 返回 'once' | 'session' | 'deny'；关窗/Esc 按 cancelId 落到拒绝，绝不落盘
async function requestWriteApproval(req) {
  if (!mainWindow || mainWindow.isDestroyed()) return 'deny'
  const list = (req && Array.isArray(req.files) ? req.files : [])
  const MAX_SHOW = 12
  const lines = list.slice(0, MAX_SHOW).map((f) => `• ${f.path}（${f.chars} 字符）`)
  if (list.length > MAX_SHOW) lines.push(`…共 ${list.length} 个文件`)
  const detail = [
    `写入根目录：${req?.root || '(未知)'}`,
    '',
    ...lines,
    '',
    req?.overwrite === false
      ? '同名文件不覆盖（已存在的将跳过）'
      : '同名文件将被覆盖',
  ].join('\n')
  const { response } = await dialog.showMessageBox(mainWindow, {
    type: 'warning',
    title: APP_TITLE,
    message: 'AI 助手请求写入本机文件',
    detail,
    buttons: ['允许本次', '本会话全部允许', '拒绝'],
    defaultId: 0,
    cancelId: 2,
    noLink: true,
  })
  return response === 0 ? 'once' : response === 1 ? 'session' : 'deny'
}

// ---------- 连接服务器设置窗 ----------
function openSetupWindow() {
  if (setupWindow && !setupWindow.isDestroyed()) {
    setupWindow.show()
    setupWindow.focus()
    return
  }
  setupWindow = new BrowserWindow({
    width: 480,
    height: 360,
    resizable: false,
    maximizable: false,
    title: APP_TITLE + ' - 连接服务器',
    show: false,
    backgroundColor: '#f5f5f7',
    frame: false,
    webPreferences: {
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      preload: path.join(__dirname, 'preload.cjs'),
    },
  })
  setupWindow.once('ready-to-show', () => setupWindow.show())
  setupWindow.on('closed', () => {
    setupWindow = null
  })
  setupWindow.loadFile(path.join(__dirname, 'setup.html'))
}

function closeWindow(win) {
  if (win && !win.isDestroyed()) win.close()
}

// ---------- 托盘 ----------
function createTray() {
  try {
    tray = new Tray(path.join(__dirname, '..', 'build', 'icon.png'))
    tray.setToolTip(APP_TITLE)
    tray.setContextMenu(
      Menu.buildFromTemplate([
        {
          label: '显示主窗口',
          click: () => (mainWindow ? (mainWindow.show(), mainWindow.focus()) : openSetupWindow()),
        },
        { label: '服务器设置…', click: () => openSetupWindow() },
        { type: 'separator' },
        {
          label: '退出',
          click: () => {
            isQuitting = true
            app.quit()
          },
        },
      ])
    )
    tray.on('click', () => (mainWindow ? (mainWindow.show(), mainWindow.focus()) : openSetupWindow()))
  } catch (e) {
    console.log('[m10] 托盘创建失败（不阻断）:', e.message)
  }
}

const gotLock = app.requestSingleInstanceLock()
if (!gotLock) {
  app.quit()
} else {
  app.on('second-instance', () => {
    if (mainWindow) {
      mainWindow.show()
      mainWindow.focus()
    } else {
      openSetupWindow()
    }
  })

  app.whenReady().then(async () => {
    Menu.setApplicationMenu(null)
    createTray()

    // 自签名证书容忍（2.1.61 HTTPS 部署）：仅当请求主机名与已配置服务器一致时接受证书；
    // 其余主机回传 Chromium 原校验结果，不放大放行面。
    // 注：app 的 certificate-error-event 对主框架导航实测不触发，必须用 session 级校验钩子。
    session.defaultSession.setCertificateVerifyProc((request, callback) => {
      let cfgHost = ''
      try {
        cfgHost = serverUrl ? new URL(serverUrl).hostname : ''
      } catch {
        /* 配置异常按原校验处理 */
      }
      if (cfgHost && String(request.hostname || '') === cfgHost) callback(0)
      else callback(request.errorCode)
    })

    serverUrl = readConfig()
    console.log(
      '[m10] 启动，配置服务器:', serverUrl || '(未配置)',
      '| exe=', app.getPath('exe'),
      '| userData=', app.getPath('userData')
    )
    if (serverUrl) {
      const r = await probe(serverUrl)
      if (r.ok) {
        if (r.degraded) console.log('[m10] 健康检查 degraded（下游异常），仍尝试进入')
        createMainWindow()
        return
      }
      console.log('[m10] 服务器不可达:', r.msg)
    }
    openSetupWindow()
  })

  app.on('before-quit', () => {
    isQuitting = true
    bridge.stopBridge()
  })

  app.on('window-all-closed', () => {
    app.quit()
  })
}

// ---------- 自绘窗控 IPC（2.1.67：系统 overlay 移除，最小化/最大化/关闭由页面绘制） ----------
ipcMain.on('win:minimize', (e) => {
  const win = BrowserWindow.fromWebContents(e.sender)
  if (win && !win.isDestroyed()) win.minimize()
})
ipcMain.on('win:maximizeToggle', (e) => {
  const win = BrowserWindow.fromWebContents(e.sender)
  if (win && !win.isDestroyed()) { win.isMaximized() ? win.unmaximize() : win.maximize() }
})
ipcMain.on('win:close', (e) => {
  const win = BrowserWindow.fromWebContents(e.sender)
  if (win && !win.isDestroyed()) win.close()
})

// ---------- 设置窗 IPC ----------
ipcMain.handle('setup:getCurrent', () => serverUrl)

ipcMain.handle('setup:connect', async (_e, input) => {
  const url = normalizeServerUrl(input)
  if (!url) return { ok: false, msg: '地址格式不正确，例如 192.168.1.10 或 https://192.168.1.10:8443' }
  const r = await probe(url)
  if (!r.ok) return { ok: false, msg: r.msg }
  const savedTo = writeConfig(url)
  console.log('[m10] 服务器已配置:', url, '→', savedTo || '(写盘失败，仅本次会话生效)')
  serverUrl = url
  createMainWindow()
  return { ok: true, msg: r.degraded ? '已连接（注意：服务状态 ' + r.msg + '）' : '已连接' }
})
