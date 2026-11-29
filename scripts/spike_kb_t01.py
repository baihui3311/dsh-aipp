# -*- coding: utf-8 -*-
"""迭代 7 T01 spike 留档脚本（铁闸实证，可复跑）。

实证范围（主理人裁定② / 任务分解-迭代7.md §8 T01 / D7-17）：
  1. 新依赖导入与版本记录（sentence-transformers/torch CPU/pypdf/python-docx/openpyxl/jieba/modelscope）
  2. bge-m3 模型目录关键文件齐备校验（config.json/tokenizer/权重文件）
  3. SentenceTransformer 实际加载 -> 单句嵌入（维度=1024 断言）-> 余弦方向性三组数值
     （主理人裁定 2026-08-31（附录 D 第 8 条）定稿口径：近义对余弦 >0.6 且
      方向 gap（近义−负例）>0.25——bge-m3 中文陈述句对存在 0.3~0.5 余弦地板偏移，
      原「负例 <0.4 绝对阈值」口径失真；D7-15 min-max 候选集内归一已消除绝对偏移，
      检索侧不消费绝对余弦值）-> batch=32 编码耗时
  4. 加载前后进程 RSS 差值（N8 的 1~2GB/进程口径验证）
  5. jieba/pypdf/python-docx/openpyxl 最小功能 round-trip 冒烟
  6. backend/wheels/ 离线包清单核查（产出需补齐 wheel 清单，不强制下载）

用法：m10agent-venv/Scripts/python.exe scripts/spike_kb_t01.py
输出：logs/t01_spike_evidence_2026-08-31.json + 控制台逐项 PASS/FAIL
"""
from __future__ import annotations

import json
import os
import sys
import time
import traceback
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
MODEL_DIR = REPO_ROOT / "models" / "bge-m3"
WHEELS_DIR = REPO_ROOT / "backend" / "wheels"
LOG_DIR = REPO_ROOT / "logs"

results: list[dict] = []


def record(name: str, ok: bool, detail: str, **extra):
    item = {"item": name, "result": "PASS" if ok else "FAIL", "detail": detail}
    item.update(extra)
    results.append(item)
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")


def rss_mb() -> float:
    import psutil  # noqa: 由 spike 临时使用；若缺失则走 ctypes 回退

    return psutil.Process(os.getpid()).memory_info().rss / 1024 / 1024


def rss_mb_fallback() -> float:
    """无 psutil 时用 tasklist 读本进程 RSS（Windows 原生，零新依赖）。"""
    import re
    import subprocess

    out = subprocess.check_output(
        ["tasklist", "/FI", f"PID eq {os.getpid()}", "/FO", "CSV", "/NH"],
        text=True, errors="ignore")
    m = re.search(r'"([\d,]+)\s*K"', out)
    if not m:
        raise RuntimeError(f"tasklist 解析失败: {out!r}")
    return int(m.group(1).replace(",", "")) / 1024


try:
    import psutil  # noqa: F401
    _rss = rss_mb
except ImportError:
    _rss = rss_mb_fallback


def step1_imports():
    versions = {}
    pkgs = [
        ("torch", "torch"), ("sentence_transformers", "sentence-transformers"),
        ("transformers", "transformers"), ("tokenizers", "tokenizers"),
        ("safetensors", "safetensors"), ("numpy", "numpy"),
        ("huggingface_hub", "huggingface-hub"), ("modelscope", "modelscope"),
        ("jieba", "jieba"), ("pypdf", "pypdf"), ("docx", "python-docx"),
        ("openpyxl", "openpyxl"),
    ]
    all_ok = True
    for mod, dist in pkgs:
        try:
            m = __import__(mod)
            versions[dist] = getattr(m, "__version__", "unknown")
        except Exception as e:  # noqa: BLE001
            versions[dist] = f"IMPORT_ERROR: {e}"
            all_ok = False
    # torch 必须是 CPU 版
    tv = versions.get("torch", "")
    is_cpu = "+cpu" in tv or (tv and "+" not in tv and "cu" not in tv)
    record("step1.依赖导入与版本", all_ok and is_cpu,
           f"versions={json.dumps(versions, ensure_ascii=False)}; torch_cpu={is_cpu}",
           versions=versions)
    return versions


