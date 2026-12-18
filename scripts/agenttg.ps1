# AgentTg control script (Windows PowerShell 5.1+)
# Manual start / stop / restart when the AI workspace is disconnected.
# ASCII-only; uses PID files + TCP ports (no WMI, which can hang on this host).

param(
    [Parameter(Position = 0)]
    [string]$Command = "menu",
    [switch]$Force,
    [switch]$NoCilla,
    [switch]$NoTunnel
)

$ErrorActionPreference = "Continue"

$Root     = Split-Path -Parent $PSScriptRoot
$Venv     = "C:\Users\g\.venvs\agenttg2"
$Cilla    = "C:\Users\g\Documents\cilla-persian-tts"
$LogDir   = Join-Path $Root "logs"
$Token    = "C:\ProgramData\cloudflared\token"
$LocalApp = "http://127.0.0.1:8766/"
$CillaApi = "http://127.0.0.1:8000/api/status"
$Domain   = "https://faramarzky.loc.cc"

New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

function Write-Info($text) { Write-Host "[AgentTg] $text" -ForegroundColor Cyan }
function Write-Ok($text)   { Write-Host "[OK]      $text" -ForegroundColor Green }
function Write-Warn2($text){ Write-Host "[WARN]    $text" -ForegroundColor Yellow }
function Write-Err2($text) { Write-Host "[ERROR]   $text" -ForegroundColor Red }

function Get-PortPid([int]$Port) {
    $pattern = ":$Port\s+\S+\s+LISTENING\s+(\d+)"
    $match = (netstat -ano | Select-String -Pattern $pattern | Select-Object -First 1)
    if ($match -and $match.Matches.Count -gt 0) {
        return [int]$match.Matches[0].Groups[1].Value
    }
    return $null
}

function Test-Port([int]$Port) {
    try {
        $client = New-Object System.Net.Sockets.TcpClient
        $iar = $client.BeginConnect("127.0.0.1", $Port, $null, $null)
        $ok = $iar.AsyncWaitHandle.WaitOne(700, $false)
        if ($ok) { $client.EndConnect($iar) }
        $client.Close()
        return $ok
    } catch { return $false }
}

function Get-StatePid([string]$Name) {
    $file = Join-Path $LogDir "$Name.pid"
    if (-not (Test-Path $file)) { return $null }
    $raw = (Get-Content $file -ErrorAction SilentlyContinue | Select-Object -First 1)
    if (-not $raw) { Remove-Item $file -Force -ErrorAction SilentlyContinue; return $null }
    $procId = 0
    if (-not [int]::TryParse($raw, [ref]$procId)) {
        Remove-Item $file -Force -ErrorAction SilentlyContinue
        return $null
    }
    if (Get-Process -Id $procId -ErrorAction SilentlyContinue) { return $procId }
    Remove-Item $file -Force -ErrorAction SilentlyContinue
    return $null
}

function Set-StatePid([string]$Name, [int]$ProcessId) {
    Set-Content -Path (Join-Path $LogDir "$Name.pid") -Value $ProcessId -Encoding ascii
}

function Clear-StatePid([string]$Name) {
    Remove-Item (Join-Path $LogDir "$Name.pid") -Force -ErrorAction SilentlyContinue
}

function Stop-Tree([int]$ProcessId) {
    try { & taskkill.exe /PID $ProcessId /T /F *> $null } catch { }
}

function Wait-For([scriptblock]$Check, [int]$Seconds, [string]$Label) {
    $deadline = (Get-Date).AddSeconds($Seconds)
    while ((Get-Date) -lt $deadline) {
        if (& $Check) { Write-Ok "$Label is ready"; return $true }
        Start-Sleep -Milliseconds 800
    }
    Write-Warn2 "$Label did not become ready within $Seconds s"
    return $false
}

function Rotate-Log($Path) {
    if (Test-Path $Path) {
        $stamp = Get-Date -Format "yyyyMMdd-HHmmss"
        $dir = Split-Path -Parent $Path
        $name = [System.IO.Path]::GetFileNameWithoutExtension($Path)
        $ext = [System.IO.Path]::GetExtension($Path)
        Move-Item -Path $Path -Destination (Join-Path $dir "$name-$stamp$ext") -Force -ErrorAction SilentlyContinue
    }
}

function Cleanup-Logs {
    Get-ChildItem $LogDir -Filter "*.log" -ErrorAction SilentlyContinue |
        Sort-Object LastWriteTime -Descending |
        Select-Object -Skip 20 |
        Remove-Item -Force -ErrorAction SilentlyContinue
}

