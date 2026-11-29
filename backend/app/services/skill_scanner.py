"""技能包静态扫描器（迭代 10 / T05，规则 65 第二道闸：静态扫描，报告落库）。

模式族（T05 任务卡 + precheck_009_skill.py 规范蓝本并集，逐条命名可审计）：
- 禁外联 URL：http(s):// 字面量；
- 禁外联库调用特征：requests./urllib./httpx./socket./http.client（网络外联）；
- 禁子进程调用特征：subprocess.run/Popen/call/check_output/check_call（拆独立
  规则，套件通道降级软规则，见 SUITE_SOFT_RULES）；
- 禁路径穿越（../ 或 ..\\，负向后顾排除 `...` 省略号误报）与盘符绝对路径（C:\\）；
- 禁敏感路径引用：/etc/、.env（负向后顾排除 args.env 属性访问误报）、C:\\Windows；
- 禁脚本标签 <script 与 shell/下载调用（curl/wget/powershell/cmd.exe 等）。

判定口径：任一命中 → verdict='reject'（上传拒入 40001，文案含命中摘要）；
报告确定性：按文件路径排序、snippet 截断 80 字符、不含时间戳——同包重扫逐字一致
（scan_report_json 入库口径，与 T02 预检报告同构）。
"""
from __future__ import annotations

import re
from typing import Dict

# (规则名, 编译模式, 规则描述)——与 precheck_009_skill.py 蓝本规则族 + T05 补充族
SCAN_RULES = [
    ("no-outbound-url", re.compile(r"https?://", re.IGNORECASE), "禁外联 URL"),
    # 网络外联库与本地子进程编排拆分为两条规则（2026-09-17 业务蓝图套件批次）：
    # 真实生产套件脚本常态以 subprocess 串联同目录兄弟脚本（内聚编排非外呼），
    # 拆开后套件安装通道可按规则分档降级（见 SUITE_SOFT_RULES），网络外联
    # （requests/urllib/httpx/socket）维持独立可审计规则。
    (
        "no-outbound-call",
        re.compile(
            r"\b(?:requests\.(?:get|post|put|delete|head|request|Session)"
            r"|urllib\.(?:request|parse|error)"
            r"|httpx\.(?:get|post|put|delete|Client|AsyncClient)"
            r"|socket\.(?:socket|create_connection)"
            r"|http\.client)\b"
        ),
        "禁外联库调用特征（requests/urllib/httpx/socket/http.client）",
    ),
    (
        "no-subprocess",
        re.compile(r"\bsubprocess\.(?:run|Popen|call|check_output|check_call)\b"),
        "禁子进程调用特征（subprocess.run/Popen/call/check_output/check_call）",
    ),
    # 2026-09-17 误报修复：负向后顾排除点号前缀——`...\"`/`...\` 省略号形态
    # （DSL 校验报错文案等）不再命中；真实 `../`、`..\` 穿越形态不受影响。
    ("no-path-traversal", re.compile(r"(?<!\.)\.\.[\\/]"), "禁路径穿越（../ 或 ..\\）"),
    (
        "no-drive-abs-path",
        # 2026-09-08 误报修复：负向后顾排除词字符（标准技能包脚本里 `name:\s` 等
        # 正则字面量的 `e:\` 形态不再命中；真实盘符 C:\ 前为行首/空白/引号不受影响）
        re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/]"),
        "禁盘符绝对路径",
    ),
    (
        "no-sensitive-path",
        # 2026-09-17 误报修复：负向后顾排除词字符——`args.env`/`self.env` 等
        # 属性访问形态不再命中；真实 .env 文件引用（行首/空白/引号后）不受影响。
        re.compile(r"(?<![A-Za-z0-9_])\.env(?:\b|$)|/etc/|c:\\\\windows", re.IGNORECASE),
        "禁敏感路径引用（/etc/、.env、C:\\Windows）",
    ),
    ("no-script-tag", re.compile(r"<\s*script", re.IGNORECASE), "禁脚本标签"),
    (
        "no-shell-invoke",
        re.compile(r"(?i)\b(curl|wget|powershell|cmd\.exe|invoke-webrequest|invoke-restmethod)\b"),
        "禁 shell/下载调用",
    ),
]

