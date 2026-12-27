// API 连接 HTTP 公共件（0.1.50，API 连接同步修复报告 20261227）：
// connInsecure —— 从 DPAPI 解密后的连接 JSON 读 insecure 标记（任何认证类型；
//                 解密失败按 false，与 decrypt 容错口径一致）
// withTlsBypass —— insecure=true 时拉取期间置 NODE_TLS_REJECT_UNAUTHORIZED=0，
//                 finally 恢复原值。进程级全局，窗口期内同进程其他 HTTPS 调用
//                 也会跳过校验——内网低频工具场景可接受（评审 4.2 同款方案）。
import { unprotect } from './dpapi.js'

export function connInsecure(ds) {
  if (!ds || !ds.conn_json_encrypted) return false
  try {
    const plain = unprotect(String(ds.conn_json_encrypted)).toString('utf8')
    return !!JSON.parse(plain).insecure
  } catch { return false }
}

export async function withTlsBypass(flag, fn) {
  if (!flag) return await fn()
  const prev = process.env.NODE_TLS_REJECT_UNAUTHORIZED
  process.env.NODE_TLS_REJECT_UNAUTHORIZED = '0'
  try {
    return await fn()
  } finally {
    if (prev === undefined) delete process.env.NODE_TLS_REJECT_UNAUTHORIZED
    else process.env.NODE_TLS_REJECT_UNAUTHORIZED = prev
  }
}