function Start-Bot {
    $existing = Get-StatePid "bot"
    if (-not $existing) { $existing = Get-PortPid 8766 }
    if ($existing -and -not $Force) {
        Write-Warn2 "AgentTg bot is already running (PID $existing). Use -Force to restart."
        return
    }
    if ($existing -and $Force) { Stop-Bot | Out-Null }

    $env:UV_PROJECT_ENVIRONMENT = $Venv
    $out = Join-Path $LogDir "agenttg.out.log"
    $err = Join-Path $LogDir "agenttg.err.log"
    Rotate-Log $out
    Rotate-Log $err

    $uv = (Get-Command uv -ErrorAction SilentlyContinue).Source
    if (-not $uv) { Write-Err2 "uv was not found in PATH."; return }

    Write-Info "Starting AgentTg bot ..."
    $proc = Start-Process -FilePath $uv -ArgumentList @("run", "python", "-m", "agenttg.main") `
        -WorkingDirectory $Root -WindowStyle Hidden `
        -RedirectStandardOutput $out -RedirectStandardError $err -PassThru
    if ($proc) { Set-StatePid "bot" $proc.Id }

    Wait-For { Test-Port 8766 } 90 "Mini App (8766)" | Out-Null
    if (Test-Port 8766) { Write-Ok "Bot + Mini App are up: $LocalApp" }
    else { Write-Err2 "Bot did not open port 8766. Check: $err" }
}

function Stop-Bot {
    $target = Get-StatePid "bot"
    if (-not $target) { $target = Get-PortPid 8766 }
    if (-not $target) { Write-Warn2 "AgentTg bot is not running."; return }
    Write-Info "Stopping bot PID $target ..."
    Stop-Tree $target
    Start-Sleep -Milliseconds 900
    if (Test-Port 8766) { Write-Warn2 "Port 8766 is still open." } else { Write-Ok "Bot stopped." }
    Clear-StatePid "bot"
}

