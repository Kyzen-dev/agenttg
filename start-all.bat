@echo off
setlocal
chcp 65001 >nul
title AgentTg - Start All Services

echo Starting Cilla voice service...
start "Cilla Voice Service" cmd /k "cd /d C:\Users\g\Documents\cilla-persian-tts && .venv\Scripts\python.exe server.py"

timeout /t 3 /nobreak >nul

echo Starting AgentTg bot and Mini App...
start "AgentTg Bot" cmd /k "cd /d C:\Users\g\Documents\AgentTg && set UV_PROJECT_ENVIRONMENT=C:\Users\g\.venvs\agenttg2&& uv run python -m agenttg.main"

timeout /t 5 /nobreak >nul

echo Starting Cloudflare HTTPS tunnel...
start "AgentTg Cloudflare Tunnel" cmd /k "cd /d C:\Users\g\Documents\AgentTg && cloudflared tunnel --url http://127.0.0.1:8766 --no-autoupdate"

echo Starting self-healing watchdog...
start "AgentTg Watchdog" powershell -NoProfile -ExecutionPolicy Bypass -File "C:\Users\g\Documents\AgentTg\scripts\watchdog.ps1"

echo.
echo Services started. Keep these three windows OPEN while testing.
echo IMPORTANT: If Cloudflare gives a NEW URL, update webapp.public_url in config.yaml
echo and run: uv run python scripts\update_miniapp_url.py
echo.
pause
