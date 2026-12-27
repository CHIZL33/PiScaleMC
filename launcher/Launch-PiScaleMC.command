#!/usr/bin/env bash
# macOS Double-Click Wrapper for PiScaleMC All-in-One Control Panel
# Keeps an old MacBook awake via caffeinate while the panel/server runs.
# Tip: First time on macOS, right-click -> Open (bypasses Gatekeeper warning).

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LAUNCHER="${SCRIPT_DIR}/launch-piscalemc.sh"

chmod +x "$LAUNCHER" 2>/dev/null || true

if command -v caffeinate >/dev/null 2>&1; then
  exec caffeinate -dimsu bash "$LAUNCHER" "$@"
else
  exec bash "$LAUNCHER" "$@"
fi
