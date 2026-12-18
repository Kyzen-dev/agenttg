@echo off
setlocal EnableExtensions
chcp 65001 >nul
title AgentTg Control

rem Manual start / stop / restart for AgentTg when the AI workspace is offline.
rem Usage:
rem   AgentTg-Control.bat                 (interactive menu)
rem   AgentTg-Control.bat start
rem   AgentTg-Control.bat restart
rem   AgentTg-Control.bat status
rem   AgentTg-Control.bat health
rem   AgentTg-Control.bat logs
rem   AgentTg-Control.bat open
rem   AgentTg-Control.bat restart-all

set "SCRIPT=%~dp0scripts\agenttg.ps1"
if not exist "%SCRIPT%" (
    echo [ERROR] Missing "%SCRIPT%"
    pause
    exit /b 1
)

powershell -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%SCRIPT%" %*

if "%~1"=="" pause
endlocal
