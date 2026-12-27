#!/usr/bin/env bash
# PiScaleMC Universal Terminal Menu Launcher (Linux, Raspberry Pi 5, & macOS)
# LF-only bash. Zero external dependencies.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
OS_NAME="$(uname -s)"

# Resolve server directory (prefer installed /opt/piscalemc or ~/piscalemc-server, fallback to repo local-server)
if [[ -d "/opt/piscalemc" && -f "/opt/piscalemc/server.jar" ]]; then
  SERVER_DIR="/opt/piscalemc"
elif [[ -d "${HOME}/piscalemc-server" && -f "${HOME}/piscalemc-server/server.jar" ]]; then
  SERVER_DIR="${HOME}/piscalemc-server"
else
  SERVER_DIR="${REPO_ROOT}/local-server"
fi

show_hw() {
  local arch cores mem_info="unknown"
  arch="$(uname -m)"
  if [[ "$OS_NAME" == "Darwin" ]]; then
    cores="$(sysctl -n hw.ncpu 2>/dev/null || echo '?')"
    local bytes
    bytes="$(sysctl -n hw.memsize 2>/dev/null || echo 0)"
    if [[ "$bytes" =~ ^[0-9]+$ && "$bytes" -gt 0 ]]; then
      mem_info="$(( bytes / 1024 / 1024 )) MB"
    fi
  else
    cores="$(nproc 2>/dev/null || echo '?')"
    if [[ -r /proc/meminfo ]]; then
      local kb
      kb="$(awk '/^MemTotal:/ {print $2}' /proc/meminfo)"
      [[ -n "$kb" ]] && mem_info="$(( kb / 1024 )) MB"
    fi
  fi
  printf '\n--- Hardware Check ---\n'
  printf 'OS:         %s (%s)\n' "$OS_NAME" "$arch"
  printf 'CPU cores:  %s\n' "$cores"
  printf 'Total RAM:  %s\n' "$mem_info"
  printf 'Server dir: %s\n' "$SERVER_DIR"
  if command -v java >/dev/null 2>&1; then
    printf 'Java:       %s\n' "$(java -version 2>&1 | head -n 1)"
  else
    printf 'Java:       NOT FOUND (install OpenJDK 21)\n'
  fi
  if command -v python3 >/dev/null 2>&1; then
    printf 'Python 3:   %s\n' "$(python3 --version 2>&1)"
  else
    printf 'Python 3:   NOT FOUND\n'
  fi
  printf -- '----------------------\n\n'
}

while true; do
  cat <<EOF

========================================
  PiScaleMC Universal Launcher
  Server: ${SERVER_DIR}
========================================
  [1] Start Server (auto-RAM)
  [2] Open Offline Telemetry Dashboard
  [3] Run Delta Backup (USB Vault)
  [4] Hardware Check
  [5] Exit
EOF
  printf 'Choose an option [1-5]: '
  read -r choice || exit 0
  case "$choice" in
    1)
      if [[ ! -f "${SERVER_DIR}/server.jar" ]]; then
        printf '[launcher][WARN] server.jar not found in %s.\n' "$SERVER_DIR"
        printf 'Run deploy/setup-pi.sh (Linux/Pi 5) or deploy/setup-mac.sh (macOS) first.\n'
        continue
      fi
      cd "$SERVER_DIR"
      if [[ "$OS_NAME" == "Darwin" ]] && command -v caffeinate >/dev/null 2>&1; then
        exec caffeinate -dimsu "${REPO_ROOT}/deploy/start.sh" --profile vanilla-faithful --gc auto --jar server.jar
      else
        exec "${REPO_ROOT}/deploy/start.sh" --profile vanilla-faithful --gc auto --jar server.jar
      fi
      ;;
    2)
      if ! command -v python3 >/dev/null 2>&1; then
        printf '[launcher][ERROR] python3 is required for the offline dashboard.\n'
        continue
      fi
      printf 'Starting dashboard at http://127.0.0.1:8765/ (Ctrl+C to return to menu)...\n'
      python3 "${REPO_ROOT}/benchmark/serve_dashboard.py" \
        --telemetry "${SERVER_DIR}/plugins/PiScaleMC/telemetry.json" \
        --results-dir "${REPO_ROOT}/benchmark/results" \
        --port 8765 || true
      ;;
    3)
      if [[ "$OS_NAME" == "Darwin" ]]; then
        printf '[launcher][INFO] usb-vault-backup.sh targets Linux/Pi 5 mountpoints.\n'
        printf 'On macOS, run delta_prune.py pack manually (see tools/delta-prune/README.md).\n'
        continue
      fi
      printf 'USB mount path [/mnt/piscalemc-vault]: '
      read -r usb_path || true
      usb_path="${usb_path:-/mnt/piscalemc-vault}"
      bash "${REPO_ROOT}/deploy/usb-vault-backup.sh" --usb-mount "$usb_path" --server-dir "$SERVER_DIR" || true
      ;;
    4)
      show_hw
      ;;
    5)
      printf 'Bye!\n'
      exit 0
      ;;
    *)
      printf 'Invalid choice "%s" — enter 1-5.\n' "$choice"
      ;;
  esac
done
