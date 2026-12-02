#!/usr/bin/env node
/**
 * dsh-aipp MCP stdio launcher。
 *
 * 本插件是 M10 Publisher（AI 工作发布台）的 DSH 伴侣包：MCP 工具实际由
 * M10 Publisher 的 MCP stdio 服务器（app.mcp_stdio，14 个工具）提供，
 * 本 launcher 负责定位 Publisher 安装目录并拉起它（stdio 直通）。
 *
 * 探测顺序：
 *   1. 环境变量 M10_PUBLISHER_HOME（最高优先）
 *   2. launcher 相对位置（仓库根/backend，整仓 clone 用户）
 *   3. m10-publisher.home 配置文件（与本 launcher 同目录）
 *   4. 常见默认安装路径列表
 *
 * 找不到时向 stderr 输出中文引导并以非零码退出（不拖垮宿主）。
 */
import { existsSync, readFileSync } from 'node:fs';
import { spawn } from 'node:child_process';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import os from 'node:os';

const here = path.dirname(fileURLToPath(import.meta.url));
const TAG = '[dsh-aipp]';

function candidateList() {
  const list = [];
  const home = process.env.M10_PUBLISHER_HOME;
  // 特殊值 off：显式禁用自动探测（用于验证引导退出路径，或已知环境不想自动挂载）
  if (home && home.trim().toLowerCase() === 'off') return list;
  if (home && home.trim()) list.push({ src: 'env M10_PUBLISHER_HOME', dir: home.trim() });
  // 整仓 clone：launcher 在仓库根，Publisher home = 仓库根（含 .venv 与 backend/）
  list.push({ src: '相对路径（仓库根）', dir: here });
  const cfg = path.join(here, 'm10-publisher.home');
  if (existsSync(cfg)) {
    const v = readFileSync(cfg, 'utf8').trim();
    if (v) list.push({ src: 'm10-publisher.home', dir: v });
  }
  // 常见默认安装路径（盘符动态拼装，避免源代码出现具体盘符）
  const sep = path.sep;
  for (const drive of ['C', 'D', 'E', 'F', 'G']) {
    list.push({ src: '默认路径', dir: drive + ':' + sep + 'M10-Publisher' });
  }
  list.push({ src: '默认路径', dir: path.join(os.homedir(), 'M10-Publisher') });
  return list;
}

function isPublisherHome(dir) {
  if (!dir) return false;
  const pyWin = path.join(dir, '.venv', 'Scripts', 'python.exe');
  const pyPosix = path.join(dir, '.venv', 'bin', 'python');
  const appEntry = path.join(dir, 'backend', 'app', 'main.py');
  return existsSync(appEntry) && (existsSync(pyWin) || existsSync(pyPosix));
}

function pythonExe(home) {
  const pyWin = path.join(home, '.venv', 'Scripts', 'python.exe');
  if (existsSync(pyWin)) return pyWin;
  return path.join(home, '.venv', 'bin', 'python');
}

const found = candidateList().find((c) => isPublisherHome(c.dir));

if (!found) {
  console.error(TAG + ' 未找到 M10 Publisher 安装目录。');
  console.error(TAG + ' 本插件是 M10 Publisher（AI 工作发布台）的 DSH 伴侣包：');
  console.error(TAG + ' 14 个 MCP 工具实际由 M10 Publisher 提供，需要先安装 Publisher 后本插件才有可用功能。');
  console.error(TAG + ' 处理方式（任选其一）：');
  console.error(TAG + '   1. 按 https://github.com/baihui3311/dsh-aipp 的 README 完成前置安装');
  console.error(TAG + '      （克隆仓库后运行根目录 install.ps1，会创建 .venv 与 data/m10agent.db）；');
  console.error(TAG + '   2. 或设置环境变量 M10_PUBLISHER_HOME 指向 Publisher 安装目录');
  console.error(TAG + '      （目录内需有 .venv 与 backend\\app\\main.py）。');
  console.error(TAG + ' 本次探测过的位置：');
  for (const c of candidateList()) console.error(TAG + '   - ' + c.src + ' => ' + c.dir);
  process.exit(1);
}

const home = path.resolve(found.dir);
const pyExe = pythonExe(home);
const backendDir = path.join(home, 'backend');

// A4 空库自检：data/m10agent.db 缺失或 0 张表 → stderr 中文引导（不阻断宿主）
const dbFile = path.join(home, 'data', 'm10agent.db');
if (!existsSync(dbFile)) {
  console.error(TAG + ' ⚠ Publisher 数据库尚未初始化（data/m10agent.db 不存在）：');
  console.error(TAG + '   请先运行 ' + home + '\\scripts\\init_db.py（或重跑 install.ps1）。工具调用在初始化前将报错。');
} else {
  const probe = spawn(pyExe, ['-c', "import sqlite3;print(len(sqlite3.connect(r'" + dbFile + "').execute('select name from sqlite_master').fetchall()))"], {
    cwd: backendDir,
    stdio: ['ignore', 'pipe', 'ignore'],
    timeout: 5000,
  });
  probe.on('error', () => { /* probe failure is ignored */ });
  probe.stdout.on('data', (chunk) => {
    const tables = parseInt(String(chunk).trim(), 10);
    if (!Number.isNaN(tables) && tables === 0) {
      console.error(TAG + ' ⚠ Publisher 数据库尚未初始化（0 张表）：');
      console.error(TAG + '   请先运行 scripts\\init_db.py。工具调用在初始化前将报错。');
    }
  });
}

console.error(TAG + ' M10 Publisher：' + home);
console.error(TAG + ' 拉起 MCP stdio 服务器（14 工具）…');

const child = spawn(pyExe, ['-X', 'utf8', '-m', 'app.mcp_stdio'], {
  cwd: backendDir,
  stdio: 'inherit',
  env: {
    ...process.env,
    APP_DB_KIND: 'sqlite',
    APP_DB_PATH: path.join(home, 'data', 'm10agent.db'),
    M10_EXPORTS_DIR: path.join(home, 'work', 'exports'),
    M10_ALLOW_DEV_JWT_SECRET: process.env.M10_ALLOW_DEV_JWT_SECRET || '1',
    PYTHONIOENCODING: 'utf-8',
  },
});

child.on('error', (err) => {
  console.error(TAG + ' MCP server 启动失败：' + (err && err.message ? err.message : String(err)));
  process.exit(1);
});
child.on('exit', (code, signal) => {
  process.exit(code ?? (signal ? 1 : 0));
});