# 专家套件安装「软规则」（2026-09-17 业务蓝图/项目管理五附件实证后收敛）：
# 生产套件的 URL 引用、subprocess 串联、shell 词面、盘符示例、HTML 模板
# <script>、相对路径引用几乎全部落在文档/模板/注释内容中（kd-ai-gen-kdppt、
# kd-ai-project-launch 等逐行核验均为良性），套件安装是管理员显式动作且
# 命中留痕 scan_report_json.suite_soft_hits——以上规则在套件通道恒降级警告；
# 散包上传仍按 reject 不受影响。
SUITE_SOFT_RULES = {
    "no-outbound-url",
    "no-subprocess",
    "no-shell-invoke",
    "no-drive-abs-path",
    "no-script-tag",
    "no-path-traversal",
}

# 专家套件「文档软规则」第二档：代码文件中的网络外联库调用是套件通道
# 仅存的代码级硬禁则之一（另一条为 no-sensitive-path）——说明文档
# （.md/.txt/.markdown，见 SUITE_PROSE_EXTS）中的 requests.get 下载示例
# 属教学性文字降级警告；脚本/代码文件（.py/.mjs/.js/.sh 等）内命中维持
# 硬禁则拒装；散包上传不受影响仍 reject。
SUITE_DOC_SOFT_RULES = {"no-outbound-call"}

# 文档软规则适用的说明文件后缀（命中文件以此为据，与 has_scripts 无关）
SUITE_PROSE_EXTS = (".md", ".markdown", ".txt")

# 2026-10-17（048）：对话内安装市场包（install_skill market_file 通道）软规则——
# skill_market/ 为管理员预置的只读目录（文件名白名单 + resolve 恒等闸），装包动作
# 隐含管理员背书，与套件通道同口径：SUITE_SOFT_RULES 恒降级、
# SUITE_DOC_SOFT_RULES 仅文档降级、硬禁则（代码文件外联库调用/敏感路径）维持拒装。
# 散包 HTTP 上传与 save_skill 生成通道不受影响（不带 soft_rules 调用=全硬拒装）。
MARKET_SOFT_RULES = SUITE_SOFT_RULES
MARKET_DOC_SOFT_RULES = SUITE_DOC_SOFT_RULES


def scan_skill_files(
    files: Dict[str, str], *,
    soft_rules: set = None,
    doc_soft_rules: set = None,
    prose_exts: tuple = SUITE_PROSE_EXTS,
    soft_key: str = "suite_soft_hits",
) -> dict:
    """静态扫描（禁外联/禁敏感路径模式）。files={相对路径: 文本内容}。

    返回 {"rules": [...], "hits": [...], "verdict": "pass"|"reject"}；
    hits 元素含 rule/file/line_no/snippet（snippet 截断 80 字符，不落全文）。
    soft_rules/doc_soft_rules 传入时（套件/市场通道）命中分档：软档移出 hits
    落 report[soft_key] 留痕，verdict 仅按硬档判定；缺省全硬（散包口径不变）。
    """
    hits: list = []
    for path, content in sorted(files.items()):
        for line_no, line in enumerate(content.splitlines(), 1):
            for rule_name, pattern, rule_desc in SCAN_RULES:
                if pattern.search(line):
                    hits.append(
                        {
                            "rule": rule_name,
                            "file": path,
                            "line_no": line_no,
                            "snippet": line.strip()[:80],
                        }
                    )
    report = {
        "rules": [{"name": name, "desc": desc} for name, _pattern, desc in SCAN_RULES],
        "hits": hits,
        "verdict": "reject" if hits else "pass",
    }
    if soft_rules is None and doc_soft_rules is None:
        return report

    def _is_soft(hit: dict) -> bool:
        if soft_rules and hit["rule"] in soft_rules:
            return True
        return bool(doc_soft_rules) and hit["rule"] in doc_soft_rules and hit["file"].lower().endswith(tuple(prose_exts))

    soft_hits = [h for h in hits if _is_soft(h)]
    hard_hits = [h for h in hits if not _is_soft(h)]
    return dict(report, hits=hard_hits, verdict="reject" if hard_hits else "pass",
                **{soft_key: soft_hits})
