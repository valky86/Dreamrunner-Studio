#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

echo "====================================================================="
echo "             DREAMRUNNER STUDIO VIRTUAL ENVIRONMENT SETUP"
echo "====================================================================="

PYTHON_BIN="${PYTHON_BIN:-python3}"
if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
  PYTHON_BIN="python"
fi

if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
  echo "[!] Python 3.10+ is required but was not found in PATH."
  exit 1
fi

if [ ! -d ".venv" ]; then
  echo "[*] Creating virtual environment (.venv)..."
  "$PYTHON_BIN" -m venv .venv
fi

echo "[*] Upgrading pip and installing dependencies..."
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements.txt

if [ ! -f "config.json" ] && [ -f "config.example.json" ]; then
  echo "[*] Initializing config.json from config.example.json..."
  cp config.example.json config.json
fi

echo "[*] Running environment pre-flight check..."
.venv/bin/python dreamrunner_cli.py doctor || true

echo ""
echo "[*] Setup complete! Start Dreamrunner Studio with: ./launch.sh"
