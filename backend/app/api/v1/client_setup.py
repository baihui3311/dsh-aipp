"""C/S 客户端安装包下载端点（2026-09-19，个人设置页底部下载入口）。

- GET /client-setup：安装包信息 {available, filename, size_bytes, version, built_at,
  server_version}；未部署时 available=false（前端隐藏入口，不报错）。
  built_at＝安装包 mtime（何时出的包），server_version＝本服务器 app_version
  （与 /health 同源，设置页「软件更新」卡两处显示共用一个口径）。
- GET /client-setup/download：FileResponse 流式下发安装包；缺失 → 40401。

免鉴权：下载由浏览器锚点/安装器发起，无法携带 Bearer；安装包为公开产品
物料（非业务数据），与 /health 同级放行。限流中间件仅对携带 Bearer 的
请求计数，匿名下载不进桶。

路径解析（首个命中者生效）：
1. 环境变量 M10_CLIENT_SETUP 显式指定安装包文件；
2. 仓库/安装根 desktop/release/M10Agent-Client-Setup-*.exe（开发仓）；
3. 安装根 client/M10Agent-Client-Setup-*.exe（离线包部署形态，
   deploy/build_package.ps1 将安装包复制到 <InstallDir>/client/）。
多命中取语义化版本最大者（不是文件名字典序——1.4.9 会错排到 1.4.10 之后，P2-9）。
"""
from __future__ import annotations

import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from fastapi import APIRouter
from fastapi.responses import FileResponse

from app.core.config import settings
from app.core.errors import BizError, BizCode
from app.schemas.common import iso_z, ok

router = APIRouter(prefix="/client-setup", tags=["client-setup"])

_SETUP_RE = re.compile(r"^M10Agent-Client-Setup-(.+)\.exe$", re.IGNORECASE)

_REPO_ROOT = Path(__file__).resolve().parents[4]


def _setup_version(name: str) -> tuple:
    """安装包文件名的语义化版本键（P2-9）：字典序在 1.4.9 vs 1.4.10 会选错旧包。"""
    m = _SETUP_RE.match(name)
    nums = [int(x) for x in re.findall(r"\d+", m.group(1))[:3]] if m else []
    return tuple(nums + [0] * (3 - len(nums)))


def _resolve_setup() -> Optional[Path]:
    explicit = os.environ.get("M10_CLIENT_SETUP", "").strip()
    if explicit:
        p = Path(explicit)
        return p if p.is_file() else None
    for search_dir in (_REPO_ROOT / "desktop" / "release", _REPO_ROOT / "client"):
        hits = sorted(
            (f for f in search_dir.glob("M10Agent-Client-Setup-*.exe") if f.is_file()),
            key=lambda f: (_setup_version(f.name), f.stat().st_mtime),
        )
        if hits:
            return hits[-1]
    return None


@router.get("", summary="C/S 客户端安装包信息（免鉴权）")
def client_setup_info():
    p = _resolve_setup()
    if p is None:
        return ok(
            {
                "available": False,
                "filename": None,
                "size_bytes": None,
                "version": None,
                "built_at": None,
                "server_version": settings.app_version,
            }
        )
    m = _SETUP_RE.match(p.name)
    st = p.stat()
    return ok(
        {
            "available": True,
            "filename": p.name,
            "size_bytes": st.st_size,
            "version": m.group(1) if m else None,
            # 安装包生成时间＝exe 的 mtime（electron-builder 落盘即此值；打包脚本只做
            # 同内容拷贝，不改 mtime），供设置页「软件更新」卡显示"这份包是什么时候出的"
            "built_at": iso_z(datetime.fromtimestamp(st.st_mtime, tz=timezone.utc)),
            # 服务端自身版本＝该服务器"最新版"口径（与 /health 同源，两处显示不打架）
            "server_version": settings.app_version,
        }
    )


@router.get("/download", summary="下载 C/S 客户端安装包（免鉴权）")
def client_setup_download() -> FileResponse:
    p = _resolve_setup()
    if p is None:
        raise BizError(BizCode.NOT_FOUND, "安装包未部署，请联系管理员", http_status=404)
    return FileResponse(
        path=p,
        media_type="application/octet-stream",
        filename=p.name,
        content_disposition_type="attachment",
    )
