@echo off
setlocal EnableExtensions
chcp 65001 >nul
title AgentTg - Manual Start

set "ROOT=C:\Users\g\Documents\AgentTg"
set "CILLA=C:\Users\g\Documents\cilla-persian-tts"
set "VENV=C:\Users\g\.venvs\agenttg2"
set "MENU_URL=https://faramarzky.loc.cc"
set "UV_PROJECT_ENVIRONMENT=%VENV%"

if /i "%~1"=="--check" goto CHECK

echo ============================================
echo  AgentTg - manual start
echo ============================================
echo.

echo [1/3] Cilla voice service...
powershell -NoProfile -Command "$p = Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*cilla-persian-tts*server.py*' }; if (-not $p) { Start-Process -FilePath '%CILLA%\.venv\Scripts\python.exe' -ArgumentList 'server.py' -WorkingDirectory '%CILLA%' -WindowTitle 'Cilla Voice Service'; Write-Host 'Cilla started' } else { Write-Host 'Cilla already running' }"

echo [2/3] AgentTg bot + Mini App backend...
powershell -NoProfile -Command "$p = Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'agenttg\.main' }; if (-not $p) { Start-Process -FilePath 'uv' -ArgumentList 'run','python','-m','agenttg.main' -WorkingDirectory '%ROOT%' -WindowTitle 'AgentTg Bot'; Write-Host 'AgentTg started' } else { Write-Host 'AgentTg already running' }"

echo [3/3] HTTPS tunnel for Mini App...
if exist "%USERPROFILE%\.cloudflared\config.yml" (
    powershell -NoProfile -Command "$p = Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'cloudflared tunnel run' }; if (-not $p) { Start-Process -FilePath 'cloudflared' -ArgumentList 'tunnel','run','agenttg' -WorkingDirectory '"%ROOT%"' -WindowTitle 'AgentTg Named Tunnel'; Write-Host 'Named tunnel started' } else { Write-Host 'Named tunnel already running' }"
) else (
    echo Named tunnel is not configured. See docs\DOMAIN_SETUP.md
    echo Starting temporary quick tunnel as fallback...
    powershell -NoProfile -Command "$p = Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'cloudflared tunnel --url' }; if (-not $p) { Start-Process -FilePath 'cloudflared' -ArgumentList 'tunnel','--url','http://127.0.0.1:8766','--no-autoupdate' -WorkingDirectory '"%ROOT%"' -WindowTitle 'AgentTg Quick Tunnel'; Write-Host 'Quick tunnel started' } else { Write-Host 'Quick tunnel already running' }"
)

echo.
echo Bot menu URL: %MENU_URL%
echo Local Mini App: http://127.0.0.1:8766/
echo Cilla:        http://127.0.0.1:8000/
echo.
echo Keep the started windows OPEN while testing.
echo Run with --check to only print status.
goto END

:CHECK
echo === AgentTg status ===
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'agenttg\.main|cloudflared tunnel|cilla-persian-tts.*server.py' } | Select-Object ProcessId,Name | Format-Table -AutoSize"
echo.
echo === HTTP checks ===
curl.exe -s -o NUL -w "MiniApp local: %%{http_code}\n" --max-time 5 http://127.0.0.1:8766/
curl.exe -s -o NUL -w "Cilla local:   %%{http_code}\n" --max-time 5 http://127.0.0.1:8000/api/status
curl.exe -s -o NUL -w "Public domain: %%{http_code}\n" --max-time 8 %MENU_URL%
echo.
echo === DNS ===
powershell -NoProfile -Command "Resolve-DnsName faramarzky.loc.cc -Type CNAME -ErrorAction SilentlyContinue | Select-Object Name,NameHost | Format-Table -AutoSize"

:END
endlocal
