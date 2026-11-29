param(
    [string]$Service = "m10agent-api",
    [string]$Nssm = "D:\M10Agent\tools\nssm.exe",
    [string]$Log = "D:\M10Agent\logs\nssm_restart_last.txt"
)
& $Nssm restart $Service 2>&1 | Out-File -Encoding ascii $Log
"exit=$LASTEXITCODE $(Get-Date -Format s)" | Out-File -Append -Encoding ascii $Log
