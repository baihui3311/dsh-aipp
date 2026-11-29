/**
 * API 管理接口封装（迭代 13；管理面挂 api:manage，执行挂 api:invoke + 接口级授权双闸）。
 * - password 只进不出：请求侧可传，响应侧仅 has_password 布尔；
 * - execute 200 + {success,...}：星空业务层失败不走错误码（success=false + message）。
 */
import { apiRequest } from './http'
import type {
  ApiConnectorItem,
  ApiConnectorSaveIn,
  ApiConnectorTestOut,
  ApiDataRecordItem,
  ApiDataRecordListOut,
  ApiEndpointItem,
  ApiEndpointSaveIn,
  ApiExecuteOut,
  ApiGrantItem,
  ApiGrantUser,
  ApiListOut,
} from '../types'

// ---------- 接入程序组 ----------

/** GET /apis/connectors：接入程序列表（含接口计数） */
export function listConnectors(): Promise<ApiListOut<ApiConnectorItem>> {
  return apiRequest<ApiListOut<ApiConnectorItem>>('/apis/connectors')
}

/** POST /apis/connectors：新建（code 正则+唯一；password DPAPI 加密入库） */
export function createConnector(payload: ApiConnectorSaveIn): Promise<ApiConnectorItem> {
  return apiRequest<ApiConnectorItem>('/apis/connectors', { method: 'POST', body: payload })
}

/** PUT /apis/connectors/{id}：编辑（password 留空=保持不变，非空=重置） */
export function updateConnector(id: number, payload: ApiConnectorSaveIn): Promise<ApiConnectorItem> {
  return apiRequest<ApiConnectorItem>(`/apis/connectors/${id}`, { method: 'PUT', body: payload })
}

/** DELETE /apis/connectors/{id}：删除（级联删除其下接口与授权行） */
export function deleteConnector(id: number): Promise<null> {
  return apiRequest<null>(`/apis/connectors/${id}`, { method: 'DELETE' })
}

/** POST /apis/connectors/{id}/test：连接测试（按 auth_mode 真实登录探针，结果如实回报） */
export function testConnector(id: number): Promise<ApiConnectorTestOut> {
  return apiRequest<ApiConnectorTestOut>(`/apis/connectors/${id}/test`, { method: 'POST' })
}

// ---------- 接口定义组 ----------

/** GET /apis/endpoints：接口定义列表（?connector_id= 过滤；含授权计数） */
export function listEndpoints(connectorId?: number): Promise<ApiListOut<ApiEndpointItem>> {
  const query = connectorId !== undefined ? `?connector_id=${connectorId}` : ''
  return apiRequest<ApiListOut<ApiEndpointItem>>(`/apis/endpoints${query}`)
}

/** POST /apis/endpoints：新建（path 必须 kdsvc 全路径；params_json 合法 JSON 数组） */
export function createEndpoint(payload: ApiEndpointSaveIn): Promise<ApiEndpointItem> {
  return apiRequest<ApiEndpointItem>('/apis/endpoints', { method: 'POST', body: payload })
}

/** PUT /apis/endpoints/{id}：编辑 */
export function updateEndpoint(id: number, payload: ApiEndpointSaveIn): Promise<ApiEndpointItem> {
  return apiRequest<ApiEndpointItem>(`/apis/endpoints/${id}`, { method: 'PUT', body: payload })
}

/** DELETE /apis/endpoints/{id}：删除（级联删除授权行） */
export function deleteEndpoint(id: number): Promise<null> {
  return apiRequest<null>(`/apis/endpoints/${id}`, { method: 'DELETE' })
}

// ---------- 授权组 ----------

/** GET /apis/grant-users：授权候选用户清单（启用状态） */
export function listGrantUsers(): Promise<ApiGrantUser[]> {
  return apiRequest<ApiGrantUser[]>('/apis/grant-users')
}

/** GET /apis/endpoints/{id}/grants：接口授权清单 */
export function listGrants(endpointId: number): Promise<ApiGrantItem[]> {
  return apiRequest<ApiGrantItem[]>(`/apis/endpoints/${endpointId}/grants`)
}

/** POST /apis/grants：授权用户使用接口（重复绑定 40901） */
export function bindGrant(userId: number, endpointId: number): Promise<ApiGrantItem> {
  return apiRequest<ApiGrantItem>('/apis/grants', { method: 'POST', body: { user_id: userId, endpoint_id: endpointId } })
}

/** DELETE /apis/grants/{id}：解除授权 */
export function unbindGrant(grantId: number): Promise<null> {
  return apiRequest<null>(`/apis/grants/${grantId}`, { method: 'DELETE' })
}

// ---------- 数据记录（028） ----------

/** GET /apis/data-records：API 执行数据记录分页（成功行含对方系统回写的表序号 ID） */
export function listDataRecords(
  page = 1,
  size = 20,
  endpointId?: number,
  status?: string,
  order?: 'id_desc' | 'id_asc',
): Promise<ApiDataRecordListOut> {
  const parts = [`page=${page}`, `size=${size}`]
  if (endpointId !== undefined && endpointId !== null) parts.push(`endpoint_id=${endpointId}`)
  if (status) parts.push(`status=${status}`)
  if (order) parts.push(`order=${order}`)
  return apiRequest<ApiDataRecordListOut>(`/apis/data-records?${parts.join('&')}`)
}

/** GET /apis/data-records/{id}：单条留痕详情（B5；列表分页，深链刷新不能依赖当前页） */
export function getDataRecord(recordId: number): Promise<ApiDataRecordItem> {
  return apiRequest<ApiDataRecordItem>(`/apis/data-records/${recordId}`)
}

// ---------- 执行 ----------

/** POST /apis/endpoints/{id}/execute：执行接口（overrides={{占位符}} 替换表；未授权 40301） */
export function executeEndpoint(endpointId: number, overrides?: Record<string, string>): Promise<ApiExecuteOut> {
  return apiRequest<ApiExecuteOut>(`/apis/endpoints/${endpointId}/execute`, {
    method: 'POST',
    body: { overrides: overrides ?? {} },
  })
}
