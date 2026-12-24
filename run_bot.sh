#!/usr/bin/env bash
# Canonical Termux launcher. Run in the foreground; Ctrl+C stops bot + watchdog.
set -euo pipefail
SCRIPT_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
cd "$SCRIPT_DIR"
exec python3 "$SCRIPT_DIR/supervisor.py" "$@"