def step2_model_files():
    required_any_weight = ["model.safetensors", "pytorch_model.bin"]
    required = ["config.json", "tokenizer.json", "tokenizer_config.json"]
    missing = [f for f in required if not (MODEL_DIR / f).exists()]
    has_weight = any((MODEL_DIR / w).exists() for w in required_any_weight)
    size_mb = 0.0
    if MODEL_DIR.exists():
        size_mb = sum(p.stat().st_size for p in MODEL_DIR.rglob("*") if p.is_file()) / 1024 / 1024
    ok = MODEL_DIR.exists() and not missing and has_weight
    record("step2.模型目录关键文件", ok,
           f"dir={MODEL_DIR} exists={MODEL_DIR.exists()} missing={missing} "
           f"weight={'safetensors' if (MODEL_DIR / 'model.safetensors').exists() else ('pytorch_model.bin' if (MODEL_DIR / 'pytorch_model.bin').exists() else 'NONE')} "
           f"total_size={size_mb:.0f}MB", size_mb=round(size_mb, 1))
    return ok


def step3_embedding():
    from sentence_transformers import SentenceTransformer

    rss_before = _rss()
    t0 = time.perf_counter()
    model = SentenceTransformer(str(MODEL_DIR), device="cpu")
    load_s = time.perf_counter() - t0
    rss_after = _rss()
    mem_delta = rss_after - rss_before
    record("step4.内存实测(加载)", 200 <= mem_delta <= 4096,
           f"RSS {rss_before:.0f}MB -> {rss_after:.0f}MB, delta={mem_delta:.0f}MB, load={load_s:.1f}s "
           f"(N8 口径 1~2GB/进程: {'达标' if 200 <= mem_delta <= 2048 else '超出，需上报'})",
           rss_before_mb=round(rss_before), rss_after_mb=round(rss_after),
           mem_delta_mb=round(mem_delta), load_seconds=round(load_s, 1))

    import numpy as np

    def cos(a, b):
        return float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b)))

    emb = model.encode(["测试句子"], batch_size=32, normalize_embeddings=False, show_progress_bar=False)
    dim_ok = emb.shape[1] == 1024
    record("step3a.单句嵌入维度", dim_ok, f"shape={emb.shape} (期望 1024 维)", dims=int(emb.shape[1]))

    a = model.encode(["请假审批流程"], normalize_embeddings=False, show_progress_bar=False)[0]
    b = model.encode(["如何申请休假"], normalize_embeddings=False, show_progress_bar=False)[0]
    c = model.encode(["服务器如何重启"], normalize_embeddings=False, show_progress_bar=False)[0]
    d = model.encode(["量子计算的基本原理"], normalize_embeddings=False, show_progress_bar=False)[0]
    sim_ab, sim_ac, sim_ad = cos(a, b), cos(a, c), cos(a, d)
    # 主理人裁定（2026-08-31，附录 D 第 8 条）：bge-m3 对中文陈述句存在 0.3~0.5
    # 地板偏移，负例对实测余弦约 0.4853，原阈值「负例<0.4」不可达；检索侧由
    # D7-15 min-max 归一消除绝对偏移，故断言改为「近义对 >0.6 且 gap>0.25」。
    record("step3b.余弦方向性", sim_ab > 0.6 and (sim_ab - sim_ac) > 0.25,
           f"请假审批流程 vs 如何申请休假 = {sim_ab:.4f} (期望>0.6); "
           f"vs 服务器如何重启 = {sim_ac:.4f} (负例对照，gap 判定); "
           f"vs 量子计算的基本原理(跨域对照) = {sim_ad:.4f}; "
           f"方向差 gap={sim_ab - sim_ac:.4f} (期望>0.25)",
           cos_synonym=round(sim_ab, 4), cos_unrelated=round(sim_ac, 4),
           cos_cross_domain=round(sim_ad, 4), gap=round(sim_ab - sim_ac, 4))

    batch = [f"第{i}号测试句子：企业知识库检索与请假流程说明。" for i in range(32)]
    t0 = time.perf_counter()
    out = model.encode(batch, batch_size=32, normalize_embeddings=True, show_progress_bar=False)
    enc_s = time.perf_counter() - t0
    record("step3c.batch32编码耗时", out.shape == (32, 1024),
           f"32句耗时={enc_s:.2f}s ({enc_s / 32 * 1000:.0f}ms/句), shape={out.shape}, "
           f"归一化校验|v|={float(np.linalg.norm(out[0])):.4f}",
           batch32_seconds=round(enc_s, 2))
    return True


