@echo off
title Tarkov PvE Price Check
cd /d "%~dp0"
set "PY=%USERPROFILE%\miniconda3\envs\delta\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" -u price.py %*
pause
