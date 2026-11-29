# 技能市场目录（install_skill 对话内安装的服务端包源）

管理员将纯技能 zip 包放在本目录后，持 `skill:manage` 权限的用户可在对话中
让智能体调用 `install_skill`（传 `market_file="<文件名>.zip"`）自主安装。

- 文件名口径：小写字母/数字/中划线 + `.zip`（如 `obsidian-skill.zip`），
  不允许路径前缀；工具只读本目录，越界与外联一律拒绝。
- 包内容口径：解析四闸（大小/条目/zip-slip/frontmatter）与「技能管理」页上传
  一致；静态扫描走市场软档——本目录为管理员预置只读盘、装包即背书（同专家套件
  口径），外联 URL/subprocess/shell 词面/盘符/脚本标签/相对路径等良性命中降级为
  警告并留痕 `scan_report.market_soft_hits`；代码文件网络外联调用（requests 等）
  与敏感路径（/etc/、.env）维持硬禁则拒装。安装成功=审核通过+启用切正式盘
  `skills/{code}/`+使用点授权。
- 授权开关：智能体管理 → 能力开关「技能安装」（agent.skill_install_enabled，
  默认关闭）。
- 本目录 zip 为部署物料不入 Git 仓库（见根 .gitignore），目录本身随包交付。
