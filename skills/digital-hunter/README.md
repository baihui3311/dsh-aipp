# 数字化猎手 (Digital Hunter) 安装指南

## 技能简介

**数字化猎手**是一款企业数字化转型情报分析技能，能够通过联网搜索构建从「战略意图」到「业务事实」再到「管理痛点」的完整诊断报告。

### 核心功能
- 企业全景画像构建
- 高管战略与隐性信号挖掘
- 价值链业务痛点深度分析
- 竞品数字化对标分析
- HTML格式诊断报告生成

## 安装步骤

### 方法一：手动安装

1. **下载技能包**
   下载 `digital-hunter.zip` 文件到本地

2. **解压文件**
   ```bash
   unzip digital-hunter.zip -d digital-hunter
   cd digital-hunter
   ```

3. **放置技能目录**
   将 `digital-hunter` 文件夹复制到 MiniMax 平台的技能目录：
   ```
   ~/.minimax/skills/
   ```
   确保目录结构如下：
   ```
   ~/.minimax/skills/digital-hunter/
   ├── SKILL.md
   ├── _meta.json
   └── scripts/
       ├── package_skill.py
       └── quick_validate.py
   ```

4. **验证安装**
   ```bash
   python3 scripts/quick_validate.py
   ```

### 方法二：使用打包脚本

1. 在 MiniMax 平台中运行打包脚本生成 `.skill` 文件
2. 将 `.skill` 文件复制到目标机器
3. 解压 `.skill` 文件到技能目录

## 使用方法

当用户提供客户名称并要求深度分析时，系统会自动调用此技能：

```
用户：请分析一下 [客户公司名称] 的数字化转型情况
```

系统将自动执行：
1. 企业基础画像构建
2. 高管战略与隐性信号挖掘
3. 价值链业务事实与痛点深度挖掘
4. 竞品数字化对标分析
5. 生成 HTML 格式诊断报告

## 文件说明

| 文件 | 说明 |
|------|------|
| `SKILL.md` | 技能核心配置文件，包含完整执行流程和规范 |
| `_meta.json` | 技能元数据，包含版本、作者、标签等信息 |
| `scripts/package_skill.py` | 打包脚本，用于生成可分发的 .skill 文件 |
| `scripts/quick_validate.py` | 验证脚本，用于检查技能文件完整性 |

## 技能规格

| 属性 | 值 |
|------|-----|
| 名称 | digital-hunter |
| 版本 | 1.0.0 |
| 作者 | MiniMax Agent |
| 平台 | MiniMax |
| 标签 | 情报分析、数字化转型、业务诊断、竞品对标 |
| 创建日期 | 2026-04-20 |

## 依赖说明

本技能为纯文本配置技能，无需额外安装 Python 依赖包。

技能执行所需的联网搜索能力由 MiniMax 平台提供。

## 注意事项

1. **时效性要求**：技能会自动优先选取近12个月内的信息
2. **事实优先原则**：严禁直接跳到系统推荐，必须先描述业务事实
3. **竞品严格性**：竞品必须是强竞争关系，禁止跨行业对标
4. **格式规范**：最终输出必须是单文件 HTML 格式

## 卸载方法

如需卸载，只需删除 `~/.minimax/skills/digital-hunter` 目录即可：

```bash
rm -rf ~/.minimax/skills/digital-hunter
```

## 技术支持

如遇到问题，请检查：
1. 技能目录结构是否完整
2. `_meta.json` 和 `SKILL.md` 文件是否存在
3. 运行验证脚本检查完整性

---

**数字化猎手出品** | 2026-04-20
