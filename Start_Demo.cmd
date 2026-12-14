@echo off
setlocal EnableExtensions DisableDelayedExpansion
chcp 65001 >nul
title BasketLab - Temporary demo
call "%~dp0tools\windows.cmd" demo %*
set "rc=%errorlevel%"
if not "%rc%"=="0" pause
exit /b %rc%
