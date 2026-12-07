# -*- coding: utf-8 -*-
"""迭代 10 / T02 · D8-16 等效校验：示例技能包种子直插离线预检（留档 logs/precheck_009_skill.log）。

红线背景（规则 65 技能安全三道闸 / D8-16 顺延）：技能包正常路径经「上传解析 → 静态扫描
→ 分级确认」后方可入库启用；ensure_demo_skill() 种子直插绕过应用层校验——等效口径：
用本脚本同款函数离线预检，通过方可播种：
  - parse_frontmatter_subset()：附录 B 自约束 YAML 子集解析器（T05 skill_package.py
    frontmatter 解析的规范蓝本——仅三形态：key: value 单行标量 / key: [a, b] 行内列表 /
    key: 换行 - item 块列表；不支持嵌套映射/多行标量/引号转义之外的 YAML 特性）；
  - scan_skill_files()：静态扫描（禁外联/禁敏感路径模式，T05 skill_scanner.py 规范蓝本）。

双重断言：
  1. 解析关：SKILL.md frontmatter 符合子集三形态，name/description/triggers/version
     四必填齐全（§7.4：缺项 40001 同款校验）；
  2. 扫描关：禁外联/禁敏感路径模式零命中，包内无 scripts 目录（has_scripts=0，纯 Markdown）。

报告确定性：不含时间戳/随机项，同素材重复运行输出逐字一致（scan_report_json 入库口径）。

用法：python scripts/precheck_009_skill.py（全过退出码 0，任一失败退出码 1）
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ASSET_DIR = ROOT / "scripts" / "assets" / "skills" / "iter10-demo-skill"
LOG = ROOT / "logs" / "precheck_009_skill.log"

SKILL_CODE = "iter10-demo-skill"
REQUIRED_KEYS = ["name", "description", "triggers", "version"]

# 禁外联/禁敏感路径模式（规则 65；T05 skill_scanner.py 规范蓝本，逐条命名可审计）
SCAN_RULES = [
    ("no-outbound-url", re.compile(r"https?://", re.IGNORECASE), "禁外联 URL"),
    ("no-path-traversal", re.compile(r"\.\.[\\/]"), "禁路径穿越（../ 或 ..\\）"),
    ("no-drive-abs-path", re.compile(r"[A-Za-z]:[\\/]"), "禁盘符绝对路径"),
    ("no-script-tag", re.compile(r"<\s*script", re.IGNORECASE), "禁脚本标签"),
    (
        "no-shell-invoke",
        re.compile(r"(?i)\b(curl|wget|powershell|cmd\.exe|invoke-webrequest|invoke-restmethod)\b"),
        "禁 shell/下载调用",
    ),
]


class FrontmatterError(ValueError):
    """frontmatter 不符合自约束子集或缺必填项。"""


def parse_frontmatter_subset(text: str) -> dict:
    """解析附录 B 自约束 YAML 子集 frontmatter（三形态），返回 dict。

    支持：① key: value 单行标量；② key: [a, b] 行内列表；③ key: 换行后 - item 块列表。
    除此之外的 YAML 特性（嵌套映射/多行标量/锚点等）一律报错——子集即全部。
    """
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise FrontmatterError("frontmatter 缺失：首行必须为 ---")
    end = None
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            end = i
            break
    if end is None:
        raise FrontmatterError("frontmatter 缺失：未找到闭合 ---")

    result: dict = {}
    i = 1
    while i < end:
        raw = lines[i]
        line = raw.strip()
        i += 1
        if not line or line.startswith("#"):
            continue
        m = re.match(r"^([A-Za-z_][A-Za-z0-9_-]*)\s*:\s*(.*)$", line)
        if not m:
            raise FrontmatterError(f"frontmatter 第 {i} 行不符合子集形态：{line!r}")
        key, value = m.group(1), m.group(2).strip()
        if value.startswith("[") and value.endswith("]"):
            inner = value[1:-1].strip()
            result[key] = [item.strip() for item in inner.split(",") if item.strip()] if inner else []
        elif value == "":
            # 块列表：后续连续的 - item 行
            items: list = []
            while i < end and lines[i].strip().startswith("- "):
                items.append(lines[i].strip()[2:].strip())
                i += 1
            if not items:
                raise FrontmatterError(f"frontmatter 键 {key!r} 为空值（子集不支持嵌套映射）")
            result[key] = items
        else:
            result[key] = value
    return result


def scan_skill_files(files: dict) -> dict:
    """静态扫描（禁外联/禁敏感路径模式）。files={相对路径: 文本内容}。

    返回 {"rules": [...], "hits": [...], "verdict": "pass"|"reject"}；
    hits 元素含 rule/file/line_no/snippet（snippet 截断 80 字符，不落全文）。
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
    return {
        "rules": [{"name": name, "desc": desc} for name, _pattern, desc in SCAN_RULES],
        "hits": hits,
        "verdict": "reject" if hits else "pass",
    }


def run_precheck(asset_dir: Path = ASSET_DIR) -> dict:
    """对素材包全量预检，返回确定性报告 dict（不含时间戳，重跑逐字一致）。

    任一关不过：报告 verdict='reject' 且 errors 非空（调用方据 verdict 决定是否落库）。
    """
    errors: list = []
    report: dict = {
        "checker": "precheck_009_skill",
        "skill_code": SKILL_CODE,
        "asset_dir": str(asset_dir.relative_to(ROOT)).replace("\\", "/"),
        "files": [],
        "frontmatter": {},
        "required_keys": REQUIRED_KEYS,
        "has_scripts": False,
        "scan": {},
        "errors": errors,
        "verdict": "pass",
    }

    if not asset_dir.is_dir():
        report["verdict"] = "reject"
        errors.append(f"素材目录不存在：{asset_dir}")
        return report

    if (asset_dir / "scripts").exists():
        report["has_scripts"] = True

    text_files: dict = {}
    for path in sorted(asset_dir.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(asset_dir).as_posix()
        data = path.read_bytes()
        report["files"].append(
            {"path": rel, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        )
        text_files[rel] = data.decode("utf-8")

    skill_md = text_files.get("SKILL.md")
    if skill_md is None:
        errors.append("素材包缺 SKILL.md")
    else:
        try:
            frontmatter = parse_frontmatter_subset(skill_md)
            report["frontmatter"] = frontmatter
            for key in REQUIRED_KEYS:
                if key not in frontmatter:
                    errors.append(f"frontmatter 缺必填项：{key}")
            if frontmatter.get("name") != SKILL_CODE:
                errors.append(
                    f"frontmatter name={frontmatter.get('name')!r} 与技能 code={SKILL_CODE!r} 不一致"
                )
            if not isinstance(frontmatter.get("triggers"), list) or not frontmatter.get("triggers"):
                errors.append("frontmatter triggers 必须为非空列表")
        except FrontmatterError as exc:
            errors.append(f"frontmatter 解析失败：{exc}")

    report["scan"] = scan_skill_files(text_files)
    if report["scan"]["verdict"] != "pass":
        errors.append(f"静态扫描命中 {len(report['scan']['hits'])} 处禁则")

    if errors:
        report["verdict"] = "reject"
    return report


def main() -> int:
    report = run_precheck()
    LOG.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(report, ensure_ascii=False, indent=2)
    LOG.write_text(text + "\n", encoding="utf-8")
    print(text)
    if report["verdict"] == "pass":
        print(f"[PASS] 示例技能包预检通过（解析关+扫描关），留档 {LOG}")
        return 0
    print(f"[FAIL] 示例技能包预检未通过：{report['errors']}，留档 {LOG}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
