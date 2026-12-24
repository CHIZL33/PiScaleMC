#!/usr/bin/env bash
# PiScaleMC 16 GB USB "Black-Box" Delta Vault Backup Script
# Creates tiny, checksummed recovery capsules on an external USB flash drive
# so a sudden microSD failure never wipes your world, player homes, or config.
#
# NOTE: On a 16 GB Raspberry Pi 5, keep swap in zram (RAM)—NEVER put swap on a USB stick.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
USB_MOUNT="/mnt/piscalemc-vault"
SERVER_DIR="/opt/piscalemc"
WORLD_NAME="world"
MAX_SNAPSHOTS=100
EXPECTED_MC_VERSION=""
DELTA_TOOL="${SCRIPT_DIR}/../tools/delta-prune/delta_prune.py"
DRY_RUN=0

usage() {
  cat <<'EOF'
Usage: usb-vault-backup.sh [OPTIONS]

Options:
  --usb-mount <path>            Mounted USB drive path (default: /mnt/piscalemc-vault)
  --server-dir <path>           PiScaleMC server root (default: /opt/piscalemc)
  --world-name <name>           Primary world directory name (default: world)
  --max-snapshots <n>           Rolling capsules to keep (default: 100)
  --expected-mc-version <int>   Optional Minecraft data version safety guard for delta_prune.py
  --delta-tool <path>           Path to delta_prune.py (default: ../tools/delta-prune/delta_prune.py)
  --dry-run                     Preview actions without mounting or writing files
  -h, --help                    Show this help message
EOF
}

log() {
  printf '[usb-vault] %s\n' "$*"
}

warn() {
  printf '[usb-vault][WARN] %s\n' "$*" >&2
}

err() {
  printf '[usb-vault][ERROR] %s\n' "$*" >&2
  exit 1
}

run_cmd() {
  if [[ "$DRY_RUN" -eq 1 ]]; then
    printf '[dry-run] %s\n' "$*"
  else
    "$@"
  fi
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --usb-mount)
      USB_MOUNT="${2:?missing value for --usb-mount}"
      shift 2
      ;;
    --server-dir)
      SERVER_DIR="${2:?missing value for --server-dir}"
      shift 2
      ;;
    --world-name)
      WORLD_NAME="${2:?missing value for --world-name}"
      shift 2
      ;;
    --max-snapshots)
      MAX_SNAPSHOTS="${2:?missing value for --max-snapshots}"
      shift 2
      ;;
    --expected-mc-version)
      EXPECTED_MC_VERSION="${2:?missing value for --expected-mc-version}"
      shift 2
      ;;
    --delta-tool)
      DELTA_TOOL="${2:?missing value for --delta-tool}"
      shift 2
      ;;
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      err "Unknown argument: $1"
      ;;
  esac
done

notify_discord() {
  local status="$1"
  local detail="$2"
  local webhook="${DISCORD_WEBHOOK_URL:-}"
  [[ -n "$webhook" ]] || return 0
  if [[ "$DRY_RUN" -eq 1 ]]; then
    printf '[dry-run] Would POST Discord webhook (%s): %s\n' "$status" "$detail"
    return 0
  fi
  if command -v curl >/dev/null 2>&1 && command -v python3 >/dev/null 2>&1; then
    local payload
    payload="$(python3 -c 'import json,sys; print(json.dumps({"content": sys.argv[1]}))' "[PiScaleMC USB Vault] ${status}: ${detail}")"
    curl -fsSL -X POST -H 'Content-Type: application/json' -d "$payload" "$webhook" >/dev/null 2>&1 || warn "Discord webhook notification failed."
  fi
}

on_error() {
  local code=$?
  notify_discord "FAILED (exit ${code})" "Backup error on $(hostname) for world '${WORLD_NAME}'."
  exit "$code"
}
trap on_error ERR

if ! [[ "$MAX_SNAPSHOTS" =~ ^[0-9]+$ ]] || [[ "$MAX_SNAPSHOTS" -lt 1 ]]; then
  err "--max-snapshots must be a positive integer (got '${MAX_SNAPSHOTS}')"
fi

# 1. Safety guard: refuse to write if USB target is not mounted (prevents filling microSD!)
if [[ "$DRY_RUN" -eq 1 ]]; then
  if command -v mountpoint >/dev/null 2>&1 && mountpoint -q "$USB_MOUNT"; then
    log "Verified mountpoint: ${USB_MOUNT}"
  else
    log "[dry-run] Note: ${USB_MOUNT} is not currently mounted (real run will refuse to write)."
  fi
else
  if ! command -v mountpoint >/dev/null 2>&1; then
    err "'mountpoint' command not found; cannot verify USB mount safety."
  fi
  if [[ ! -d "$USB_MOUNT" ]] || ! mountpoint -q "$USB_MOUNT"; then
    err "Refusing to write: '${USB_MOUNT}' is NOT a mounted filesystem (prevents accidentally filling microSD)."
  fi
fi

# Resolve persistent world directory (prefer persistent/ behind tmpfs stage)
if [[ -d "${SERVER_DIR}/persistent/${WORLD_NAME}" ]]; then
  WORLD_DIR="${SERVER_DIR}/persistent/${WORLD_NAME}"
