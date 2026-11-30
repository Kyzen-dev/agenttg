@echo off
setlocal
chcp 65001 >nul
title AgentTg - Restart All Services

echo Stopping AgentTg, Cilla and Cloudflare tunnel...
powershell -NoProfile -ExecutionPolicy Bypass -Command "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'agenttg\.main|server\.py|cloudflared tunnel --url' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
timeout /t 3 /nobreak >nul

call C:\Users\g\Documents\AgentTg\start-all.bat
