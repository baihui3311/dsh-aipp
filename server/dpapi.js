// Windows DPAPI 桥（CurrentUser 作用域）——与 Python dpapi.py 密文互通。
// Python: base64(CryptProtectData(JSON bytes))；Node 经 PowerShell ProtectedData
// 同用户解密（同 Windows 账户上下文即可解，与语言无关）。凭据不入日志。
import { spawnSync } from 'node:child_process'

function ps(cmd) {
  const r = spawnSync('powershell.exe',
    ['-NoProfile', '-Command', 'Add-Type -AssemblyName System.Security; ' + cmd],
    { encoding: 'utf8', windowsHide: true, timeout: 15000 })
  if (r.status !== 0 || r.stderr) throw new Error('DPAPI bridge failed (exit ' + r.status + ')')
  return String(r.stdout || '').trim()
}

// base64 密文 → 明文 Buffer（对齐 Python unprotect）
export function unprotect(b64) {
  const out = ps(`$b=[Convert]::FromBase64String('${b64}'); $p=[Security.Cryptography.ProtectedData]::Unprotect($b,$null,[Security.Cryptography.DataProtectionScope]::CurrentUser); [Console]::Out.Write([Convert]::ToBase64String($p))`)
  return Buffer.from(out, 'base64')
}

// 明文 Buffer → base64 密文（对齐 Python protect）
export function protect(plainBuf) {
  const b64in = Buffer.from(plainBuf).toString('base64')
  return ps(`$b=[Convert]::FromBase64String('${b64in}'); $p=[Security.Cryptography.ProtectedData]::Protect($b,$null,[Security.Cryptography.DataProtectionScope]::CurrentUser); [Console]::Out.Write([Convert]::ToBase64String($p))`)
}
