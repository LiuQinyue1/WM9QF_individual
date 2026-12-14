@echo off
setlocal EnableExtensions DisableDelayedExpansion
chcp 65001 >nul
title BasketLab - First-time setup
call "%~dp0tools\windows.cmd" setup %*
set "rc=%errorlevel%"
if not "%rc%"=="0" pause
exit /b %rc%
