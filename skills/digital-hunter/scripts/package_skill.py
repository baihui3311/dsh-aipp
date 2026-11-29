#!/usr/bin/env python3
"""
数字化猎手技能打包脚本
将技能打包为.skill文件，便于分发和安装
"""

import os
import json
import shutil
import zipfile
import sys
from datetime import datetime

def get_skill_meta(skill_path):
    """读取技能元数据"""
    meta_path = os.path.join(skill_path, '_meta.json')
    if os.path.exists(meta_path):
        with open(meta_path, 'r', encoding='utf-8') as f:
            return json.load(f)
    return None

def package_skill(skill_path, output_dir=None):
    """打包技能为.skill文件"""

    if output_dir is None:
        output_dir = os.path.dirname(skill_path)

    # 获取元数据
    meta = get_skill_meta(skill_path)
    if not meta:
        print("错误：无法读取技能元数据")
        sys.exit(1)

    skill_name = meta.get('name', 'unknown')
    skill_version = meta.get('version', '1.0.0')

    # 创建输出文件名
    timestamp = datetime.now().strftime('%Y%m%d%H%M%S')
    output_filename = f"{skill_name}-{skill_version}-{timestamp}.skill"
    output_path = os.path.join(output_dir, output_filename)

    # 创建打包目录（临时）
    temp_dir = os.path.join(output_dir, f'_temp_package_{timestamp}')

    try:
        # 复制技能文件到临时目录
        if os.path.exists(temp_dir):
            shutil.rmtree(temp_dir)
        shutil.copytree(skill_path, temp_dir)

        # 移除不必要的文件和目录
        items_to_remove = ['__pycache__', '.git', '.DS_Store', 'Thumbs.db']
        for item in items_to_remove:
            item_path = os.path.join(temp_dir, item)
            if os.path.exists(item_path):
                if os.path.isdir(item_path):
                    shutil.rmtree(item_path)
                else:
                    os.remove(item_path)

        # 也检查scripts目录下
        scripts_dir = os.path.join(temp_dir, 'scripts')
        if os.path.exists(scripts_dir):
            for item in os.listdir(scripts_dir):
                if item.endswith('.pyc') or item == '__pycache__':
                    item_path = os.path.join(scripts_dir, item)
                    if os.path.isdir(item_path):
                        shutil.rmtree(item_path)
                    else:
                        os.remove(item_path)

        # 创建ZIP文件
        with zipfile.ZipFile(output_path, 'w', zipfile.ZIP_DEFLATED) as zipf:
            for root, dirs, files in os.walk(temp_dir):
                # 排除隐藏文件和__pycache__
                dirs[:] = [d for d in dirs if not d.startswith('.') and d != '__pycache__']
                files = [f for f in files if not f.startswith('.') and not f.endswith('.pyc')]

                for file in files:
                    file_path = os.path.join(root, file)
                    arcname = os.path.relpath(file_path, temp_dir)
                    zipf.write(file_path, arcname)

        print(f"✓ 技能打包成功!")
        print(f"  名称: {skill_name}")
        print(f"  版本: {skill_version}")
        print(f"  输出: {output_path}")

        return output_path

    finally:
        # 清理临时目录
        if os.path.exists(temp_dir):
            shutil.rmtree(temp_dir)

def main():
    # 默认打包当前技能
    script_dir = os.path.dirname(os.path.abspath(__file__))
    skill_path = os.path.dirname(script_dir)  # 返回到digital-hunter目录

    if len(sys.argv) > 1:
        skill_path = sys.argv[1]

    print(f"正在打包技能: {skill_path}")
    print("-" * 50)

    package_skill(skill_path)

if __name__ == '__main__':
    main()
