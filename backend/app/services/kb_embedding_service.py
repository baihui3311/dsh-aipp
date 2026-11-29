"""嵌入服务封装（迭代 7 / T03，D7-17 全量）。

口径要点：
- 懒加载单例：模块级 embedding_service 持有 _model=None，首次 embed/status 详检
  时才 SentenceTransformer(model_dir)（N8 启动不阻塞，懒执行传统对齐）；加载失败
  缓存失败态与异常摘要（status='load_failed'），不反复重试——每次 status 查询
  重探目录但模型对象不重复实例化
- 就绪三态：not_downloaded（模型目录缺失或关键文件不全——校验 config.json +
  tokenizer 文件 + 权重文件 safetensors/pytorch_model.bin 存在性）/ ready /
  load_failed（含 error 摘要）；check_ready() 供系统状态接口与管道前置判定消费
- 推理：model.encode(texts, batch_size=kb_embed_batch_size(32),
  normalize_embeddings=True, show_progress_bar=False)（库内 L2 归一化与 D7-14①
  等价，取库实现），CPU 线程数默认（torch 自取，不干预）；返回前 astype('<f4')
- 序列化：np.asarray(vec, dtype='<f4').tobytes() 小端字节序恒 4096 字节
  （1024 维×4B，A1① 机器断言）；维度断言 shape[1]==1024 否则 RuntimeError
  （防模型目录指错，D7-17⑤）
- 模型目录：settings.kb_embedding_model_dir 空=REPO_ROOT/models/bge-m3
  （KB_EMBEDDING_MODEL_DIR 可覆盖绝对路径，D7-17④；目录 gitignore，不进 git 不进 pip）
- 本地加载：local_files_only=True——模型不进 pip 不联 HuggingFace（T01 spike
  ModelScope 镜像下载口径，数据不出内网 D7-1）
"""
from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.core.config import REPO_ROOT, settings

logger = logging.getLogger(__name__)

__all__ = ["EmbeddingService", "EmbeddingNotReadyError", "embedding_service"]

EMBEDDING_DIMS = 1024                 # bge-m3 维度（D7-17⑤ 断言口径）
EMBEDDING_BYTES = EMBEDDING_DIMS * 4  # float32 小端恒 4096 字节（A1①）
MODEL_NAME = "bge-m3"

# 就绪探测关键文件（D7-17②：config.json + tokenizer 文件 + 权重文件存在性）
_CONFIG_FILE = "config.json"
_TOKENIZER_FILES = ("tokenizer.json", "tokenizer_config.json")
_WEIGHT_FILES = ("model.safetensors", "pytorch_model.bin")


class EmbeddingNotReadyError(RuntimeError):
    """模型未就绪时调用 embed 抛出（管道前置 check_ready 判定，此异常属防御分支）。"""


