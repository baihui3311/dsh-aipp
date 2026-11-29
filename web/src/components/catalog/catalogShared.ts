/**
 * 能力目录共享件（2026-10-16 设计稿 §1/§2）：外壳 chrome 文案 + 内置模块图标。
 * 图标只在元数据没带 icon 时兜底（智能体分类图标、专家头像、网页小程序缩略图都优先用真实值）。
 */
import texts from './texts.json'

export const catalogTexts = texts.chrome

/** 单 path 线性图标（24×24，stroke 1.8，与 SvgIcon 同描边口径） */
export const CAT_ICON: Record<string, string> = {
  task: 'M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20zM12 7v5l3.5 2',
  agent: 'M12 3v3M5 8h14v10a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2zM9 13h.01M15 13h.01M10 16.5h4',
  skill: 'M12 2l3 7h7l-5.5 4 2 7L12 16l-6.5 4 2-7L2 9h7z',
  webapp: 'M3 5h18v14H3zM3 9.5h18M7 5v4.5',
  api: 'M9 3v5M15 3v5M7 8h10v3.5a5 5 0 0 1-10 0zM12 16.5V21',
  plugin: 'M12 2l9 5v10l-9 5-9-5V7zM12 12l9-5M12 12v10M12 12L3 7',
  expert: 'M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4.5 21a7.5 7.5 0 0 1 15 0',
  model: 'M6 6h12v12H6zM9.5 9.5h5v5h-5zM9 3v3M15 3v3M9 18v3M15 18v3M3 9h3M3 15h3M18 9h3M18 15h3',
  command: 'M4 5h16v14H4zM7.5 10l2.5 2-2.5 2M12.5 14.5H17',
  mcp: 'M4 5h16v5H4zM4 14h16v5H4zM7.5 7.5h.01M7.5 16.5h.01M11 7.5h6M11 16.5h6',
  file: 'M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8zM14 3v5h5',
}

/** 图标着色（与聊天选择器同色系：技能紫、专家紫、任务蓝、模型青） */
export const CAT_ICON_CLASS: Record<string, string> = {
  task: 'text-[#157eec]',
  agent: 'text-[#12805c]',
  skill: 'text-[#6b3fd4]',
  webapp: 'text-[#157eec]',
  api: 'text-[#0d7c86]',
  plugin: 'text-[#b25e09]',
  expert: 'text-[#6b3fd4]',
  model: 'text-[#0d7c86]',
  command: 'text-[#c0342b]',
  mcp: 'text-[#157eec]',
}
