#!/bin/bash
cd "$(dirname "$0")"
if [ ! -d ".venv" ]; then
  python3 -m venv .venv
  .venv/bin/pip install -q -r requirements.txt
fi
echo "Starting RechnungTresor Local Offline Workbench on http://127.0.0.1:8765 ..."
open "http://127.0.0.1:8765" &
.venv/bin/python rechnungtresor_core.py ui --host 127.0.0.1 --port 8765
