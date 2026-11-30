"""知识库（本地文件夹链接）端点。

发布台形态：知识库 = 本机目录链接（name + path），支持新增/编辑/删除/失效；
`files` 列目录内文本文件（.md/.txt/.csv/.json/.log，深度≤3、上限 200），
`search` 对启用库做目录内文本全文匹配（子串、逐行，命中上限 20）。
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.database import utcnow
from app.core.deps import CurrentUser, get_current_user, get_db
from app.core.errors import BizCode, BizError
from app.schemas.common import ok

router = APIRouter(prefix="/kb/folders", tags=["kb-folders"])

TEXT_EXTS = {".md", ".txt", ".csv", ".json", ".log"}
MAX_FILES = 200
MAX_DEPTH = 3
MAX_HITS = 20


class FolderIn(BaseModel):
    """新建/编辑入参（编辑时全字段可选=部分更新）。"""

    name: Optional[str] = Field(default=None, min_length=1, max_length=100)
    path: Optional[str] = Field(default=None, min_length=1, max_length=500)
    enabled: Optional[bool] = None


class FolderSearchIn(BaseModel):
    """检索入参（子串匹配，忽略大小写）。"""

    query: str = Field(min_length=1, max_length=200)


_KEYS = ("id", "tenant_id", "name", "path", "enabled", "created_at", "updated_at")


def _get_folder(db: Session, tenant_id: int, folder_id: int) -> dict:
    row = db.execute(
        text("SELECT id, tenant_id, name, path, enabled, created_at, updated_at "
             "FROM kb_folder WHERE id = :fid AND tenant_id = :tid"),
        {"fid": folder_id, "tid": tenant_id},
    ).fetchone()
    if row is None:
        raise BizError(BizCode.NOT_FOUND, "知识库（文件夹链接）不存在", 404)
    return dict(zip(_KEYS, row))


def _validate_path(path: str) -> str:
    p = (path or "").strip().strip('"')
    if not p:
        raise BizError(BizCode.PARAM_INVALID, "文件夹路径不能为空")
    if not os.path.isdir(p):
        raise BizError(BizCode.PARAM_INVALID, f"文件夹不存在或不可访问：{p}")
    return p


def _walk_text_files(root: str) -> list[dict]:
    out: list[dict] = []
    base = Path(root)
    stack = [(base, 0)]
    while stack and len(out) < MAX_FILES:
        cur, depth = stack.pop()
        try:
            entries = sorted(cur.iterdir(), key=lambda e: e.name.lower())
        except OSError:
            continue
        for e in entries:
            if len(out) >= MAX_FILES:
                break
            if e.is_dir():
                if depth < MAX_DEPTH:
                    stack.append((e, depth + 1))
                continue
            if e.suffix.lower() in TEXT_EXTS:
                try:
                    size = e.stat().st_size
                except OSError:
                    size = 0
                out.append({"file": str(e.relative_to(base)), "size": size, "ext": e.suffix.lower()})
    return out


@router.get("", summary="文件夹链接列表")
def list_folders(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)) -> dict:
    rows = db.execute(
        text("SELECT id, name, path, enabled, created_at, updated_at "
             "FROM kb_folder WHERE tenant_id = :tid ORDER BY id"),
        {"tid": user.tenant_id},
    ).fetchall()
    keys = ("id", "name", "path", "enabled", "created_at", "updated_at")
    items = [dict(zip(keys, r)) for r in rows]
    for it in items:
        it["file_count"] = (
            len(_walk_text_files(it["path"])) if it["enabled"] and os.path.isdir(it["path"]) else None
        )
    return ok({"items": items, "total": len(items)})


@router.get("/drives", summary="本机盘符列表（Windows）")
def list_drives() -> dict:
    drives = []
    for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
        d = letter + ":\\"
        if os.path.exists(d):
            drives.append(d)
    return ok({"items": drives, "total": len(drives)})


@router.get("/browse", summary="浏览目录（path 空则返回盘符；仅子目录）")
def browse_folders(path: str = "", user: CurrentUser = Depends(get_current_user)) -> dict:
    if not path.strip():
        drives = []
        for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
            d = letter + ":\\"
            if os.path.exists(d):
                drives.append(d)
        return ok({"path": "", "items": [{"name": d, "path": d} for d in drives], "parent": None})
    p = path.strip().strip('"')
    if not os.path.isdir(p):
        raise BizError(BizCode.PARAM_INVALID, f"目录不存在或不可访问：{p}")
    parent = str(Path(p).parent) if Path(p).parent != Path(p) else None
    dirs: list[dict] = []
    try:
        for e in sorted(Path(p).iterdir(), key=lambda e: e.name.lower()):
            if e.is_dir():
                dirs.append({"name": e.name, "path": str(e)})
                if len(dirs) >= 300:
                    break
    except OSError:
        pass
    return ok({"path": p, "items": dirs, "parent": parent})


@router.post("", summary="新增文件夹链接（路径必须为本机已存在目录）")
def create_folder(
    payload: FolderIn,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> dict:
    name = (payload.name or "").strip()
    if not name:
        raise BizError(BizCode.PARAM_INVALID, "名称不能为空")
    path = _validate_path(payload.path or "")
    dup = db.execute(
        text("SELECT id FROM kb_folder WHERE tenant_id = :tid AND name = :nm"),
        {"tid": user.tenant_id, "nm": name},
    ).fetchone()
    if dup:
        raise BizError(BizCode.UNIQUE_CONFLICT, f"知识库名称已存在：{name}")
    enabled = 1 if payload.enabled is not False else 0
    now = utcnow()
    cur = db.execute(
        text("INSERT INTO kb_folder (tenant_id, name, path, enabled, created_at, updated_at) "
             "VALUES (:tid, :nm, :pa, :en, :ca, :ua)"),
        {"tid": user.tenant_id, "nm": name, "pa": path, "en": enabled, "ca": now, "ua": now},
    )
    db.commit()
    return ok({"id": cur.lastrowid, "name": name, "path": path, "enabled": bool(enabled)})


@router.put("/{folder_id}", summary="编辑文件夹链接（部分更新；改路径重新校验目录）")
def update_folder(
    folder_id: int,
    payload: FolderIn,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> dict:
    cur_row = _get_folder(db, user.tenant_id, folder_id)
    name = (payload.name or "").strip() if payload.name is not None else cur_row["name"]
    if not name:
        raise BizError(BizCode.PARAM_INVALID, "名称不能为空")
    dup = db.execute(
        text("SELECT id FROM kb_folder WHERE tenant_id = :tid AND name = :nm AND id <> :fid"),
        {"tid": user.tenant_id, "nm": name, "fid": folder_id},
    ).fetchone()
    if dup:
        raise BizError(BizCode.UNIQUE_CONFLICT, f"知识库名称已存在：{name}")
    path = _validate_path(payload.path.strip()) if payload.path is not None else cur_row["path"]
    enabled = cur_row["enabled"] if payload.enabled is None else (1 if payload.enabled else 0)
    db.execute(
        text("UPDATE kb_folder SET name = :nm, path = :pa, enabled = :en, updated_at = :ua "
             "WHERE id = :fid AND tenant_id = :tid"),
        {"nm": name, "pa": path, "en": enabled, "ua": utcnow(), "fid": folder_id, "tid": user.tenant_id},
    )
    db.commit()
    return ok({"id": folder_id, "name": name, "path": path, "enabled": bool(enabled)})


@router.delete("/{folder_id}", summary="删除文件夹链接（只删链接行，不动文件夹内容）")
def delete_folder(
    folder_id: int,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> dict:
    _get_folder(db, user.tenant_id, folder_id)
    db.execute(
        text("DELETE FROM kb_folder WHERE id = :fid AND tenant_id = :tid"),
        {"fid": folder_id, "tid": user.tenant_id},
    )
    db.commit()
    return ok({"id": folder_id, "deleted": True})


@router.get("/{folder_id}/files", summary="浏览文件夹内文本文件（失效库禁止浏览）")
def list_files(
    folder_id: int,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> dict:
    row = _get_folder(db, user.tenant_id, folder_id)
    if not row["enabled"]:
        raise BizError(40903, "该知识库已失效，请先启用后再浏览")
    files = _walk_text_files(row["path"])
    return ok({"path": row["path"], "items": files, "total": len(files)})


@router.post("/{folder_id}/search", summary="检索测试：目录内 .md/.txt/.csv/.json/.log 全文子串匹配")
def search_folder(
    folder_id: int,
    payload: FolderSearchIn,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> dict:
    row = _get_folder(db, user.tenant_id, folder_id)
    if not row["enabled"]:
        raise BizError(40903, "该知识库已失效，请先启用后再检索")
    q = payload.query.strip()
    hits: list[dict] = []
    base = Path(row["path"])
    for f in _walk_text_files(row["path"]):
        fp = base / f["file"]
        try:
            with open(fp, "r", encoding="utf-8", errors="ignore") as fh:
                for line_no, line in enumerate(fh, 1):
                    if q.lower() in line.lower():
                        hits.append({"file": f["file"], "line_no": line_no, "line": line.strip()[:300]})
                        if len(hits) >= MAX_HITS:
                            break
        except OSError:
            continue
        if len(hits) >= MAX_HITS:
            break
    return ok({"query": q, "items": hits, "total": len(hits)})
