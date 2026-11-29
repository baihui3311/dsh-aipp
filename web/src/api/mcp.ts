/**
 * MCP 服务接口封装（迭代 10，契约 §7.7；全挂 mcp:manage，R10-10）。
 * T21 实装（D10-25⑧ 骨架填充）：凭证零回显（仅 has_auth 布尔）；
 * auth JSON→DPAPI 信封落库；编辑 auth 缺省=不变/显式 null=清除/对象=重置；
 * 连通测试=协议级 initialize 探测（5s 护栏，失败四分类脱敏 reason 随 body 返回）。
 */
import type {
  McpServerCreateIn,
  McpServerItem,
  McpServerUpdateIn,
  McpTestOut,
  McpToolsOut,
} from '../types'
import { apiRequest } from './http'

/** GET /mcp-servers：列表 */
export function listMcpServers(): Promise<McpServerItem[]> {
  return apiRequest<McpServerItem[]>('/mcp-servers')
}

/** POST /mcp-servers：新建（UQ code 40901；endpoint 仅 http/https 40001；审计 mcp.create） */
export function createMcpServer(payload: McpServerCreateIn): Promise<McpServerItem> {
  return apiRequest<McpServerItem>('/mcp-servers', { method: 'POST', body: payload })
}

/** PUT /mcp-servers/{id}：编辑（auth 缺省=不变；endpoint/auth 变更复位 unconfigured；审计 mcp.update） */
export function updateMcpServer(id: number, payload: McpServerUpdateIn): Promise<McpServerItem> {
  return apiRequest<McpServerItem>(`/mcp-servers/${id}`, { method: 'PUT', body: payload })
}

/** DELETE /mcp-servers/{id}：删除（审计 mcp.delete） */
export function deleteMcpServer(id: number): Promise<{ deleted: boolean }> {
  return apiRequest<{ deleted: boolean }>(`/mcp-servers/${id}`, { method: 'DELETE' })
}

/** POST /mcp-servers/{id}/test：协议级 initialize 探测（5s 超时；回写 status/last_*；审计 mcp.test） */
export function testMcpServer(id: number): Promise<McpTestOut> {
  return apiRequest<McpTestOut>(`/mcp-servers/${id}/test`, { method: 'POST' })
}

/** GET /mcp-servers/{id}/tools：P1 R10-19 tools/list 拉取并缓存（拉取失败 40001 脱敏 reason 内联） */
export function listMcpTools(id: number): Promise<McpToolsOut> {
  return apiRequest<McpToolsOut>(`/mcp-servers/${id}/tools`)
}

/** POST /connectors/tencent-docs/start：发起腾讯文档扫码连接（返回授权页 URL，含微信扫码登录；未配置 40001） */
export function startTencentDocsConnect(): Promise<{ authorize_url: string }> {
  return apiRequest<{ authorize_url: string }>('/connectors/tencent-docs/start', { method: 'POST' })
}