def step5_roundtrip(tmp: Path):
    import jieba
    words = jieba.lcut("请假审批流程需要部门负责人签字")
    ok_jieba = len(words) >= 3
    record("step5a.jieba分词", ok_jieba, f"lcut -> {words}")

    # python-docx 生成并回读
    import docx
    d = docx.Document()
    d.add_paragraph("平台使用说明：知识库支持 pdf、docx、xlsx 三种格式上传与解析。")
    d.add_paragraph("第二段落：请假审批流程说明文本。")
    docx_path = tmp / "roundtrip.docx"
    d.save(str(docx_path))
    d2 = docx.Document(str(docx_path))
    paras = [p.text for p in d2.paragraphs if p.text.strip()]
    record("step5b.python-docx回读", len(paras) == 2 and "知识库" in paras[0], f"paragraphs={paras}")

    # openpyxl 生成并回读
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "说明"
    ws.append(["章节", "内容"])
    ws.append(["请假", "请假审批需要部门负责人审批"])
    xlsx_path = tmp / "roundtrip.xlsx"
    wb.save(str(xlsx_path))
    wb2 = openpyxl.load_workbook(str(xlsx_path))
    rows = list(wb2["说明"].iter_rows(values_only=True))
    record("step5c.openpyxl回读", len(rows) == 2 and rows[1][0] == "请假", f"rows={rows}")

    # pypdf 解析真实 pdf（由 reportlab 不可用时手工构造最小 pdf 文本流）
    from pypdf import PdfWriter, PdfReader
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject, ArrayObject, TextStringObject

    pdf_path = tmp / "roundtrip.pdf"
    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)
    # 最小文本绘制流（ASCII 以保 Helvetica 可编码）
    text = "Leave approval requires manager sign. Knowledge base pipeline test."
    stream = DecodedStreamObject()
    stream.set_data(f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode("latin-1"))
    font = DictionaryObject()
    font.update({NameObject("/Type"): NameObject("/Font"),
                 NameObject("/Subtype"): NameObject("/Type1"),
                 NameObject("/BaseFont"): NameObject("/Helvetica")})
    res = DictionaryObject()
    res.update({NameObject("/Font"): DictionaryObject()})
    res["/Font"][NameObject("/F1")] = font
    page[NameObject("/Resources")] = res
    contents = ArrayObject()
    contents.append(writer._add_object(stream))
    page[NameObject("/Contents")] = contents
    font_ref = writer._add_object(font)
    res["/Font"][NameObject("/F1")] = font_ref
    with open(pdf_path, "wb") as f:
        writer.write(f)
    reader = PdfReader(str(pdf_path))
    extracted = "".join(p.extract_text() or "" for p in reader.pages)
    record("step5d.pypdf解析", "Knowledge base" in extracted, f"extracted={extracted!r}")


def step6_wheels_check(versions: dict):
    present = {p.name.split("-")[0].lower().replace("_", "-") for p in WHEELS_DIR.glob("*.whl")}
    need = ["torch", "transformers", "tokenizers", "safetensors", "numpy", "huggingface-hub",
            "modelscope", "sentence-transformers", "scikit-learn", "scipy", "pypdf",
            "python-docx", "openpyxl", "jieba", "filelock", "fsspec", "jinja2", "markupsafe",
            "mpmath", "networkx", "sympy", "regex", "requests", "tqdm", "pyyaml", "pillow",
            "joblib", "threadpoolctl", "lxml", "et-xmlfile", "hf-xet", "urllib3",
            "charset-normalizer", "idna", "certifi", "typer", "rich", "shellingham",
            "click", "markdown-it-py", "mdurl", "pygments", "narwhals", "cloudpickle",
            "modelscope-hub", "annotated-doc", "setuptools"]
    missing = [n for n in need if n not in present]
    record("step6.wheels清单核查", True,  # 只产清单，不判定 FAIL
           f"present_count={len(present)}; 需补齐 {len(missing)} 个: {missing}",
           wheels_missing=missing, wheels_present=sorted(present))


def main():
    LOG_DIR.mkdir(exist_ok=True)
    tmp = LOG_DIR / "t01_spike_tmp"
    tmp.mkdir(exist_ok=True)
    print(f"=== T01 spike 开始 python={sys.version.split()[0]} ===")
    versions = step1_imports()
    if not all(not str(v).startswith("IMPORT_ERROR") for v in versions.values()):
        print("依赖未装齐，终止后续步骤")
    else:
        if step2_model_files():
            try:
                step3_embedding()
            except Exception:
                record("step3.嵌入实证", False, "异常: " + traceback.format_exc()[-500:])
        else:
            record("step3.嵌入实证", False, "模型目录文件不齐，跳过加载")
        try:
            step5_roundtrip(tmp)
        except Exception:
            record("step5.round-trip", False, "异常: " + traceback.format_exc()[-500:])
    step6_wheels_check(versions)

    out = LOG_DIR / "t01_spike_evidence_2026-08-31.json"
    out.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    fails = [r for r in results if r["result"] == "FAIL"]
    print(f"=== T01 spike 结束: {len(results) - len(fails)} PASS / {len(fails)} FAIL -> {out} ===")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
