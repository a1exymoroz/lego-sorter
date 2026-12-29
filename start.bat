@echo off
set app=%~1
if not defined app set app=server.py
chcp 65001 >nul
cd /d "%~dp0"
if exist .venv\ready goto run
py -3.12 -m venv .venv || goto end
.venv\Scripts\python -m pip install -r requirements.txt || goto end
echo ok>.venv\ready
:run
.venv\Scripts\python -X utf8 %app%
:end
pause