class EmbeddingService:
    """bge-m3 嵌入服务（懒加载单例；线程安全加载——管道线程与请求线程并发触发仅一份实例化）。"""

    def __init__(self) -> None:
        self._model: Any = None
        self._load_error: Optional[str] = None
        self._lock = threading.Lock()

    # ------------------------------------------------------------------
    # 模型目录与就绪探测
    # ------------------------------------------------------------------

    def model_dir(self) -> Path:
        """模型目录（settings.kb_embedding_model_dir 空=REPO_ROOT/models/bge-m3，D7-17④）。"""
        configured = (settings.kb_embedding_model_dir or "").strip()
        return Path(configured) if configured else REPO_ROOT / "models" / MODEL_NAME

    def _files_complete(self) -> bool:
        """目录关键文件探测（每次 status 查询重探，不缓存——目录移除/恢复即时反映）。"""
        directory = self.model_dir()
        if not directory.is_dir():
            return False
        if not (directory / _CONFIG_FILE).is_file():
            return False
        if not any((directory / name).is_file() for name in _TOKENIZER_FILES):
            return False
        return any((directory / name).is_file() for name in _WEIGHT_FILES)

    def _ensure_loaded(self) -> None:
        """懒加载（首次 embed/status 详检触发）；失败缓存摘要不反复重试（D7-17①）。

        KB_EMBEDDING_ENABLED=false（2026-10-17 部署护栏）：torch 环境损坏的机器上
        import 触发 c10.dll 半初始化可致进程硬崩（无优雅退出、NSSM 拉起循环），
        此开关直接跳过导入恒走关键词降级，error 摘要如实标注禁用来源。
        """
        if self._model is not None or self._load_error is not None:
            return
        with self._lock:
            if self._model is not None or self._load_error is not None:
                return
            if not settings.kb_embedding_enabled:
                self._load_error = "嵌入已按配置禁用（KB_EMBEDDING_ENABLED=false），检索走关键词降级"
                logger.warning("嵌入模型加载跳过：%s", self._load_error)
                return
            directory = self.model_dir()
            try:
                from sentence_transformers import SentenceTransformer

                self._model = SentenceTransformer(
                    str(directory), device="cpu", local_files_only=True
                )
                logger.info("嵌入模型加载完成（%s）", directory)
            except Exception as exc:  # noqa: BLE001 —— 加载失败缓存失败态与异常摘要
                self._load_error = f"{type(exc).__name__}: {exc}"[:300]
                logger.exception("嵌入模型加载失败（%s，缓存 load_failed 不再重试）", directory)

    # ------------------------------------------------------------------
    # 就绪三态（D7-17②）
    # ------------------------------------------------------------------

    def status(self) -> Dict[str, Any]:
        """就绪三态详检（每次调用重探目录；模型对象不重复实例化）。

        返回 {"status": ready|not_downloaded|load_failed, "model", "dims", "error"}，
        与 §7.6 system/status knowledge.embedding_model 区块契约同构（stats 侧 T04 消费）。
        """
        result: Dict[str, Any] = {
            "status": "not_downloaded",
            "model": MODEL_NAME,
            "dims": EMBEDDING_DIMS,
            "error": None,
        }
        if not self._files_complete():
            return result
        if self._model is None and self._load_error is None:
            self._ensure_loaded()
        if self._model is not None:
            result["status"] = "ready"
        else:
            result["status"] = "load_failed"
            result["error"] = self._load_error
        return result

    def check_ready(self) -> bool:
        """管道前置判定：就绪=True（触发懒加载；目录缺失/加载失败=False）。"""
        return self.status()["status"] == "ready"

    # ------------------------------------------------------------------
    # 推理（D7-17③⑤ / D7-14①）
    # ------------------------------------------------------------------

    def embed(self, texts: List[str]) -> List[bytes]:
        """文本列表 → L2 归一化小端 float32 字节序列（每条恒 4096 字节）。

        batch=kb_embed_batch_size(32)；1024 维断言（防模型目录指错）；
        模型未就绪 → EmbeddingNotReadyError（正常路径由管道 check_ready 前置拦截）。
        """
        if not texts:
            return []
        if not self.check_ready():
            raise EmbeddingNotReadyError(f"嵌入模型未就绪：{self.status()['status']}")
        import numpy as np

        vectors = self._model.encode(
            list(texts),
            batch_size=settings.kb_embed_batch_size,
            normalize_embeddings=True,
            show_progress_bar=False,
        )
        array = np.asarray(vectors, dtype="<f4")
        if array.ndim != 2 or array.shape[0] != len(texts) or array.shape[1] != EMBEDDING_DIMS:
            raise RuntimeError(
                f"嵌入维度断言失败：shape={getattr(array, 'shape', None)}，"
                f"期望 ({len(texts)}, {EMBEDDING_DIMS})（模型目录指错？）"
            )
        blobs = [array[index].tobytes() for index in range(array.shape[0])]
        for blob in blobs:
            assert len(blob) == EMBEDDING_BYTES, f"嵌入字节数断言失败：{len(blob)}"
        return blobs

    # ------------------------------------------------------------------
    # 测试接缝
    # ------------------------------------------------------------------

    def reset_for_tests(self) -> None:
        """重置加载态（pytest 隔离用；不卸载已占内存，仅清引用与失败缓存）。"""
        with self._lock:
            self._model = None
            self._load_error = None


# 模块级单例（D7-17①；管道与系统状态接口共用）
embedding_service = EmbeddingService()
