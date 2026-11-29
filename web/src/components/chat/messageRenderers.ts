/**
 * 消息渲染注册点（迭代 10，T17 一次落盘，D10-25⑧）：
 * msg_type → 卡片组件唯一权威映射。既有渲染组件（MessageBubble/MessageList 等）零改动；
 * 各任务接线时从本注册表取组件（T20 confirm 卡片 / T19 技能 chip），避免多任务并发改同一文件。
 * - 'confirm'（契约 §7.12 R10-08）→ ConfirmCard（T20 填充）
 * - SkillChip 非消息渲染件（输入区 @唤起 chip），经命名导出供 T19 接线
 * - ExpertChip 非消息渲染件（输入区专家绑定 chip，D10-22），经命名导出供 T22 接线
 */
import type { Component } from 'vue'
import ConfirmCard from './ConfirmCard.vue'
import SkillChip from './SkillChip.vue'
import ExpertChip from './ExpertChip.vue'

/** assistant 消息 msg_type → 卡片组件映射（键与契约 msg_type 枚举同源） */
export const MESSAGE_CARD_RENDERERS: Record<string, Component> = {
  confirm: ConfirmCard,
}

export { ConfirmCard, SkillChip, ExpertChip }
