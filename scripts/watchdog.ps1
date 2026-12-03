# AgentTg watchdog — self-healing for AgentTg, Cilla and the Cloudflare quick tunnel.
# Quick tunnel URL example: https://example.trycloudflare.com
$ErrorActionPreference = "SilentlyContinue"
$root = "C:\Users\g\Documents\AgentTg"
$cilla = "C:\Users\g\Documents\cilla-persian-tts"
$log = Join-Path $env:TEMP "agenttg-cloudflared.log"
$env:UV_PROJECT_ENVIRONMENT = "C:\Users\g\.venvs\agenttg2"

function Test-AgentProcess {
    return [bool](Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'agenttg\.main' })
}
function Test-CillaUp {
    try { return (Invoke-RestMethod -Uri "http://127.0.0.1:8000/api/status" -TimeoutSec 5).status -eq "online" }
    catch { return $false }
}
function Test-WebAppUp {
    try { return (Invoke-WebRequest -Uri "http://127.0.0.1:8766/" -TimeoutSec 5 -UseBasicParsing).StatusCode -eq 200 }
    catch { return $false }
}
function Start-AgentTg {
    if (-not (Test-AgentProcess)) {
        Start-Process uv -ArgumentList "run", "python", "-m", "agenttg.main" -WorkingDirectory $root
    }
}
function Start-Cilla {
    Start-Process -FilePath "$cilla\.venv\Scripts\python.exe" -ArgumentList "server.py" -WorkingDirectory $cilla
}
function Start-Tunnel {
    Start-Process cloudflared -ArgumentList "tunnel", "--url", "http://127.0.0.1:8766", "--no-autoupdate" `
        -WorkingDirectory $root -RedirectStandardOutput $log -RedirectStandardError $log
}
# Stable Mini App domain: https://faramarzky.loc.cc
function Sync-TunnelUrl {
    $cfgPath = "$root\config.yaml"
    if (Select-String -Path $cfgPath -Pattern 'faramarzky\.loc\.cc' -Quiet) { return }
    if (-not (Test-Path $log)) { return }
    $match = Select-String -Path $log -Pattern 'https://[a-z0-9-]+\.trycloudflare\.com' | Select-Object -Last 1
    if (-not $match) { return }
    $url = $match.Matches[0].Value.TrimEnd('/')
    $current = (Select-String -Path "$root\config.yaml" -Pattern 'public_url:' | Select-Object -First 1).Line
    if ($current -and $current -notmatch [regex]::Escape($url)) {
        & uv run python scripts/update_miniapp_url.py $url | Out-Null
    }
}

while ($true) {
    Start-AgentTg
    if (-not (Test-CillaUp)) { Start-Cilla }
    $tunnelRunning = [bool](Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'cloudflared tunnel (--url|run)' })
    if (-not $tunnelRunning -or -not (Test-WebAppUp)) { Start-Tunnel }
    Sync-TunnelUrl
    Start-Sleep -Seconds 60
}
