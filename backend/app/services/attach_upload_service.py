"""附件实体上传落盘（2026-10-19）：单文件二进制实体上传 → 服务端暂存目录。

口径（用户拍板「只落盘给路径」）：非文本白名单文件由前端实体上传到本服务，
落盘后把服务端绝对路径写进「文件引用」附件条目，模型直接调用 read_local_file
读取（docx/doc 走服务端文本解析，见 local_file_service），不再向用户询问
本机路径。文件夹上传的目录引用轨不受影响。
"""
import re
import uuid
from datetime import datetime
from pathlib import Path

from app.core.config import REPO_ROOT, settings

# 保守文件名长度（含中文；超长截断，扩展名优先保留由截断尾部自然实现）
_FILENAME_MAX_CHARS = 120
# Windows 非法字符 + 控制字符（存储名另加 uuid 前缀，天然规避保留设备名）
_UNSAFE_CHARS_RE = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


def upload_dir() -> Path:
    """落盘根：ATTACH_UPLOAD_DIR 可覆盖绝对路径，空=REPO_ROOT/uploads（kb_files_dir 同式）。"""
    return Path(settings.attach_upload_dir) if settings.attach_upload_dir else REPO_ROOT / "uploads"


def sanitize_filename(name: str) -> str:
    """任意来源文件名 → 安全基名：剥目录段、替换非法字符、去首尾点空格（Windows 尾点尾空格非法）。"""
    name = (name or "").strip().replace("\\", "/").rsplit("/", 1)[-1]
    name = _UNSAFE_CHARS_RE.sub("_", name).strip(". ")
    return (name or "file")[:_FILENAME_MAX_CHARS]


def save_upload(data: bytes, filename: str) -> dict:
    """落盘单文件（uuid 前缀防碰撞/防穿越），返回 {path, filename, size}。

    path 为服务端绝对路径——写进附件引用条目后模型可直接以 read_local_file 读取。
    """
    safe = sanitize_filename(filename)
    month_dir = upload_dir() / datetime.now().strftime("%Y%m")
    month_dir.mkdir(parents=True, exist_ok=True)
    path = month_dir / f"{uuid.uuid4().hex[:8]}_{safe}"
    path.write_bytes(data)
    return {"path": str(path), "filename": safe, "size": len(data)}
