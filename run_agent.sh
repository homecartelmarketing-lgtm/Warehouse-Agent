#!/usr/bin/env bash
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && (pwd -W 2>/dev/null || pwd))"
HERMES_PY="C:/Users/User/AppData/Local/hermes/installs/6b17de8c14938a10/environments/073d5982be364f1382e141457d449bec/venv/Scripts/python.exe"
if [ -x "$DIR/.venv/Scripts/python.exe" ]; then
  exec "$DIR/.venv/Scripts/python.exe" "$DIR/alibaba_agent.py" "$@"
elif [ -x "$HERMES_PY" ]; then
  exec "$HERMES_PY" "$DIR/alibaba_agent.py" "$@"
else
  exec python "$DIR/alibaba_agent.py" "$@"
fi
