#!/bin/sh
# Import a shop into SQLite and open the terminal counter.
set -e
cd "$(dirname "$0")"

if command -v python3 >/dev/null 2>&1; then
    PY=python3
elif command -v python >/dev/null 2>&1; then
    PY=python
else
    echo "Install Python 3.11 or newer, then run this again."
    exit 1
fi

"$PY" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' || {
    echo "Backroom needs Python 3.11 or newer. This computer has:"
    "$PY" --version
    exit 1
}

if [ ! -x .venv/bin/backroom ]; then
    "$PY" -m venv .venv
    .venv/bin/pip install -e .
fi

if [ -n "${1:-}" ]; then
    exec .venv/bin/backroom open --dir "$1" --import
fi

.venv/bin/backroom demo
exec .venv/bin/backroom open --dir demo-shop --import