else
  WORLD_DIR="${SERVER_DIR}/${WORLD_NAME}"
fi
PLUGIN_DATA_DIR="${SERVER_DIR}/plugins/PiScaleMC"
MANIFEST_FILE="${PLUGIN_DATA_DIR}/delta-manifests/${WORLD_NAME}.psdm"

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
VAULT_ROOT="${USB_MOUNT}/piscalemc-vault"
CAPSULE_DIR="${VAULT_ROOT}/capsule-${STAMP}"
CAPSULE_TMP="${CAPSULE_DIR}.tmp"

log "Preparing USB Black-Box capsule: ${CAPSULE_DIR} (max_snapshots=${MAX_SNAPSHOTS}, dry_run=${DRY_RUN})"
run_cmd mkdir -p "$CAPSULE_TMP"

# 2. Pack seed-delta world archive if manifest + regions exist
REGION_DIR="${WORLD_DIR}/region"
if [[ -f "$MANIFEST_FILE" && -d "$REGION_DIR" && -f "$DELTA_TOOL" ]]; then
  PACK_CMD=(python3 "$DELTA_TOOL" pack --manifest "$MANIFEST_FILE" --regions "$REGION_DIR" --output "${CAPSULE_TMP}/${WORLD_NAME}-delta.tar.gz")
  log "Packing seed-delta world backup..."
  run_cmd "${PACK_CMD[@]}"
  if [[ -n "$EXPECTED_MC_VERSION" ]]; then
    log "Note: --expected-mc-version (${EXPECTED_MC_VERSION}) is enforced during 'delta_prune.py restore'/'prune' (pack records manifest version)."
  fi
else
  if [[ "$DRY_RUN" -eq 1 ]]; then
    printf '[dry-run] Would run delta_prune.py pack --manifest "%s" --regions "%s" --output "%s/%s-delta.tar.gz" (if present)\n' "$MANIFEST_FILE" "$REGION_DIR" "$CAPSULE_TMP" "$WORLD_NAME"
  else
    warn "Skipping delta pack (missing manifest, region dir, or delta_prune.py)."
  fi
fi

# 3. Copy essential player state & config files (homes, last locations, plugin config)
STATE_FILES=(
  "${PLUGIN_DATA_DIR}/homes.json"
  "${PLUGIN_DATA_DIR}/player-locations.json"
  "${PLUGIN_DATA_DIR}/config.yml"
  "${SERVER_DIR}/ops.json"
  "${SERVER_DIR}/whitelist.json"
  "${SERVER_DIR}/server.properties"
)

COPIED=0
for src in "${STATE_FILES[@]}"; do
  if [[ -f "$src" ]]; then
    run_cmd cp -p "$src" "${CAPSULE_TMP}/$(basename "$src")"
    COPIED=$(( COPIED + 1 ))
  elif [[ "$DRY_RUN" -eq 1 ]]; then
    printf '[dry-run] cp -p "%s" "%s/" (if present)\n' "$src" "$CAPSULE_TMP"
  fi
done
log "Queued ${COPIED} existing state/config file(s)."

# 4. Generate SHA256SUMS.txt for bit-rot / corruption detection
if [[ "$DRY_RUN" -eq 1 ]]; then
  printf '[dry-run] (cd "%s" && sha256sum * > SHA256SUMS.txt)\n' "$CAPSULE_TMP"
  printf '[dry-run] mv "%s" "%s"\n' "$CAPSULE_TMP" "$CAPSULE_DIR"
  printf '[dry-run] sync\n'
else
  (
    cd "$CAPSULE_TMP"
    shopt -s nullglob
    regular_files=()
    for f in *; do
      [[ -f "$f" ]] && regular_files+=("$f")
    done
    if [[ "${#regular_files[@]}" -gt 0 ]]; then
      sha256sum "${regular_files[@]}" > SHA256SUMS.txt
    else
      : > SHA256SUMS.txt
    fi
  )
  mv "$CAPSULE_TMP" "$CAPSULE_DIR"
  sync
fi

# 5. Rolling retention: keep only newest MAX_SNAPSHOTS capsule-* directories
if [[ "$DRY_RUN" -eq 1 ]]; then
  printf '[dry-run] Prune oldest capsule-* directories under "%s" beyond newest %d\n' "$VAULT_ROOT" "$MAX_SNAPSHOTS"
else
  mapfile -d '' -t CAPSULES < <(find "$VAULT_ROOT" -maxdepth 1 -mindepth 1 -type d -name 'capsule-*' -print0 | sort -z)
  TOTAL="${#CAPSULES[@]}"
  if [[ "$TOTAL" -gt "$MAX_SNAPSHOTS" ]]; then
    REMOVE_COUNT=$(( TOTAL - MAX_SNAPSHOTS ))
    log "Retention pruning: removing ${REMOVE_COUNT} oldest capsule(s) (keeping newest ${MAX_SNAPSHOTS})."
    for (( i=0; i<REMOVE_COUNT; i++ )); do
      rm -rf "${CAPSULES[$i]}"
    done
    sync
  fi
fi

notify_discord "OK" "Saved ${CAPSULE_DIR##*/} (${COPIED} state files) on $(hostname)."
log "USB Black-Box backup complete! (Remember: keep swap in zram, never on USB.)"
