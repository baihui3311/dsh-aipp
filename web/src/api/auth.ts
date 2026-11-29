/** 认证接口（契约 7.2）：login / me / logout（refresh 由 http 层内部调用） */
import { apiRequest } from './http'
import type { LoginData, UserProfile } from '../types'

/** POST /auth/login（无 Bearer；40101/40103/40302/40305/42901 由调用方按 code 分支） */
export function login(username: string, password: string): Promise<LoginData> {
  return apiRequest<LoginData>('/auth/login', {
    method: 'POST',
    body: { username, password },
    auth: false,
    retry: false,
  })
}

/** POST /auth/register（自注册：建待审核账号；40901 重名 / 40001 白名单或密码策略） */
export function register(username: string, name: string, password: string): Promise<{ id: number; username: string; status: string }> {
  return apiRequest('/auth/register', {
    method: 'POST',
    body: { username, name, password },
    auth: false,
    retry: false,
  })
}

/** GET /auth/me（刷新页面后恢复登录态；http 层自动 refresh 重放） */
export function me(): Promise<UserProfile> {
  return apiRequest<UserProfile>('/auth/me')
}

/** POST /auth/logout（携带 refresh_token 便于服务端双 jti 吊销，D-8） */
export function logout(refreshToken: string | null): Promise<null> {
  return apiRequest<null>('/auth/logout', {
    method: 'POST',
    body: { refresh_token: refreshToken },
  })
}

/**
 * POST /auth/change-password（契约 7.2，R2-10）。
 * 成功后服务端 token_version+1：旧 access/refresh 全部 40102，调用方须清本地双 token 跳登录。
 * 错误码：40101 旧密码不正确 / 40001 新密码不合策略。
 */
export function changePassword(oldPassword: string, newPassword: string): Promise<null> {
  return apiRequest<null>('/auth/change-password', {
    method: 'POST',
    body: { old_password: oldPassword, new_password: newPassword },
  })
}