function Start-CillaService {
    if (Test-Port 8000) { Write-Ok "Cilla is already up on 8000."; return }
    $py = Join-Path $Cilla ".venv\Scripts\python.exe"
    if (-not (Test-Path $py)) { Write-Err2 "Cilla venv not found: $py"; return }
    $out = Join-Path $LogDir "cilla.out.log"
    $err = Join-Path $LogDir "cilla.err.log"
    Rotate-Log $out
    Rotate-Log $err
    Write-Info "Starting Cilla voice service ..."
    $proc = Start-Process -FilePath $py -ArgumentList @("server.py") -WorkingDirectory $Cilla -WindowStyle Hidden `
        -RedirectStandardOutput $out -RedirectStandardError $err -PassThru
    if ($proc) { Set-StatePid "cilla" $proc.Id }
    Wait-For { Test-Port 8000 } 60 "Cilla (8000)" | Out-Null
}

function Stop-CillaService {
    $target = Get-StatePid "cilla"
    if (-not $target) { $target = Get-PortPid 8000 }
    if (-not $target) { Write-Warn2 "Cilla is not running."; return }
    Write-Info "Stopping Cilla PID $target ..."
    Stop-Tree $target
    Start-Sleep -Milliseconds 700
    if (Test-Port 8000) { Write-Warn2 "Port 8000 is still open." } else { Write-Ok "Cilla stopped." }
    Clear-StatePid "cilla"
}

function Start-Tunnel {
    $existing = Get-StatePid "tunnel"
    if ($existing) { Write-Ok "A tunnel is already running (PID $existing)."; return }
    $cf = (Get-Command cloudflared -ErrorAction SilentlyContinue).Source
    if (-not $cf) { Write-Err2 "cloudflared was not found in PATH."; return }
    $out = Join-Path $LogDir "tunnel.out.log"
    $err = Join-Path $LogDir "tunnel.err.log"
    if (Test-Path $Token) {
        Write-Info "Starting named tunnel (token) ..."
        $proc = Start-Process -FilePath $cf -ArgumentList @("tunnel", "run", "--token-file", $Token) `
            -WorkingDirectory $Root -WindowStyle Hidden -RedirectStandardOutput $out -RedirectStandardError $err -PassThru
    } else {
        Write-Warn2 "No named-tunnel token found; starting a quick tunnel (URL changes on restart)."
        $proc = Start-Process -FilePath $cf -ArgumentList @("tunnel", "--url", "http://127.0.0.1:8766", "--no-autoupdate") `
            -WorkingDirectory $Root -WindowStyle Hidden -RedirectStandardOutput $out -RedirectStandardError $err -PassThru
    }
    if ($proc) { Set-StatePid "tunnel" $proc.Id }
    Start-Sleep -Seconds 3
    Write-Ok "Tunnel process started. Log: $err"
}

function Stop-Tunnel {
    $target = Get-StatePid "tunnel"
    if (-not $target) {
        Write-Warn2 "No tunnel PID is recorded (it may have been started outside this script)."
        return
    }
    Write-Info "Stopping tunnel PID $target ..."
    Stop-Tree $target
    Clear-StatePid "tunnel"
    Write-Ok "Tunnel stopped."
}

function Show-Status {
    $botPid = Get-StatePid "bot"
    $botPort = Get-PortPid 8766
    $cillaPid = Get-StatePid "cilla"
    $cillaPort = Get-PortPid 8000
    $tunnelPid = Get-StatePid "tunnel"

    Write-Host ""
    Write-Host "=== AgentTg status ===" -ForegroundColor White
    if ($botPid -or $botPort) { Write-Ok  "Bot:     running (pid=$botPid port_pid=$botPort)" }
    else { Write-Err2 "Bot:     stopped" }

    if ($cillaPid -or $cillaPort) { Write-Ok  "Cilla:   running (pid=$cillaPid port_pid=$cillaPort)" }
    else { Write-Err2 "Cilla:   stopped" }

    if ($tunnelPid) { Write-Ok "Tunnel:  running (pid=$tunnelPid)" }
    else { Write-Warn2 "Tunnel:  stopped or started outside this script" }

    Write-Host ""
    Write-Host "Ports:   8766=$(Test-Port 8766)  8000=$(Test-Port 8000)"
    if (Test-Port 8766) {
        try {
            $r = Invoke-WebRequest -Uri $LocalApp -TimeoutSec 5 -UseBasicParsing
            Write-Host "Local:   $LocalApp -> HTTP $($r.StatusCode)"
        } catch { Write-Warn2 "Local Mini App did not answer." }
    }
    try {
        $s = Invoke-RestMethod -Uri $CillaApi -TimeoutSec 5
        Write-Host "Cilla:   status=$($s.status) stt=$($s.stt_available)"
    } catch { }
    Write-Host "Public:  $Domain"
    Write-Host "Logs:    $LogDir"
    Write-Host ""
}

function Show-Logs {
    $files = Get-ChildItem $LogDir -Filter "*.log" -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending
    if (-not $files) { Write-Warn2 "No logs yet."; return }
    foreach ($f in $files) {
        Write-Host ""
        Write-Host "=== $($f.Name) (last 15) ===" -ForegroundColor White
        Get-Content $f.FullName -Tail 15 -ErrorAction SilentlyContinue
    }
}

function Open-MiniApp {
    Start-Process $Domain | Out-Null
    Write-Ok "Opened $Domain"
}

function Show-Menu {
    while ($true) {
        Write-Host ""
        Write-Host "=============================================" -ForegroundColor DarkCyan
        Write-Host "   AgentTg control panel" -ForegroundColor White
        Write-Host "=============================================" -ForegroundColor DarkCyan
        Write-Host "  1) Start all (bot + Cilla + tunnel)"
        Write-Host "  2) Restart bot (keeps Cilla/tunnel)"
        Write-Host "  3) Stop bot"
        Write-Host "  4) Restart everything"
        Write-Host "  5) Status"
        Write-Host "  6) Health check"
        Write-Host "  7) Show logs"
        Write-Host "  8) Open Mini App"
        Write-Host "  9) Start / restart Cilla"
        Write-Host " 10) Start / stop tunnel"
        Write-Host " 11) Backup databases"
        Write-Host "  0) Exit"
        Write-Host ""
        $choice = Read-Host "Select"
        switch ($choice) {
            "1" { Start-CillaService; Start-Bot; Start-Tunnel }
            "2" { Stop-Bot; Start-Bot }
            "3" { Stop-Bot }
            "4" { Stop-Bot; Stop-CillaService; Stop-Tunnel; Start-CillaService; Start-Bot; Start-Tunnel }
            "5" { Show-Status }
            "6" { Show-Status }
            "7" { Show-Logs }
            "8" { Open-MiniApp }
            "9" { Stop-CillaService; Start-CillaService }
            "10" { if (Get-StatePid "tunnel") { Stop-Tunnel } else { Start-Tunnel } }
            "11" { & uv run python scripts/backup.py }
            "0" { return }
            default { Write-Warn2 "Unknown option." }
        }
    }
}

switch ($Command.ToLower()) {
    "start"          { if (-not $NoCilla) { Start-CillaService }; Start-Bot; if (-not $NoTunnel) { Start-Tunnel }; Show-Status }
    "stop"           { Stop-Bot }
    "restart"        { Stop-Bot; Start-Bot; Show-Status }
    "restart-all"    { Stop-Bot; Stop-CillaService; Stop-Tunnel; Start-CillaService; Start-Bot; Start-Tunnel; Show-Status }
    "status"         { Show-Status }
    "health"         { Show-Status }
    "logs"           { Show-Logs }
    "open"           { Open-MiniApp }
    "start-cilla"    { Start-CillaService }
    "stop-cilla"     { Stop-CillaService }
    "restart-cilla"  { Stop-CillaService; Start-CillaService }
    "start-tunnel"   { Start-Tunnel }
    "stop-tunnel"    { Stop-Tunnel }
    "backup"         { & uv run python scripts/backup.py }
    "menu"           { Show-Menu }
    default {
        Write-Warn2 "Unknown command: $Command"
        Write-Host "Usage: AgentTg-Control.bat [start|stop|restart|restart-all|status|health|logs|open|start-cilla|stop-cilla|restart-cilla|start-tunnel|stop-tunnel|backup]"
        Write-Host "Options: -Force (restart even if running), -NoCilla, -NoTunnel"
    }
}

Cleanup-Logs
