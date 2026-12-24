@echo off
chcp 65001 >nul
title 圣翼生图台 · 独立外网启动器
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0start_seraph_remote.ps1"
pause
