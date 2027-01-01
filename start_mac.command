#!/bin/bash
set -e
cd -- "$(dirname "$0")"
if [ ! -x ".venv/bin/python" ]; then
  python3 -m venv .venv
fi
if [ ! -f .venv/rt-104-ready ]; then
  .venv/bin/python -m pip install -q -r requirements.txt
  touch .venv/rt-104-ready
fi
exec .venv/bin/python launch_rechnungtresor.py
