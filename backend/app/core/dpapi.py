"""Windows DPAPI 封装（迭代 3 / D3-2）：ctypes 直调 crypt32.dll，CurrentUser 作用域。

背景与约束：
- backend/wheels/ 已核实无 pywin32，离线零新增依赖铁律下采用 ctypes 方案；
- 作用域=CurrentUser（不传 CRYPTPROTECT_LOCAL_MACHINE）：NSSM 服务 m10agent-api
  服务账户=本机 Administrator 会话，与 init_db.py 种子加密执行账户同一人，
  加密/解密同一用户主密钥，服务重启可解（验收 A1⑤）；
- 已知缺口：凡涉及凭据写入的维护操作（init_db 播种/编辑重置密码）必须以
  NSSM 服务相同账户执行，否则密文不可解（需用服务账户重跑 init_db.py 重置）。

红线：密钥材料（明文/密文原文）不落地、不进日志、不进异常 message；
解密失败仅抛出带 Win32 错误码的 DpapiError。

跨平台口径（2026-09-04 P1-30）：WinDLL 绑定仅在 Windows 建立；Linux（Gitee Go
CI import smoke）保证模块可导入，protect/unprotect 调用时抛 DpapiError——
生产运行面（Windows）行为零变更。
"""
from __future__ import annotations

import base64
import ctypes
import sys
from ctypes import wintypes

__all__ = ["protect", "unprotect", "DpapiError"]


class DpapiError(Exception):
    """DPAPI 调用失败。message 只含 Win32 错误码，绝不含明文/密文/密钥材料。"""


class _DATA_BLOB(ctypes.Structure):
    """crypt32 DATA_BLOB 结构（CRYPTOAPI_BLOB）。"""

    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]


if sys.platform == "win32":
    _crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
else:
    # 非 Windows：不建立绑定（ctypes 无 WinDLL），调用层统一抛 DpapiError
    _crypt32 = None
    _kernel32 = None

if _crypt32 is not None:
    _CryptProtectData = _crypt32.CryptProtectData
    _CryptProtectData.argtypes = [
        ctypes.POINTER(_DATA_BLOB),  # pDataIn
        wintypes.LPCWSTR,            # szDataDescr
        ctypes.c_void_p,             # pOptionalEntropy
        ctypes.c_void_p,             # pvReserved
        ctypes.c_void_p,             # pPromptStruct
        wintypes.DWORD,              # dwFlags（0 = CurrentUser，不传 CRYPTPROTECT_LOCAL_MACHINE）
        ctypes.POINTER(_DATA_BLOB),  # pDataOut（调用方负责 LocalFree）
    ]
    _CryptProtectData.restype = wintypes.BOOL

    _CryptUnprotectData = _crypt32.CryptUnprotectData
    _CryptUnprotectData.argtypes = [
        ctypes.POINTER(_DATA_BLOB),
        ctypes.c_void_p,             # ppszDataDescr
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_DATA_BLOB),
    ]
    _CryptUnprotectData.restype = wintypes.BOOL

    _kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    _kernel32.LocalFree.restype = ctypes.c_void_p
else:
    _CryptProtectData = None
    _CryptUnprotectData = None


def _require_windows() -> None:
    """非 Windows 平台调用闸：绝不静默失败（密文体系只在 Windows 语义下成立）。"""
    if _CryptProtectData is None:
        raise DpapiError("DPAPI 仅支持 Windows（crypt32.dll 不存在于当前平台）")


def _blob_from_bytes(data: bytes) -> tuple:
    """bytes → DATA_BLOB。返回 (blob, buffer)，调用方须保持 buffer 引用防 GC。"""
    buf = ctypes.create_string_buffer(data, len(data))
    blob = _DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    return blob, buf


def _bytes_from_blob(blob: _DATA_BLOB) -> bytes:
    """DATA_BLOB → bytes 并立即 LocalFree 释放系统侧缓冲区。"""
    try:
        return ctypes.string_at(blob.pbData, blob.cbData)
    finally:
        _kernel32.LocalFree(blob.pbData)


def protect(plain: bytes) -> str:
    """加密字节串 → base64 密文（CurrentUser 作用域）。

    仅同一 Windows 用户可解密；服务账户重跑/换账户执行将导致密文不可解。
    """
    _require_windows()
    if not isinstance(plain, (bytes, bytearray)) or len(plain) == 0:
        raise ValueError("protect 输入必须为非空 bytes")
    in_blob, _buf = _blob_from_bytes(bytes(plain))
    out_blob = _DATA_BLOB()
    if not _CryptProtectData(
        ctypes.byref(in_blob), None, None, None, None, 0, ctypes.byref(out_blob)
    ):
        raise DpapiError(f"CryptProtectData 失败，Win32 错误码={ctypes.get_last_error()}")
    return base64.b64encode(_bytes_from_blob(out_blob)).decode("ascii")


def unprotect(b64: str) -> bytes:
    """base64 密文 → 解密字节串。失败抛 DpapiError（message 不含密文/明文）。"""
    try:
        raw = base64.b64decode(b64.encode("ascii"), validate=True)
    except Exception as exc:
        raise DpapiError("密文不是合法 base64（未含原始内容）") from exc
    _require_windows()
    in_blob, _buf = _blob_from_bytes(raw)
    out_blob = _DATA_BLOB()
    if not _CryptUnprotectData(
        ctypes.byref(in_blob), None, None, None, None, 0, ctypes.byref(out_blob)
    ):
        raise DpapiError(f"CryptUnprotectData 失败，Win32 错误码={ctypes.get_last_error()}")
    return _bytes_from_blob(out_blob)


if __name__ == "__main__":
    # 往返自测：cd backend && python -m app.core.dpapi
    # 不输出明文内容，仅输出长度与一致性结论
    sample = "dpapi-roundtrip-self-test-往返".encode("utf-8")
    cipher = protect(sample)
    restored = unprotect(cipher)
    ok = restored == sample
    print(
        f"DPAPI 往返自测：{'PASS' if ok else 'FAIL'}"
        f"（明文 {len(sample)}B → 密文 {len(cipher)} 字符 → 往返一致={ok}）"
    )
    raise SystemExit(0 if ok else 1)
