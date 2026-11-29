param(
    [string]$Local = "D:\M10Agent\restart_service.ps1"
)
$ErrorActionPreference = "Stop"
# ASCII-only on purpose: Windows PowerShell 5 reads BOM-less .ps1 as ANSI, so any
# non-ASCII comment can break parsing. Both this file and $Local must be ASCII paths.
Start-Process -FilePath "powershell.exe" -Verb RunAs -WindowStyle Hidden -ArgumentList @(
    "-NoProfile",
    "-ExecutionPolicy", "Bypass",
    "-File", $Local
)
Write-Output "elevated restart dispatched: $Local"
