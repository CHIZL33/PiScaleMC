#!/usr/bin/env bash
# PiScaleMC Universal Launcher Wrapper (Linux, Raspberry Pi 5, & macOS)
# Delegates to launcher/manage_server.py (zero-dependency Python 3 control panel).

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MANAGER="${SCRIPT_DIR}/manage_server.py"

if ! command -v python3 >/dev/null 2>&1; then
  printf '[launcher][ERROR] Python 3 is required for the PiScaleMC Control Panel.\n' >&2
  printf 'Install it with: sudo apt install python3 (Pi/Linux) or brew install python (macOS).\n' >&2
  exit 1
fi

exec python3 "$MANAGER" "$@"
