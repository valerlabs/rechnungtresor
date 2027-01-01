@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  python -m venv .venv || goto fail
)
if not exist ".venv\rt-104-ready" (
  .venv\Scripts\python.exe -m pip install -q -r requirements.txt || goto fail
  type nul > .venv\rt-104-ready
)
.venv\Scripts\python.exe launch_rechnungtresor.py || goto fail
exit /b 0
:fail
echo Start fehlgeschlagen. Bitte die Installationsanleitung beachten.
pause
exit /b 1
