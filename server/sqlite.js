// node:sqlite 引擎封装（阶段 1，架构改造对齐 dsh-erp/dsh-mold）。
// 同一 m10agent.db（WAL）与 Python 双轨共存：busy_timeout 兜多进程写。
import { DatabaseSync } from 'node:sqlite'

export function openDb(dbPath) {
  const db = new DatabaseSync(dbPath)
  db.exec('PRAGMA journal_mode=WAL')
  db.exec('PRAGMA busy_timeout=5000')
  // 对齐 SQLAlchemy SQLite 口径：FK 约束默认关闭（node:sqlite 默认 ON，
  // 会让 audit_log.user_id 等宽松写入撞 FK——Python 侧从不校验）。
  db.exec('PRAGMA foreign_keys=OFF')
  return db
}

// Python iso_z 口径：UTC ISO 毫秒 + Z（"2026-12-10T10:22:27.135Z"）。
// 库内 DATETIME2(3)/DATETIME 存 naive UTC（SQLAlchemy utcnow 写入），按 UTC 解释。
export function isoZ(value) {
  if (value == null) return null
  const d = value instanceof Date ? value : new Date(String(value).replace(' ', 'T') + (/[Zz]|[+-]\d{2}:?\d{2}$/.test(String(value)) ? '' : 'Z'))
  return d.toISOString()
}

// Python iso_z(published_at).strftime("%m-%d") 口径（画廊 when）。
export function fmtMD(iso) {
  if (!iso) return ''
  return iso.slice(5, 10)
}

export function rowsOf(stmt, params = []) {
  return stmt.all(...params)
}
