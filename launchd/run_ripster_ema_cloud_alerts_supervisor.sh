#!/bin/bash
set -euo pipefail

ROOT="/Users/naveennadella/Trading Space/NNRobinhoodAgent"

if [ -f "$HOME/.zshrc" ]; then
  # Loads secrets kept out of .env.
  # shellcheck disable=SC1090
  source "$HOME/.zshrc"
fi

cd "$ROOT"
export PYTHONPATH="$ROOT"
export PYTHONUNBUFFERED=1

if [ -x "$ROOT/.venv/bin/python" ]; then
  PYTHON_BIN="$ROOT/.venv/bin/python"
else
  PYTHON_BIN="/Library/Frameworks/Python.framework/Versions/3.13/bin/python3"
fi

if command -v caffeinate >/dev/null 2>&1; then
  exec caffeinate -i -s "$PYTHON_BIN" "$ROOT/supervise_ripster_ema_cloud_alerts.py"
fi

exec "$PYTHON_BIN" "$ROOT/supervise_ripster_ema_cloud_alerts.py"
