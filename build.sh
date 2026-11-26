#!/usr/bin/env bash
# Linux build, for validating the spec / packaging flow. Output: dist/policy-index
# pywebview is optional here (needs GTK/Qt on Linux); without it the launcher falls back to the browser.
set -euo pipefail
cd "$(dirname "$0")"
VENV=.venv-build
[ -x $VENV/bin/python ] || python3 -m venv $VENV
$VENV/bin/pip install -q -r requirements.txt pyinstaller
$VENV/bin/python -m PyInstaller --noconfirm --clean policy-index.spec
echo "Built dist/policy-index"
