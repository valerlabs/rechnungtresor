@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  python -m venv .venv
  .venv\Scripts\pip install -q -r requirements.txt
)
echo Starting RechnungTresor Local Offline Workbench on http://127.0.0.1:8765 ...
start "" "http://127.0.0.1:8765"
.venv\Scripts\python.exe rechnungtresor_core.py ui --host 127.0.0.1 --port 8765
pause
