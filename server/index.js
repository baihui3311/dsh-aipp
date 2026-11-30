// server/index.js — dsh-aipp 包元数据入口。
// 本插件为 MCP 挂载型：运行时入口是 launcher.mjs（由 cordis.patch.yml 以
// `node launcher.mjs` 拉起），此文件仅提供编程侧元数据读取。
export const name = "dsh-plugin-aipp";
export const version = "0.1.0";
export const kind = "mcp-stdio-mount";
export function describe() {
  return {
    name,
    version,
    kind,
    launcher: "./launcher.mjs",
    tools: 14,
    requires: "M10 Publisher (set M10_PUBLISHER_HOME or run install.ps1)",
  };
}
export default { name, version, kind, describe };
