# AgentTg watchdog - self-healing for AgentTg, Cilla and the tunnel.
# No WMI/CIM (it hangs on this host); uses TCP ports + heartbeat + Get-Process.
# Starts children hidden with redirected logs, so no cmd/mcp windows pop up.
$ErrorActionPreference = "SilentlyContinue"
$root = "C:\Users\g\Documents\AgentTg"
$cilla = "C:\Users\g\Documents\cilla-persian-tts"
$logs = Join-Path $root "logs"
$token = "C:\ProgramData\cloudflared\token"
$env:UV_PROJECT_ENVIRONMENT = "C:\Users\g\.venvs\agenttg2"

New-Item -ItemType Directory -Force -Path $logs | Out-Null

# Single instance only.
$mutex = New-Object System.Threading.Mutex($false, "Global\AgentTgWatchdog")
if (-not $mutex.WaitOne(0)) { exit 0 }

function Write-WLog([string]$msg) {
    $line = "{0} {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $msg
    Add-Content -Path (Join-Path $logs "watchdog.log") -Value $line -Encoding ascii
}

function Test-Port([int]$Port) {
    try {
        $client = New-Object System.Net.Sockets.TcpClient
        $iar = $client.BeginConnect("127.0.0.1", $Port, $null, $null)
        $ok = $iar.AsyncWaitHandle.WaitOne(2000, $false)
        if ($ok) { $client.EndConnect($iar) }
        $client.Close()
        return $ok
    } catch { return $false }
}

function Test-BotAlive {
    if (Test-Port 8766) { return $true }
    $hb = Join-Path $logs "bot.heartbeat"
    if (Test-Path $hb) {
        $age = (Get-Date) - (Get-Item $hb).LastWriteTime
        if ($age.TotalSeconds -lt 150) { return $true }
    }
    return $false
}

function Get-PortPid([int]$Port) {
    $m = netstat -ano | Select-String -Pattern ":$Port\s+\S+\s+LISTENING\s+(\d+)"
    if ($m -and $m.Matches.Count -gt 0) { return [int]$m.Matches[0].Groups[1].Value }
    return 0
}

function Stop-Bot {
    $pidToKill = Get-PortPid 8766
    if ($pidToKill -gt 0) {
        Write-WLog "stopping bot pid=$pidToKill"
        & taskkill.exe /PID $pidToKill /T /F *> $null
        Start-Sleep -Seconds 2
    }
    Remove-Item (Join-Path $logs "bot.heartbeat") -Force -ErrorAction SilentlyContinue
}

function Stop-Cilla {
    $pidToKill = Get-PortPid 8000
    if ($pidToKill -gt 0) {
        Write-WLog "stopping cilla pid=$pidToKill"
        & taskkill.exe /PID $pidToKill /T /F *> $null
        Start-Sleep -Seconds 2
    }
}

function Start-AgentTg([switch]$Force) {
    if (-not $Force -and (Test-BotAlive)) { return }
    $uv = (Get-Command uv -ErrorAction SilentlyContinue).Source
    if (-not $uv) { Write-WLog "uv not found"; return }
    $stamp = Get-Date -Format "yyyyMMdd-HHmmss"
    $out = Join-Path $logs "bot-$stamp.out.log"
    $err = Join-Path $logs "bot-$stamp.err.log"
    Write-WLog "starting AgentTg (logs: bot-$stamp)"
    Start-Process -FilePath $uv -ArgumentList @("run", "python", "-m", "agenttg.main") `
        -WorkingDirectory $root -WindowStyle Hidden `
        -RedirectStandardOutput $out -RedirectStandardError $err | Out-Null
}

function Start-Cilla {
    if (Test-Port 8000) { return }
    $py = Join-Path $cilla ".venv\Scripts\python.exe"
    if (-not (Test-Path $py)) { Write-WLog "cilla venv missing"; return }
    $stamp = Get-Date -Format "yyyyMMdd-HHmmss"
    Write-WLog "starting Cilla (logs: cilla-$stamp)"
    Start-Process -FilePath $py -ArgumentList @("server.py") -WorkingDirectory $cilla -WindowStyle Hidden `
        -RedirectStandardOutput (Join-Path $logs "cilla-$stamp.out.log") `
        -RedirectStandardError (Join-Path $logs "cilla-$stamp.err.log") | Out-Null
}

