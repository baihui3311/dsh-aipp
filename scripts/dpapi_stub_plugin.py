"""本地开发用 pytest 插件：跨账户 DPAPI 漂移的测试替身（Administrator 上下文跑测试时必需）。

本机 DB 中预置通道/数据源密文由 LocalSystem 账户加密（2026-09-04 v2.0 安装所致），
Administrator 测试进程无法解密（跨账户 DPAPI 漂移，iter10 挂账 #1 的现行表现；
A 案 NSSM 服务改 Administrator 账户落地后本插件可弃用）。
策略：真实 DPAPI 优先（测试进程内 protect→unprotect 往返成立，凭据保真），
真实解密失败（跨账户密文）时回退到 JSON 形状的假明文（datasource/mcp 解密侧
均做 json.loads，假明文必须是合法 JSON），仅用于本地测试，不改变任何库内数据。

用法（仓库根执行）：PYTHONPATH=scripts backend/m10agent-venv/Scripts/python -m pytest -p dpapi_stub_plugin <目标测试>
"""
import sys

_FAKE_JSON = (
    '{"host":"localhost","port":1433,"database":"stub","auth_type":"sql",'
    '"username":"stub","password":"stub-pw","api_key":"stub-key","auth":{}}'
).encode("utf-8")
_FAKE_B64 = "c3R1Yi1jaXBoZXJ0ZXh0"  # base64("stub-ciphertext")


def _patch() -> None:
    from app.core import dpapi as _dpapi

    _real_protect = _dpapi.protect
    _real_unprotect = _dpapi.unprotect

    def protect(plain):
        try:
            return _real_protect(plain)
        except Exception:  # noqa: BLE001 —— 仅测试进程内兜底
            return _FAKE_B64

    def unprotect(b64):
        try:
            return _real_unprotect(b64)
        except Exception:  # noqa: BLE001 —— 跨账户密文回退假明文
            return _FAKE_JSON

    _dpapi.protect = protect
    _dpapi.unprotect = unprotect
    for name, mod in list(sys.modules.items()):
        if not name.startswith("app."):
            continue
        if hasattr(mod, "unprotect"):
            mod.unprotect = unprotect
        if hasattr(mod, "protect"):
            mod.protect = protect


def pytest_configure(config) -> None:
    _patch()
