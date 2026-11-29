"""附件实体上传测试（2026-10-19「只落盘给路径」批次）。

覆盖：
- attach_upload_service.sanitize_filename：目录段剥离/非法字符/空名/尾点尾空格
- attach_upload_service.save_upload：落盘成功（uuid 前缀 + 内容回读一致）
- 端点：空体 40001 / 超限 40001 / 未认证 401 / 成功返回服务端绝对路径且文件可读
"""

from __future__ import annotations

from pathlib import Path
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.services import attach_upload_service

UPLOAD_URL = "/api/v1/chat/attachments/upload"


class TestSanitizeFilename:
    def test_strips_directory_segments(self):
        assert attach_upload_service.sanitize_filename("a/b/c.docx") == "c.docx"
        assert attach_upload_service.sanitize_filename("..\\evil.exe") == "evil.exe"

    def test_replaces_unsafe_chars_and_control(self):
        assert attach_upload_service.sanitize_filename('a*b?c|"d<e>.docx') == "a_b_c__d_e_.docx"
        assert attach_upload_service.sanitize_filename("x\x00y.txt") == "x_y.txt"

    def test_empty_and_dots_fall_back(self):
        assert attach_upload_service.sanitize_filename("") == "file"
        assert attach_upload_service.sanitize_filename(".. .") == "file"

    def test_trailing_dots_spaces_stripped(self):
        assert attach_upload_service.sanitize_filename("报告.docx . ") == "报告.docx"


class TestSaveUpload:
    def test_saves_with_uuid_prefix_and_roundtrip(self, tmp_path: Path, monkeypatch):
        monkeypatch.setattr(settings, "attach_upload_dir", str(tmp_path))
        result = attach_upload_service.save_upload(b"PK\x03\x04docx-bytes", "报告.docx")
        path = Path(result["path"])
        assert path.is_absolute() and path.exists()
        assert path.name.endswith("_报告.docx")
        assert path.name != "报告.docx"  # uuid 前缀
        assert path.read_bytes() == b"PK\x03\x04docx-bytes"
        assert result["filename"] == "报告.docx"
        assert result["size"] == len(b"PK\x03\x04docx-bytes")


class TestUploadEndpoint:
    def test_empty_body_40001(self, client: TestClient, demo_headers: dict):
        resp = client.post(f"{UPLOAD_URL}?filename=a.docx", content=b"", headers=demo_headers)
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001

    def test_oversize_40001(self, client: TestClient, demo_headers: dict, monkeypatch):
        monkeypatch.setattr(settings, "attach_upload_max_mb", 1)
        resp = client.post(
            f"{UPLOAD_URL}?filename=big.bin", content=b"x" * (1024 * 1024 + 1), headers=demo_headers,
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001
        assert "20MB" not in resp.json()["message"]  # 闸值随 settings 渲染

    def test_unauthorized_401(self, client: TestClient):
        resp = client.post(f"{UPLOAD_URL}?filename=a.docx", content=b"x")
        assert resp.status_code == 401

    def test_success_returns_server_path(self, client: TestClient, demo_headers: dict, tmp_path: Path, monkeypatch):
        monkeypatch.setattr(settings, "attach_upload_dir", str(tmp_path))
        payload = b"PK\x03\x04 fake docx content"
        resp = client.post(
            f"{UPLOAD_URL}?filename={quote('《文件资料管理程序》.docx')}",
            content=payload, headers=demo_headers,
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["code"] == 0
        path = Path(body["data"]["path"])
        assert path.is_absolute() and path.exists()
        assert path.suffix == ".docx"
        assert path.read_bytes() == payload
        assert body["data"]["size"] == len(payload)
