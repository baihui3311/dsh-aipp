/** 动态目录接口（契约 7.3）：前端唯一业务数据来源 */
import { apiRequest } from './http'
import type { AppCatalog } from '../types'

/** GET /app-catalog（按当前用户角色实时组装） */
export function getAppCatalog(): Promise<AppCatalog> {
  return apiRequest<AppCatalog>('/app-catalog')
}
