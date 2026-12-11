# M10 Publisher reachability doctor - 4-layer verdict chain (field report
# 2026-12-11 "backend running but panel says unreachable").
#
# Layers:
#   L1 process  : is anything listening on the port; whose process; parent
#                 process (console-owned processes die via CTRL_C_EVENT);
#                 app db present (the 12-11 incident lost the whole dir)
#   L2 service  : /health JSON identity + latency vs the panel's 4s probe
#                 budget; GET / contains "M10"; beacon fallback works
#   L3 assembly : CORS echo for a loopback origin; per-profile plugin shell
#                 version (pre-0.1.21 shells have no panel at all)
#   L4 env      : system proxy bypass for loopback; HKCU autostart entry
#
# Usage:
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\m10_doctor.ps1
#     [-Port 8010] [-Origin http://127.0.0.1:1273] [-InstallDir D:\M10-Publisher]
#
# Exit code: 0 = all PASS/INFO, 1 = at least one FAIL. ASCII-only on purpose
# (PS 5.1 reads no-BOM UTF-8 as ANSI/GBK on CJK locales; field-tested trap).
param(
  [int]$Port = 8010,
  [string]$Origin = "",
  [string]$InstallDir = "D:\M10-Publisher"
)
$ErrorActionPreference = "Continue"
$script:fails = 0

function Verdict($id, $ok, $msg) {
  $tag = if ($ok) { "PASS" } else { "FAIL"; $script:fails++ }
  Write-Host ("[$id] $tag  $msg")
}

function Info($id, $msg) { Write-Host ("[$id] INFO  $msg") }

Write-Host "--- L1 process / listener ---"

$conn = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
if ($conn) {
  $pidToUse = $conn.OwningProcess
  $proc = Get-Process -Id $pidToUse -ErrorAction SilentlyContinue
  Verdict "L1-a" $true ("listening on $Port, pid=$pidToUse, image=" + ($proc.ProcessName))
  if ($proc -and $proc.ProcessName -notin @("pythonw", "python")) {
    Verdict "L1-b" $false ("port $Port is owned by " + $proc.ProcessName + " - NOT the publisher backend (occupier or wrong install)")
  }
  $cim = Get-CimInstance Win32_Process -Filter "ProcessId=$pidToUse" -ErrorAction SilentlyContinue
  if ($cim -and $cim.ParentProcessId) {
    $parent = Get-Process -Id $cim.ParentProcessId -ErrorAction SilentlyContinue
    $pname = if ($parent) { $parent.ProcessName } else { "<exited>" }
    $isDetached = ($pname -in @("pythonw", "WmiPrvSE")) -or ($pname -eq "python")
    Verdict "L1-c" $isDetached ("parent process = $pname (pid " + $cim.ParentProcessId + ")" + $(if (-not $isDetached) { " - console-owned backends get killed via CTRL_C_EVENT; start via scripts\keepalive.ps1" }))
    $cmdLine = $cim.CommandLine
    Verdict "L1-d" ($cmdLine -like "*uvicorn*") ("command line: " + $cmdLine)
  } else {
    Info "L1-c" "parent process not queryable"
  }
} else {
  Verdict "L1-a" $false "backend is NOT running (no listener on $Port) - start via scripts\keepalive.ps1"
}

$dbFile = Join-Path $InstallDir "data\m10agent.db"
Verdict "L1-e" (Test-Path $dbFile) ("app db present: $dbFile" + $(if (-not (Test-Path $dbFile)) { " - install dir or data dir lost (12-11 incident); redeploy, do NOT reinstall blindly" }))

Write-Host "--- L2 service / HTTP ---"

$healthUrl = "http://127.0.0.1:$Port/health"
$sw = [System.Diagnostics.Stopwatch]::StartNew()
try {
  $h = Invoke-RestMethod $healthUrl -TimeoutSec 8
  $sw.Stop()
  $isM10 = ($h.status -eq "ok") -and ($h.db -eq "up")
  Verdict "L2-a" $isM10 ("/health status=" + $h.status + " db=" + $h.db + " version=" + $h.version + " (" + $sw.ElapsedMilliseconds + " ms)" + $(if (-not $isM10) { " - NOT the publisher or db is down" }))
  if ($h.pid) { Info "L2-a" ("identity: pid=" + $h.pid + " uptime=" + $h.uptime_s + "s db_path=" + $h.db_path) }
  Verdict "L2-b" ($sw.ElapsedMilliseconds -lt 4000) ("probe latency " + $sw.ElapsedMilliseconds + " ms (panel aborts its probe at 8000 ms; cold start measured 3.53 s)")
} catch {
  $sw.Stop()
  Verdict "L2-a" $false ("/health unreachable: " + $_.Exception.Message)
}

