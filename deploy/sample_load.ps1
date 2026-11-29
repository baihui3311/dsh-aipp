$ErrorActionPreference = 'SilentlyContinue'
$cores = [Environment]::ProcessorCount
$py = Get-Process python | Sort-Object WorkingSet64 -Descending | Select-Object -First 3
foreach ($p in $py) {
  $ports = (Get-NetTCPConnection -State Listen -OwningProcess $p.Id | Select-Object -ExpandProperty LocalPort | Sort-Object -Unique) -join ','
  Write-Output ("pid=" + $p.Id + " wsMB=" + [math]::Round($p.WorkingSet64 / 1MB) + " listen=" + $ports)
}
for ($i = 0; $i -lt 5; $i++) {
  $uv = Get-Process python | Sort-Object WorkingSet64 -Descending | Select-Object -First 1
  $pp = Get-CimInstance Win32_PerfFormattedData_PerfProc_Process -Filter "ProcessId=$($uv.Id)"
  $cpu = 0
  if ($pp) { $cpu = [math]::Round($pp.PercentProcessorTime / ($cores * 100)) }
  $allConn = (Get-NetTCPConnection -State Established | Where-Object { $_.RemotePort -ne 3389 } | Measure-Object).Count
  Write-Output ("t=$i pid=" + $uv.Id + " cpu=" + $cpu + "% wsMB=" + [math]::Round($uv.WorkingSet64 / 1MB) + " est_conn=" + $allConn)
  Start-Sleep 8
}
