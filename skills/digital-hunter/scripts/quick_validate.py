#!/usr/bin/env python3
"""
数字化猎手技能验证脚本
验证SKILL.md的frontmatter、结构和_meta.json的有效性
"""

import os
import re
import json
import sys

def validate_skill(skill_path):
    """验证技能目录结构和文件有效性"""
    errors = []
    warnings = []

    # 检查目录结构
    required_files = ['SKILL.md', '_meta.json']
    for filename in required_files:
        filepath = os.path.join(skill_path, filename)
        if not os.path.exists(filepath):
            errors.append(f"缺少必需文件: {filename}")

    # 验证SKILL.md
    skill_md_path = os.path.join(skill_path, 'SKILL.md')
    if os.path.exists(skill_md_path):
        with open(skill_md_path, 'r', encoding='utf-8') as f:
            content = f.read()

        # 检查frontmatter
        if not content.startswith('---'):
            errors.append("SKILL.md必须以YAML frontmatter开头（第一行必须是---）")

        # 提取frontmatter
        frontmatter_match = re.match(r'^---\n(.*?)\n---', content, re.DOTALL)
        if frontmatter_match:
            frontmatter_text = frontmatter_match.group(1)

            # 检查必需字段
            if 'name:' not in frontmatter_text:
                errors.append("frontmatter缺少name字段")
            if 'description:' not in frontmatter_text:
                errors.append("frontmatter缺少description字段")

            # 验证name格式
            name_match = re.search(r'^name:\s*(.+)$', frontmatter_text, re.MULTILINE)
            if name_match:
                name_value = name_match.group(1).strip()
                if not re.match(r'^[a-z0-9-]+$', name_value):
                    errors.append(f"name字段格式错误，应使用连字符格式: {name_value}")

            # 检查frontmatter位置（不能在其他内容之后）
            first_heading = content.find('#')
            frontmatter_end = content.find('---', 3)
            if first_heading != -1 and frontmatter_end != -1:
                if frontmatter_end > first_heading:
                    errors.append("frontmatter必须在任何markdown标题之前")
        else:
            errors.append("无法解析YAML frontmatter，请检查格式")

    # 验证_meta.json
    meta_path = os.path.join(skill_path, '_meta.json')
    if os.path.exists(meta_path):
        try:
            with open(meta_path, 'r', encoding='utf-8') as f:
                meta = json.load(f)

            if 'id' not in meta:
                errors.append("_meta.json缺少id字段")
            if 'version' not in meta:
                errors.append("_meta.json缺少version字段")

            if 'id' in meta and not isinstance(meta['id'], int):
                errors.append("_meta.json的id必须是整数")

            if 'version' in meta:
                version = meta['version']
                if not re.match(r'^\d+\.\d+\.\d+$', version):
                    errors.append(f"version格式错误，应为语义化版本(x.y.z): {version}")
        except json.JSONDecodeError as e:
            errors.append(f"_meta.json解析失败: {e}")

    # 检查目录名称与name字段一致性
    skill_dir_name = os.path.basename(skill_path)
    if skill_md_path and os.path.exists(skill_md_path):
        name_match = re.search(r'^name:\s*(.+)$', frontmatter_text, re.MULTILINE)
        if name_match:
            name_value = name_match.group(1).strip()
            if skill_dir_name != name_value:
                warnings.append(f"目录名称({skill_dir_name})与name字段({name_value})不一致")

    return errors, warnings

def main():
    # 默认验证当前目录
    skill_path = os.path.dirname(os.path.abspath(__file__))
    skill_path = os.path.dirname(skill_path)  # 返回到digital-hunter目录

    if len(sys.argv) > 1:
        skill_path = sys.argv[1]

    print(f"正在验证技能: {skill_path}")
    print("-" * 50)

    errors, warnings = validate_skill(skill_path)

    if warnings:
        print("\n警告:")
        for w in warnings:
            print(f"  ⚠ {w}")

    if errors:
        print("\n错误:")
        for e in errors:
            print(f"  ✗ {e}")
        print("\n验证失败！")
        sys.exit(1)
    else:
        print("\n✓ 所有验证通过！")
        sys.exit(0)

if __name__ == '__main__':
    main()
