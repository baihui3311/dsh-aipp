/**
 * 系统设置模块共享（迭代 10 T21）：文案入口 + 按 code 分支的错误文案（禁按 message 分支，同 kbShared 先例）。
 * 40001 场景（类型校验/管控键禁删等）直显服务端 message（契约 §7.6 口径）。
 */
import { ApiError } from '../../api/http'
import texts from './texts.json'

export const sysconfigTexts = texts

/** 分组页签中文名（缺省分组回退 group_code 原文） */
export function sysconfigGroupLabel(groupCode: string): string {
  const labels = texts.group_labels as Record<string, string>
  return labels[groupCode] ?? groupCode
}

/** 内置配置键的中文设置说明（未收录键返回空串，调用方回退显示后端 description） */
export function sysconfigKeyHint(cfgKey: string): string {
  const hints = texts.key_hints as Record<string, string>
  return hints[cfgKey] ?? ''
}

/** 通用错误文案（40301/40401/40901/-1；未收录 code → fallback） */
export function sysconfigErrorText(code: number): string {
  const map = texts.errors as Record<string, string>
  return map[String(code)] ?? map.fallback
}

/** 操作类异常 → toast 文案（40001 服务端明细直显，同 DatasourceFormDrawer 先例） */
export function sysconfigToastText(e: unknown): string {
  if (e instanceof ApiError) {
    if (e.code === 40001) return e.message
    return sysconfigErrorText(e.code)
  }
  return sysconfigErrorText(-1)
}

/** bool 解析词表（镜像 sys_config_service._parse_value，true/1/on/yes 为开） */
const BOOL_TRUE_WORDS = ['true', '1', 'on', 'yes']

export function isBoolOn(cfgValue: string): boolean {
  return BOOL_TRUE_WORDS.includes(cfgValue.trim().toLowerCase())
}