try {
  $homeResp = Invoke-WebRequest "http://127.0.0.1:$Port/" -UseBasicParsing -TimeoutSec 8
  $hasM10 = ($homeResp.Content -like "*M10*")
  Verdict "L2-c" $hasM10 ("GET / -> " + $homeResp.StatusCode + ", " + $homeResp.RawContentLength + " bytes, contains 'M10' = " + $hasM10 + $(if (-not $hasM10) { " - port occupied by another service (IIS/K3Cloud)" }))
} catch {
  Verdict "L2-c" $false ("GET / failed: " + $_.Exception.Message)
}

try {
  $b = Invoke-WebRequest ("http://127.0.0.1:$Port/?beacon=" + [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()) -UseBasicParsing -TimeoutSec 8
  Verdict "L2-d" ($b.StatusCode -eq 200) ("panel fallback beacon GET /?beacon= -> " + $b.StatusCode)
} catch {
  Verdict "L2-d" $false ("beacon probe failed: " + $_.Exception.Message)
}

Write-Host "--- L3 host assembly / CORS ---"

if (-not $Origin) { $Origin = "http://127.0.0.1:" + (Get-Random -Minimum 1024 -Maximum 65535) }
try {
  $req = [System.Net.HttpWebRequest]::Create($healthUrl)
  $req.Headers.Add("Origin", $Origin)
  $req.Method = "GET"
  $resp = $req.GetResponse()
  $acao = $resp.Headers["Access-Control-Allow-Origin"]
  $cred = $resp.Headers["Access-Control-Allow-Credentials"]
  $resp.Close()
  $echo = ($acao -eq $Origin)
  Verdict "L3-a" ($echo -and $cred -eq "true") ("ACAO echoes " + $acao + " (expect " + $Origin + ")" + $(if (-not $echo) { " - CORS not configured for loopback origins; backend main.py needs allow_origin_regex" }))
} catch {
  Verdict "L3-a" $false ("CORS probe failed: " + $_.Exception.Message)
}

$profiles = Get-ChildItem (Join-Path $env:USERPROFILE ".dsh\profiles") -Directory -ErrorAction SilentlyContinue
foreach ($p in $profiles) {
  $pkgFile = Join-Path $p.FullName "node_modules\dsh-plugin-aipp\package.json"
  if (Test-Path $pkgFile) {
    try {
      # Regex instead of ConvertFrom-Json: PS 5.1 Get-Content defaults to ANSI/GBK,
      # which garbles the no-BOM UTF-8 Chinese description and breaks JSON parsing.
      $raw = Get-Content $pkgFile -Raw -Encoding UTF8
      $vm = [regex]::Match($raw, '"version"\s*:\s*"([^"]+)"')
      $pkgVersion = if ($vm.Success) { $vm.Groups[1].Value } else { "" }
      $hasClient = Test-Path (Join-Path $p.FullName "node_modules\dsh-plugin-aipp\client.js")
      $patchFile = Join-Path $p.FullName "node_modules\dsh-plugin-aipp\cordis.patch.yml"
      $hasPatch = Test-Path $patchFile
      $versionOk = $false
      try { $versionOk = ([version]$pkgVersion -ge [version]"0.1.21") } catch { $versionOk = $false }
      if ($versionOk) {
        Verdict "L3-b[$($p.Name)]" ($hasClient -and $hasPatch) ("plugin " + $pkgVersion + " client=" + $hasClient + " mcp-patch=" + $hasPatch)
      } else {
        Info "L3-b[$($p.Name)]" ("plugin " + $pkgVersion + " is a pre-0.1.21 shell (client.js=" + $hasClient + ") - no panel in this profile; update the plugin")
      }
    } catch {
      Info "L3-b[$($p.Name)]" ("package.json unreadable: " + $_.Exception.Message)
    }
  } else {
    Info "L3-b[$($p.Name)]" "dsh-plugin-aipp not installed in this profile"
  }
}

Write-Host "--- L4 environment ---"

$proxy = Get-ItemProperty "HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings" -ErrorAction SilentlyContinue
$proxyOn = ($proxy.ProxyEnable -eq 1)
$override = [string]$proxy.ProxyOverride
$loopbackSafe = (-not $proxyOn) -or ($override -like "*127.*") -or ($override -like "*<local>*")
Verdict "L4-a" $loopbackSafe ("system proxy ProxyEnable=" + $proxy.ProxyEnable + " ProxyServer=" + $proxy.ProxyServer + " override-bypasses-loopback=" + $loopbackSafe + $(if (-not $loopbackSafe) { " - proxy may intercept loopback; add 127.* to ProxyOverride" }))

$run = (Get-ItemProperty "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run" -ErrorAction SilentlyContinue)."M10 Publisher Backend"
if ($run) { Info "L4-c" "autostart HKCU Run: M10 Publisher Backend registered" }
else { Info "L4-c" "autostart not registered (optional; scripts\startup_autostart.ps1 -Action install)" }

Write-Host "=== verdict ==="
if ($script:fails -gt 0) {
  Write-Host ("$script:fails check(s) FAILED - fix the failing layer, do NOT reinstall blindly (field report 2026-12-11).")
  exit 1
}
Write-Host "all layers pass: backend is up and reachable from a loopback origin."
exit 0
