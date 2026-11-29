/** @type {import('tailwindcss').Config} */
// 设计 token 集中于此（共享约定 6；D-9 不引入组件库，Tailwind 手写还原原型）
// 2026-09-05 参照千问办公参考图（效果图.png）改版：单色近黑主色、白侧栏、
// 浅灰圆角选中块、字号阶 14/15/18（原 13/14/17）
// 2026-09-17 换标+双主题批次：色板改 CSS 变量（rgb 三元组，支持 /alpha 修饰符），
// 默认=经典近黑（千问风），data-theme="logo-blue"=云蓝亮调（取色 M10 CLOUD LOGO 渐变）
export default {
  content: ['./index.html', './src/**/*.{vue,ts}'],
  theme: {
    extend: {
      colors: {
        // 品牌主色（按钮 / 选中态 / 徽标脉冲）
        primary: {
          DEFAULT: 'rgb(var(--c-primary) / <alpha-value>)',
          hover: 'rgb(var(--c-primary-hover) / <alpha-value>)',
          light: 'rgb(var(--c-primary-light) / <alpha-value>)',
          soft: 'rgb(var(--c-primary-soft) / <alpha-value>)',
        },
        // 侧栏与面板底色（浅灰保留作悬停/表头/禁用底色；侧栏本体已改白，见 MainView）
        sidebar: 'rgb(var(--c-sidebar) / <alpha-value>)',
        // 侧栏容器语义色（第 8 期 P07 令牌化）：办公版式=白（现网基线），ChatGPT 版式=浅灰画布
        side: 'rgb(var(--c-side) / <alpha-value>)',
        panel: 'rgb(var(--c-panel) / <alpha-value>)',
        // 页面弱底色（登录/改密页、悬停块）
        muted: 'rgb(var(--c-muted) / <alpha-value>)',
        // 占位符/禁用文字与底
        ghost: 'rgb(var(--c-ghost) / <alpha-value>)',
        // 文本层级
        ink: {
          DEFAULT: 'rgb(var(--c-ink) / <alpha-value>)',
          secondary: 'rgb(var(--c-ink-secondary) / <alpha-value>)',
          faint: 'rgb(var(--c-ink-faint) / <alpha-value>)',
        },
        // 边框 / 分隔线
        line: 'rgb(var(--c-line) / <alpha-value>)',
        'line-strong': 'rgb(var(--c-line-strong) / <alpha-value>)',
      },
      width: {
        sidebar: '280px', // 原型侧栏固定宽度（验收 A3）
      },
      fontSize: {
        // 字号体系（千问风：菜单 14 / 正文 15 / 页面标题 18）
        'nav': ['14px', { lineHeight: '22px' }],
        'body': ['15px', { lineHeight: '24px' }],
        'title': ['18px', { lineHeight: '26px', fontWeight: '600' }],
      },
      borderRadius: {
        card: '12px',
        control: '8px',
      },
      boxShadow: {
        card: '0 1px 3px rgba(0, 0, 0, 0.06), 0 4px 14px rgba(0, 0, 0, 0.04)',
        pop: '0 8px 30px rgba(0, 0, 0, 0.12)',
      },
      keyframes: {
        // 徽标脉冲圆点动效（AgentBadge，验收 A3）
        pulseDot: {
          '0%, 100%': { transform: 'scale(1)', opacity: '1' },
          '50%': { transform: 'scale(1.6)', opacity: '0.55' },
        },
      },
      animation: {
        'pulse-dot': 'pulseDot 1.6s ease-in-out infinite',
      },
    },
  },
  plugins: [],
}
