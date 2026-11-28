@echo off
title Streets of Tarkov Live Map
cd /d "%~dp0"
set "PY=%USERPROFILE%\miniconda3\envs\delta\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" -u watch.py %*
pause
