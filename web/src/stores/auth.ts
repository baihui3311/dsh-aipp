/** 登录态 store：用户档案、权限点集合、login / logout / restore 动作 */
import { defineStore } from 'pinia'
import * as authApi from '../api/auth'
import { tokenStore } from '../api/http'
import type { UserProfile } from '../types'

interface AuthState {
  /** 当前登录用户（null = 未登录） */
  user: UserProfile | null
  /** 启动时是否已完成登录态恢复（GET /auth/me） */
  restored: boolean
}

export const useAuthStore = defineStore('auth', {
  state: (): AuthState => ({
    user: null,
    restored: false,
  }),
  getters: {
    isAuthenticated: (s): boolean => s.user !== null,
    /** 权限点集合（菜单可见性 / 越权判断用） */
    permissions: (s): Set<string> => new Set(s.user?.permissions ?? []),
    /** 首选角色名（用户卡片兜底展示；优先取目录接口 role_label） */
    roleLabel: (s): string => s.user?.roles[0]?.name ?? '',
  },
  actions: {
    hasPerm(code: string): boolean {
      return this.permissions.has(code)
    },

    /** 登录成功：持久化双 token + 档案 */
    async login(username: string, password: string): Promise<void> {
      const data = await authApi.login(username, password)
      tokenStore.save(data.access_token, data.refresh_token)
      this.user = data.user
      this.restored = true
    },

    /** 刷新页面后恢复登录态（GET /auth/me；http 层自动 refresh 重放） */
    async restore(): Promise<void> {
      if (this.restored) return
      if (!tokenStore.access && !tokenStore.refresh) {
        this.restored = true
        return
      }
      this.user = await authApi.me()
      this.restored = true
    },

    /** 主动注销：调服务端吊销，失败不阻塞本地登出 */
    async logout(): Promise<void> {
      try {
        await authApi.logout(tokenStore.refresh)
      } catch {
        // 注销接口失败仅影响服务端吊销时点，本地照常登出
      }
      this.forceLogout()
    },

    /** 本地强制登出（会话过期广播同样走到这里） */
    forceLogout(): void {
      tokenStore.clear()
      this.user = null
      this.restored = true
    },
  },
})
