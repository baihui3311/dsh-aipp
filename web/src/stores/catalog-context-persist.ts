/**
 * 面板模式的标签页级持久化（2026-09-09 刷新回现场·三）：sessionStorage（关标签即清）。
 * 刷新=登录落地态（2026-09-09 拍板统一语义）：右侧主区一律回 /chat 品牌默认页，持久化
 * 只保留面板模式——侧栏菜单/三 Tab 回归；应用条目与会话均不自动恢复（最近任务可再点开）。
 * 写入点=catalog.setMode/reset，恢复点=fetchCatalog 完成后（带 dev 权限守卫）。
 */

const MODE_KEY = 'm10.catalog.mode'

export type PanelModePersisted = 'app' | 'dev'

/** null = 清除（登出防串号） */
export function persistPanelMode(mode: PanelModePersisted | null): void {
  try {
    if (mode === null) sessionStorage.removeItem(MODE_KEY)
    else sessionStorage.setItem(MODE_KEY, mode)
  } catch {
    /* noop */
  }
}

export function readPersistedPanelMode(): PanelModePersisted | null {
  try {
    const v = sessionStorage.getItem(MODE_KEY)
    return v === 'app' || v === 'dev' ? v : null
  } catch {
    return null
  }
}
