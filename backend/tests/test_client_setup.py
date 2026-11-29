"""C/S 客户端安装包端点测试（2026-09-19，个人设置页下载入口）。

- info：部署态 available=True + filename/version/size_bytes；缺失态 available=False；
- download：部署态 200 + Content-Disposition attachment + 字节数与实际一致；
  缺失态 404/40401；
- 免鉴权：不带 Bearer 直接可访问（下载由锚点发起无 JWT）。

路径解析走 M10_CLIENT_SETUP 环境变量指向 scratch 临时文件（不依赖
desktop/release 真实产物，避免测试环境未构建时误判）；用 monkeypatch
逐用例设置/清除，不动真实环境变量。
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings

SCRATCH_SETUP = "M10Agent-Client-Setup-9.9.9-test.exe"
SCRATCH_BYTES = b"MZ" + b"x" * 1024


@pytest.fixture()
def scratch_setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    p = tmp_path / SCRATCH_SETUP
    p.write_bytes(SCRATCH_BYTES)
    monkeypatch.setenv("M10_CLIENT_SETUP", str(p))
    return p


@pytest.fixture()
def no_setup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("M10_CLIENT_SETUP", raising=False)
    # desktop/release 与 client/ 目录由构建产物决定：测试机若存在真安装包，
    # 仍会命中 available=True。此用例只断言「不抛 500」，available 取环境实况。
    monkeypatch.setattr("app.api.v1.client_setup._REPO_ROOT", tmp_path_nonexistent())


def tmp_path_nonexistent() -> Path:
    return Path("__definitely_missing_root__")


class TestClientSetupInfo:
    def test_info_deployed(self, client: TestClient, scratch_setup: Path):
        r = client.get("/api/v1/client-setup")
        assert r.status_code == 200
        body = r.json()
        assert body["code"] == 0
        d = body["data"]
        assert d["available"] is True
        assert d["filename"] == SCRATCH_SETUP
        assert d["version"] == "9.9.9-test"
        assert d["size_bytes"] == len(SCRATCH_BYTES)
        # 软件更新卡两项新口径：安装包生成时间 + 服务器版本（与 /health 同源）
        assert isinstance(d["built_at"], str) and d["built_at"].endswith("Z")
        assert d["server_version"] == settings.app_version

    def test_info_built_at_tracks_file_mtime(self, client: TestClient, scratch_setup: Path):
        """built_at 就是 exe 的 mtime：固定一个已知时刻，断言换算后一致（UTC 带 Z）。"""
        stamp = datetime(2026, 10, 16, 4, 47, 33, tzinfo=timezone.utc)
        os.utime(scratch_setup, (stamp.timestamp(), stamp.timestamp()))
        d = client.get("/api/v1/client-setup").json()["data"]
        assert d["built_at"] == "2026-10-16T04:47:33.000Z"

    def test_info_no_auth_required(self, client: TestClient):
        r = client.get("/api/v1/client-setup")
        assert r.status_code == 200

    def test_info_missing_env_only(self, client: TestClient, no_setup):
        r = client.get("/api/v1/client-setup")
        assert r.status_code == 200
        assert r.json()["code"] == 0
        # 未部署也不缺键：前端按 available 隐藏整卡，但字段形状恒一致
        d = r.json()["data"]
        assert set(("available", "filename", "size_bytes", "version", "built_at", "server_version")) <= set(d)
        if not d["available"]:
            assert d["built_at"] is None
        assert d["server_version"] == settings.app_version


class TestSetupVersionOrdering:
    """P2-9：同目录多包取「语义化版本」最新——字典序会把 1.4.9 排在 1.4.10 之后。"""

    def test_resolve_picks_semantically_newest(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
        from app.api.v1.client_setup import _resolve_setup

        release = tmp_path / "desktop" / "release"
        release.mkdir(parents=True)
        # 旧包 mtime 反而更新：证明选中的是版本号而不是文件时间
        for name, stamp in (("M10Agent-Client-Setup-1.4.10.exe", 1_000),
                            ("M10Agent-Client-Setup-1.4.9.exe", 2_000)):
            p = release / name
            p.write_bytes(b"MZ")
            os.utime(p, (stamp, stamp))
        monkeypatch.delenv("M10_CLIENT_SETUP", raising=False)
        monkeypatch.setattr("app.api.v1.client_setup._REPO_ROOT", tmp_path)
        assert _resolve_setup().name == "M10Agent-Client-Setup-1.4.10.exe"

    def test_version_key_is_numeric_tuple(self):
        from app.api.v1.client_setup import _setup_version

        assert _setup_version("M10Agent-Client-Setup-1.4.10.exe") > _setup_version(
            "M10Agent-Client-Setup-1.4.9.exe")
        assert _setup_version("M10Agent-Client-Setup-9.9.9-test.exe") == (9, 9, 9)


class TestClientSetupDownload:
    def test_download_deployed(self, client: TestClient, scratch_setup: Path):
        r = client.get("/api/v1/client-setup/download")
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("application/octet-stream")
        assert "attachment" in r.headers["content-disposition"]
        assert SCRATCH_SETUP in r.headers["content-disposition"]
        assert r.content == SCRATCH_BYTES

    def test_download_missing_returns_40401(self, client: TestClient, no_setup):
        r = client.get("/api/v1/client-setup/download")
        assert r.status_code == 404
        assert r.json()["code"] == 40401

    def test_download_no_auth_required(self, client: TestClient, scratch_setup: Path):
        r = client.get("/api/v1/client-setup/download")
        assert r.status_code == 200