function Start-Tunnel {
    $running = Get-Process cloudflared -ErrorAction SilentlyContinue
    if ($running) { return }
    $cf = (Get-Command cloudflared -ErrorAction SilentlyContinue).Source
    if (-not $cf) { Write-WLog "cloudflared not found"; return }
    $stamp = Get-Date -Format "yyyyMMdd-HHmmss"
    $out = Join-Path $logs "tunnel-$stamp.out.log"
    $err = Join-Path $logs "tunnel-$stamp.err.log"
    if (Test-Path $token) {
        Write-WLog "starting named tunnel"
        Start-Process -FilePath $cf -ArgumentList @("tunnel", "run", "--token-file", $token) `
            -WorkingDirectory $root -WindowStyle Hidden -RedirectStandardOutput $out -RedirectStandardError $err | Out-Null
    } else {
        Write-WLog "starting quick tunnel"
        Start-Process -FilePath $cf -ArgumentList @("tunnel", "--url", "http://127.0.0.1:8766", "--no-autoupdate") `
            -WorkingDirectory $root -WindowStyle Hidden -RedirectStandardOutput $out -RedirectStandardError $err | Out-Null
    }
}

function Sync-TunnelUrl {
    # Stable Mini App domain: https://faramarzky.loc.cc - never overwrite it with a quick tunnel.
    $cfgPath = "$root\config.yaml"
    if (Select-String -Path $cfgPath -Pattern 'faramarzky\.loc\.cc' -Quiet) { return }
    $latest = Get-ChildItem $logs -Filter "tunnel-*.err.log" -ErrorAction SilentlyContinue |
        Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if (-not $latest) { return }
    $match = Select-String -Path $latest.FullName -Pattern 'https://[a-z0-9-]+\.trycloudflare\.com' | Select-Object -Last 1
    if (-not $match) { return }
    $url = $match.Matches[0].Value.TrimEnd('/')
    $current = (Select-String -Path $cfgPath -Pattern 'public_url:' | Select-Object -First 1).Line
    if ($current -and $current -notmatch [regex]::Escape($url)) {
        & uv run python scripts/update_miniapp_url.py $url | Out-Null
    }
}

function Remove-OldLogs {
    Get-ChildItem $logs -Filter "bot-*.log" -ErrorAction SilentlyContinue |
        Sort-Object LastWriteTime -Descending | Select-Object -Skip 20 |
        Remove-Item -Force -ErrorAction SilentlyContinue
}

Write-WLog "watchdog started"
while ($true) {
    try {
        Set-Content -Path (Join-Path $logs "watchdog.heartbeat") -Value (Get-Date -Format "yyyy-MM-dd HH:mm:ss") -Encoding ascii
        $req = Join-Path $logs "control.request"
        if (Test-Path $req) {
            $cmd = (Get-Content $req -Raw -ErrorAction SilentlyContinue).Trim().ToLower()
            Remove-Item $req -Force -ErrorAction SilentlyContinue
            Write-WLog "control request: $cmd"
            if ($cmd -eq "bot") { Stop-Bot; Start-AgentTg -Force }
            elseif ($cmd -eq "cilla") { Stop-Cilla; Start-Cilla }
            elseif ($cmd -eq "all") { Stop-Bot; Stop-Cilla; Start-Cilla; Start-AgentTg -Force }
            else { Write-WLog "unknown control request: $cmd" }
        }
        Start-AgentTg
        Start-Cilla
        Start-Tunnel
        Sync-TunnelUrl
        Remove-OldLogs
    } catch {
        Write-WLog ("watchdog error: " + $_.Exception.Message)
    }
    Start-Sleep -Seconds 60
}
