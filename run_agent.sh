#!/usr/bin/env bash
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && (pwd -W 2>/dev/null || pwd))"
if [ -x "$DIR/.venv/Scripts/python.exe" ]; then
  exec "$DIR/.venv/Scripts/python.exe" "$DIR/alibaba_agent.py" "$@"
elif command -v python3 >/dev/null 2>&1; then
  exec python3 "$DIR/alibaba_agent.py" "$@"
else
  exec python "$DIR/alibaba_agent.py" "$@"
fi
