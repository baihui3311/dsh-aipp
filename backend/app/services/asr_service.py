"""语音转写 ASR 服务（2026-10-17 录音入口）：本地 faster-whisper（ctranslate2
运行时，无 torch 依赖——规避实例 torch c10.dll 损坏雷区，与 kb_embedding 护栏
互不相干）。

- 模型懒加载：首用自动下载（HF 缓存）+ 进程级单例 + 双检锁；加载失败经
  transcribe 结构化返回（endpoint 映射 50001）
- transcribe：bytes → 临时文件（扩展名保真供容器嗅探）→ model.transcribe
  （vad_filter 滤静音段）→ 分段文本拼接
- 纯 CPU int8 口径（settings.asr_*），单次调用线程内串行（模型对象线程安全
  为只读推理，FastAPI 线程池并发下各自推理互不共享可变状态）
"""
from __future__ import annotations

import logging
import os
import re
import tempfile
import threading
import time
from typing import Any, Dict

from app.core.config import settings

logger = logging.getLogger(__name__)

_load_lock = threading.Lock()
_model: Any = None


class AsrError(Exception):
    """转写失败（模型加载/解码/推理），message 为脱敏文案。"""


def _get_model() -> Any:
    global _model
    if _model is None:
        with _load_lock:
            if _model is None:
                try:
                    from faster_whisper import WhisperModel
                except ImportError as exc:
                    raise AsrError("faster-whisper 未安装") from exc
                t0 = time.monotonic()
                try:
                    _model = WhisperModel(
                        settings.asr_model_size,
                        device=settings.asr_device,
                        compute_type=settings.asr_compute_type,
                    )
                except Exception as exc:  # 模型下载/加载失败（网络/磁盘/格式）
                    raise AsrError("语音模型加载失败") from exc
                logger.info(
                    "ASR 模型加载完成：size=%s device=%s 耗时=%.1fs",
                    settings.asr_model_size, settings.asr_device,
                    time.monotonic() - t0,
                )
    return _model


def transcribe(data: bytes, ext: str = "webm") -> Dict[str, Any]:
    """音频字节 → 结构化转写结果（text/language/duration/latency）。"""
    if not data:
        raise AsrError("音频内容为空")
    t0 = time.monotonic()
    model = _get_model()
    safe_ext = re.sub(r"[^a-z0-9]", "", (ext or "webm").lower())[:8] or "webm"
    fd, tmp_path = tempfile.mkstemp(suffix=f".{safe_ext}")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        segments, info = model.transcribe(tmp_path, beam_size=1, vad_filter=True)
        text = "".join(seg.text for seg in segments).strip()
        return {
            "text": text,
            "language": getattr(info, "language", None),
            "duration_seconds": round(float(getattr(info, "duration", 0.0) or 0.0), 2),
            "latency_ms": int((time.monotonic() - t0) * 1000),
        }
    except AsrError:
        raise
    except Exception as exc:
        raise AsrError("语音转写失败") from exc
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
