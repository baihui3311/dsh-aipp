// 迁移机制 E2E：全场景走临时目录（M10_PUBLISHER_HOME / M10_SCHEMA_DIR 隔离）
const MOD = 'file:///D:/M10-Publisher/server/'
const REAL_SCHEMA = 'D:/M10-Publisher/server/schema'
const fs = await import('node:fs')
const path = await import('node:path')
const T = fs.mkdtempSync(path.join(process.env.TEMP || '/tmp', 'm10mig-'))
const mode = process.argv[2]

const cpSchema = (dir) => { fs.cpSync(REAL_SCHEMA, dir, { recursive: true }); return dir }
const idx = () => import(MOD + 'index.js')
const mig = () => import(MOD + 'migrations.js')
const info = () => globalThis.__M10_SCHEMA_INFO
const row = (db, sql, p = []) => db.prepare(sql).all(...p)
const assert = (cond, name) => { if (!cond) { console.error('FAIL ' + name); process.exit(1) } console.log('PASS ' + name) }

if (mode === 'fresh') {
  process.env.M10_PUBLISHER_HOME = path.join(T, 'home')
  process.env.M10_SCHEMA_DIR = cpSchema(path.join(T, 'schema'))
  const { bootstrapDb } = await idx()
  const db = bootstrapDb()
  assert(info().home === path.join(T, 'home'), 'fresh home = env dir')
  assert(info().applied === info().total && info().total >= 74, 'fresh applies all schema (' + info().total + ')')
  assert(row(db, "SELECT name FROM sqlite_master WHERE type='table'").length > 20, 'fresh has tables')
  assert(row(db, 'SELECT 1 FROM sys_permission LIMIT 1').length === 1, 'fresh seeds applied')
  const m = row(db, 'SELECT COUNT(*) n FROM schema_migrations')[0].n
  assert(m === info().total, 'migrations recorded ' + m)
  console.log('OK fresh')
} else if (mode === 'reboot') {
  process.env.M10_PUBLISHER_HOME = path.join(T, 'home')
  process.env.M10_SCHEMA_DIR = cpSchema(path.join(T, 'schema'))
  const { bootstrapDb } = await idx()
  bootstrapDb()
  const db = bootstrapDb()
  assert(info().applied === 0 && info().skipped === info().total, 'reboot skips all (applied=' + info().applied + ')')
  db.exec("INSERT INTO app_entry (id, tenant_id, category_id, agent_code) VALUES (9001, 1, 1, 'mig-test-agent')")
  const db2 = bootstrapDb()
  assert(info().applied === 0, 'third boot still zero-applied')
  const kept = row(db2, "SELECT agent_code FROM app_entry WHERE id=9001")
  assert(kept.length === 1 && kept[0].agent_code === 'mig-test-agent', 'user data survives reboots')
  console.log('OK reboot')
} else if (mode === 'patch') {
  process.env.M10_PUBLISHER_HOME = path.join(T, 'home')
  const schemaDir = cpSchema(path.join(T, 'schema'))
  process.env.M10_SCHEMA_DIR = schemaDir
  const { bootstrapDb } = await idx()
  bootstrapDb()
  fs.writeFileSync(path.join(schemaDir, '900_report_patch.sql'),
    "CREATE TABLE IF NOT EXISTS mig_patch_t (id INTEGER PRIMARY KEY, tag TEXT);\nINSERT INTO mig_patch_t (id, tag) SELECT 1, 'v0.1.33' WHERE NOT EXISTS (SELECT 1 FROM mig_patch_t);\n")
  const db = bootstrapDb()
  assert(info().applied === 1 && info().skipped === info().total - 1, 'upgrade applies ONLY the new patch (applied=' + info().applied + ')')
  assert(row(db, 'SELECT tag FROM mig_patch_t').length === 1, 'patch table created by incremental upgrade')
  assert(row(db, 'SELECT 1 FROM sys_permission LIMIT 1').length === 1, 'existing data intact after patch')
  fs.writeFileSync(path.join(schemaDir, '900_report_patch.sql'),
    "CREATE TABLE IF NOT EXISTS mig_patch_t (id INTEGER PRIMARY KEY, tag TEXT);\nINSERT INTO mig_patch_t (id, tag) SELECT 1, 'v0.1.33' WHERE NOT EXISTS (SELECT 1 FROM mig_patch_t);\nINSERT INTO mig_patch_t (id, tag) SELECT 2, 'edited' WHERE NOT EXISTS (SELECT 1 FROM mig_patch_t WHERE id = 2);\n")
  const db2 = bootstrapDb()
  assert(info().applied === 1, 'edited patch re-runs by hash change')
  assert(row(db2, 'SELECT tag FROM mig_patch_t WHERE id=2').length === 1, 'edited patch effect applied')
  console.log('OK patch')
} else if (mode === 'legacy') {
  process.env.M10_PUBLISHER_HOME = path.join(T, 'home')
  const schemaDir = cpSchema(path.join(T, 'schema'))
  process.env.M10_SCHEMA_DIR = schemaDir
  fs.mkdirSync(path.join(T, 'home', 'data'), { recursive: true })
  const { openDb } = await import(MOD + 'sqlite.js')
  const old = openDb(path.join(T, 'home', 'data', 'm10agent.db'))
  // 假老库只放一个标记表（真实老库的表形与本系统一致，此处不可用同名表遮蔽真 DDL）
  old.exec('CREATE TABLE zz_legacy_marker (id INTEGER PRIMARY KEY, note TEXT)')
  old.exec("INSERT INTO zz_legacy_marker (id, note) VALUES (1, '老库数据')")
  old.close()
  const { bootstrapDb } = await idx()
  const db = bootstrapDb()
  assert(info().baselined === true, 'legacy db baselined')
  const failed = globalThis.__M10_SCHEMA_FAILED || []
  assert(failed.length === 0, 'baseline replay clean (failed=' + failed.length + ')')
  const kept = row(db, 'SELECT note FROM zz_legacy_marker WHERE id=1')
  assert(kept.length === 1 && kept[0].note === '老库数据', 'legacy user row survives baseline')
  assert(row(db, 'SELECT COUNT(*) n FROM schema_migrations')[0].n === info().total, 'baseline records all files')
  console.log('OK legacy')
} else if (mode === 'sibling') {
  const m = await mig()
  const pnpm = path.join(T, 'profiles', 'p1', 'node_modules', '.pnpm')
  const mk = (v, withDb) => {
    const dir = path.join(pnpm, 'dsh-plugin-aipp@' + v, 'node_modules', 'dsh-plugin-aipp')
    fs.mkdirSync(dir, { recursive: true })
    if (withDb) {
      fs.mkdirSync(path.join(dir, 'data'), { recursive: true })
      fs.writeFileSync(path.join(dir, 'data', 'm10agent.db'), 'sqlite')
      fs.writeFileSync(path.join(dir, 'data', 'm10warehouse.db'), 'wh')
    }
    return dir
  }
  mk('0.1.29', false); mk('0.1.30', true); mk('0.1.31', true); mk('0.1.32', false)
  const cur = mk('0.1.33', false)
  const sib = m.findPnpmSiblingHome(cur)
  assert(sib && sib.endsWith('dsh-plugin-aipp@0.1.31\\node_modules\\dsh-plugin-aipp'), 'sibling rescue picks newest db-bearing version (' + sib + ')')
  const stable = path.join(T, 'stable')
  m.adoptIntoStable(sib, stable)
  assert(m.hasDb(stable), 'adopt copies data dir into stable home')
  assert(fs.existsSync(path.join(stable, 'data', 'm10warehouse.db')), 'adopt copies warehouse too')
  assert(!m.hasDb(cur), 'current dir untouched')
  console.log('OK sibling')
} else {
  console.error('unknown mode'); process.exit(1)
}
