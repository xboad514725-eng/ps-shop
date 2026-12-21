@echo off
chcp 65001 >nul
cd /d %~dp0
title شاشات البلايستيشن
python server.py
echo.
echo السيرفر وقف. لو فيه رسالة خطأ فوق، اقراها أو راجع README.
pause
