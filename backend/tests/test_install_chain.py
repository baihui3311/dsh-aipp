"""安装链冷启动守卫（报告 §3.4 / §4）：防「代码有引用、仓库无文件」「代码有 ORM、DDL 无建表」复发。"""
from __future__ import annotations

import pathlib
import sys

SCRIPT_DIR = pathlib.Path(__file__).resolve().parents[2] / "scripts"
ROOT = pathlib.Path(__file__).resolve().parents[2]


def test_init_db_dependencies_exist():
    """init_db.py / check_seed.py 依赖的两个脚本必须在仓库里（bee6068 瘦身误删曾炸干净机器安装）。"""
    for name in ("precheck_009_skill.py", "selfcheck_spec.py"):
        assert (SCRIPT_DIR / name).exists(), f"scripts/{name} 缺失——init_db 冷启动会 ModuleNotFoundError"


def test_expected_tables_contains_runtime_orm_tables():
    """kb_folder 必须在 DDL 清单里（曾缺失 → 知识库页 500）；EXPECTED_TABLES 由 ddl/*.sql 自动解析。"""
    sys.path.insert(0, str(SCRIPT_DIR))
    for mod in [m for m in list(sys.modules) if m == "selfcheck_spec"]:
        del sys.modules[mod]
    import importlib

    spec = importlib.import_module("selfcheck_spec")
    tables = spec.EXPECTED_TABLES
    assert "kb_folder" in tables


def test_demo_docx_ascii_name():
    """演示文档源文件必须用 ASCII 文件名（Windows tar 解包中文名 GBK 乱码 → init_db 报缺失）。"""
    assert (SCRIPT_DIR / "assets" / "kb_demo" / "kb_demo.docx").exists()
    assert not (SCRIPT_DIR / "assets" / "kb_demo" / "平台使用说明.docx").exists()
    init_db_text = (SCRIPT_DIR / "init_db.py").read_text(encoding="utf-8")
    assert 'KB_DEMO_DOCX = SCRIPT_DIR / "assets" / "kb_demo" / "kb_demo.docx"' in init_db_text


def test_bundle_patch_has_no_declarative_preset():
    """0.1.12 起：声明式预设行不得回归（与 server/index.js 编程注册并存会 Duplicate agent preset）。"""
    pkg = (ROOT / "package.json").read_text(encoding="utf-8")
    assert "aipp-dsh-inventoryagent.patch.yml" not in pkg
    server = (ROOT / "server" / "index.js").read_text(encoding="utf-8")
    assert "agentPresets" in server
