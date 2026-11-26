#!/usr/bin/env bash
# Single-command start: ./run.sh   (then open http://127.0.0.1:8765)
set -euo pipefail
cd "$(dirname "$0")"
[ -f config.env ] && set -a && . ./config.env && set +a
if [ ! -x .venv/bin/python ]; then
  python3 -m venv .venv
  .venv/bin/pip install -q -r requirements.txt
fi
exec .venv/bin/python -m app
