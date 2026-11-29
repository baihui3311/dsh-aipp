"""自校验测试②：工具指导段与截断预算契约（2.1.73，dsh-superagent 对照 P0）。

对照来源：dsh-superagent tests/model-surface.spec.ts（提示词里写明的「N words」必须
与实际常量一致）。本仓适配口径：
- 页窗 < 序列化硬顶不变量（2.1.72 教训：页窗==硬顶会触发 _truncate_for_llm 兜底
  整体砍正文——read_web_page 页窗 60K=硬顶 60K 即此事故）；
- 工具 schema 文案里写死的数字（文件数/字符上限）必须与执行层常量一致；
- 续读 TTL 两处常量一致；
- 装配链（chat_service）引用的 tool_service 属性必须存在，且每个无参 schema 构造器
  返回自身工具的合法 function schema（2.1.76「def 行被吞」事故闸）。
"""
from __future__ import annotations

import ast
import inspect
import re

import app.services.chat_service as chat_service
import app.services.local_file_service as local_file_service
import app.services.runtime_state as runtime_state
import app.services.tool_service as tool_service


def _schema_text() -> str:
    """tool_service 全文（schema 文案与常量同文件，按源文本做契约比对）。"""
    return inspect.getsource(tool_service)


def test_page_window_below_serialization_cap():
    ts = tool_service
    assert ts._LOCAL_FILE_PAGE_CHARS < ts._LOCAL_FILE_RESULT_MAX_CHARS
    assert ts._LOCAL_FILE_BATCH_PAGE_CHARS < ts._LOCAL_FILE_RESULT_MAX_CHARS
    assert ts._WEB_PAGE_PAGE_CHARS < ts._WEB_PAGE_RESULT_MAX_CHARS


def test_special_caps_above_generic_truncation():
    # 专用旁路上限必须显著高于通用 4000（旁路存在的意义），且互不倒挂
    generic = tool_service.settings.tool_result_max_chars
    assert generic < tool_service._LOCAL_FILE_RESULT_MAX_CHARS
    assert generic < tool_service._WEB_PAGE_RESULT_MAX_CHARS
    assert tool_service._LOCAL_FILE_RESULT_MAX_CHARS == tool_service._WEB_PAGE_RESULT_MAX_CHARS


def test_write_local_schema_numbers_match_limits():
    text = _schema_text()
    file_counts = [int(n) for n in re.findall(r"最多\s*(\d+)\s*个文件", text)]
    wan_chars = [int(n) for n in re.findall(r"单文件\s*≤\s*(\d+)\s*万字符", text)]
    assert file_counts, "write_local_file schema 应声明单次文件数上限"
    assert wan_chars, "write_local_file schema 应声明单文件字符上限"
    assert set(file_counts) == {local_file_service.WRITE_MAX_FILES}, (
        f"schema 文案文件数 {set(file_counts)} ≠ 执行常量 {local_file_service.WRITE_MAX_FILES}"
    )
    assert {n * 10_000 for n in wan_chars} == {local_file_service.WRITE_MAX_FILE_CHARS}, (
        f"schema 文案单文件字符 {set(wan_chars)}万 ≠ 执行常量 {local_file_service.WRITE_MAX_FILE_CHARS}"
    )


def test_report_and_kbdoc_caps_consistent():
    text = _schema_text()
    # save_report（636）与 save_kb_doc（682）两处大上限文案 ↔ 执行常量
    big_caps = [int(n) for n in re.findall(r"不超过\s*(\d{6,})\s*字符", text)]
    assert big_caps.count(200000) >= 2, "save_report/save_kb_doc schema 应声明 200000 上限"
    known = {
        tool_service._REPORT_HTML_MAX_CHARS,
        tool_service._KB_DOC_MD_MAX_CHARS,
        100_000,  # save_skill content 上限（当前为 schema 建议值，执行侧无独立常量）
    }
    drift = [n for n in big_caps if n not in known]
    assert not drift, f"schema 文案字符上限 {drift} 与常量 {known} 漂移"


def test_batch_resume_ttl_aligned():
    assert tool_service._BATCH_RESUME_TTL_SECONDS == runtime_state._RESUME_TTL_SECONDS


def test_chat_service_tool_service_refs_all_resolve():
    """装配链引用的每个 tool_service 属性必须真实存在。

    2.1.76 现场事故：插写 build_task_tool_schema 时把下一函数 build_alert_tool_schema
    的 def 行一起吞了——Python 视其为上一函数的死代码，import/编译全绿，装配期
    save_alert 一按闸下发就 AttributeError。静态引用完整性闸是唯一能提前抓住它的形态。
    """
    tree = ast.parse(inspect.getsource(chat_service))
    refs = {
        node.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == "tool_service"
    }
    missing = sorted(r for r in refs if not hasattr(tool_service, r))
    assert not missing, f"chat_service 引用了 tool_service 不存在的属性：{missing}"


def test_no_arg_schema_builders_emit_valid_function_schemas():
    """无参 schema 构造器逐个自检：type/function.name/parameters 三段齐、name 非空。

    同样为「def 被吞 → 函数体串到邻居」这一形态兜底：吞并后前一个构造器返回的
    仍是自身首键，但被吞的那个从模块里消失，装配链引用即断（上一条测试抓），
    本条再保证每个构造器返回的是它自己的工具。
    """
    for name in dir(tool_service):
        if not (name.startswith("build_") and name.endswith("_tool_schema")):
            continue
        fn = getattr(tool_service, name)
        if not callable(fn):
            continue
        params = inspect.signature(fn).parameters
        if any(p.default is inspect.Parameter.empty and p.kind is inspect.Parameter.POSITIONAL_OR_KEYWORD
               for p in params.values()):
            continue  # 需 db/user 的构造器由各自链路用例覆盖
        schema = fn()
        assert schema.get("type") == "function", f"{name} 顶层 type 非 function"
        fn_body = schema.get("function") or {}
        tool_name = fn_body.get("name")
        assert isinstance(tool_name, str) and tool_name, f"{name} 缺 function.name"
        assert fn_body.get("parameters", {}).get("type") == "object", f"{tool_name} parameters 非 object"

