/** C/S 客户端安装包（个人设置页下载入口；免鉴权端点） */
import { apiRequest } from './http'

export interface ClientSetupInfo {
  available: boolean
  filename: string | null
  size_bytes: number | null
  version: string | null
  /** 安装包生成时间（后端取 exe mtime，ISO 带 Z）；无包时 null */
  built_at: string | null
  /** 本服务器版本号（与 /health 同源，即"当前最新版本"口径） */
  server_version: string | null
}

/** GET /client-setup（未部署时 available=false，前端隐藏入口） */
export function getClientSetupInfo(): Promise<ClientSetupInfo> {
  return apiRequest<ClientSetupInfo>('/client-setup')
}
