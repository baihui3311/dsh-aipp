# dsh-plugin-m10 安装与挂载（DSH 侧）

## 前置
- `D:\M10-Publisher` 已跑 `scripts\local_install.ps1`（.venv + data/m10agent.db，含 075 schema）
- DSH 宿主 `dsh` CLI 可用（dev preview: `node apps/cli/lib/bin.js`，本实测 0.2.1-rc.2）

## 安装（两个包都要装）
```bash
dsh plugin --profile <name> add D:\M10-Publisher\bundle       # MCP 挂载 + preset patch 层
dsh plugin --profile <name> add D:\M10-Publisher\bundle\glue  # /m10 命令插件
```

## 关键：把 bundle 加进 profile 的 bundles 数组
`dsh plugin add` 只装依赖；profile 层叠加以 `dsh.profile.bundles` 为准。
编辑 `<DSH_HOME>/profiles/<name>/package.json`：

```json
"dsh": { "profile": { "bundles": [
  "@deepseek-ai/dsh-base",
  "dsh-plugin-m10",
  "m10-glue"
] } }
```

验证：`dsh --profile <name> --dump-config | grep m10` —— 应看到
`m10-mcp`（stdio 14 工具）/ `m10-glue` / `m10-preset-*`（agent 预设，带内嵌 m10-mcp）三段。

## 已知口径
- `bundle/presets/*.patch.yml` 由发布台在 agent 发布时自动生成（G2 直通车）；
  新增 preset 需把显式文件名追加进 bundle/package.json 的 patch 数组（glob 不展开）
- m10-glue 无 dsh.bundle 声明 → 启动时一条 WARNING，无害（命令经 m10 bundle 层的
  patch 行 `name: 'm10-glue'` 挂载，cordis 按依赖名解析并 apply）
- 数据源口令永不出 M10 侧 DPAPI；patch env 仅非敏感项（红线，见功能设计报告 §六）
- 工具确认：DSH 默认逐次确认（fail-closed ask）；常用组合建议会话 Full access 预设
