#!/usr/bin/env bash
set -e
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"
if [ -f "$DIR/.venv/bin/activate" ]; then
    source "$DIR/.venv/bin/activate"
fi
if [ -x "$DIR/bin/hermes" ]; then
    exec "$DIR/bin/hermes" "$@"
elif [ -x "$DIR/.venv/bin/python" ]; then
    exec "$DIR/.venv/bin/python" main.py "$@"
elif command -v uv >/dev/null 2>&1; then
    exec uv run python main.py "$@"
else
    exec python3 main.py "$@"
fi
