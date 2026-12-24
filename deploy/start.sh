#!/usr/bin/env bash
# PiScaleMC Hardware-Aware JVM Launcher for Raspberry Pi 5 16GB (and older PCs/SBCs)
# Supports tuned G1GC (default on 4-core ARM64 / <=16GB RAM per ARCHITECTURE.md)
# and optional Generational ZGC (Java 21-23 `-XX:+ZGenerational`, Java 24+ default).

set -euo pipefail

PROFILE="vanilla-faithful"
GC_MODE="auto"
HEAP_SIZE="auto"
SERVER_JAR="server.jar"
STAGE_DIR=""
DRY_RUN=0
EXTRA_JAVA_ARGS=()

usage() {
  cat <<'EOF'
Usage: start.sh [OPTIONS] [-- <extra jvm args>]

Options:
  --profile vanilla-faithful|extreme  PiScaleMC runtime profile hint (default: vanilla-faithful)
  --gc auto|zgc|g1gc                  Garbage collector (default: auto -> g1gc; zgc optional)
  --heap <size|auto>                  JVM heap size e.g. 10G, 11G, 4096M (default: auto)
  --jar <path>                        Server jar path (default: server.jar)
  --stage-dir <path>                  Optional tmpfs world staging dir (sets universe dir hint)
  --dry-run                           Print resolved command without launching JVM
  -h, --help                          Show this help message
EOF
}

log() {
  printf '[piscalemc-start] %s\n' "$*"
}

warn() {
  printf '[piscalemc-start][WARN] %s\n' "$*" >&2
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --profile)
      PROFILE="${2:?missing value for --profile}"
      shift 2
      ;;
    --gc)
      GC_MODE="${2:?missing value for --gc}"
      shift 2
      ;;
    --heap)
      HEAP_SIZE="${2:?missing value for --heap}"
      shift 2
      ;;
    --jar)
      SERVER_JAR="${2:?missing value for --jar}"
      shift 2
      ;;
    --stage-dir)
      STAGE_DIR="${2:?missing value for --stage-dir}"
      shift 2
      ;;
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    --)
      shift
      EXTRA_JAVA_ARGS=("$@")
      break
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      printf '[piscalemc-start][ERROR] Unknown argument: %s\n' "$1" >&2
      exit 1
      ;;
  esac
done

case "$PROFILE" in
  vanilla-faithful|extreme) ;;
  *) printf '[piscalemc-start][ERROR] Invalid --profile: %s\n' "$PROFILE" >&2; exit 1 ;;
esac

case "$GC_MODE" in
  auto|zgc|g1gc) ;;
  *) printf '[piscalemc-start][ERROR] Invalid --gc: %s\n' "$GC_MODE" >&2; exit 1 ;;
esac

# Detect hardware capabilities
ARCH="$(uname -m)"
CORES="$(nproc 2>/dev/null || getconf _NPROCESSORS_ONLN 2>/dev/null || echo 4)"

MEM_MB=16384
if [[ -r /proc/meminfo ]]; then
  MEM_KB="$(awk '/^MemTotal:/ {print $2}' /proc/meminfo)"
  if [[ -n "$MEM_KB" && "$MEM_KB" -gt 0 ]]; then
    MEM_MB=$(( MEM_KB / 1024 ))
  fi
fi
MEM_GB=$(( (MEM_MB + 512) / 1024 ))

# Check if tmpfs staging dir is mounted inside working directory or specified
TMPFS_ACTIVE=0
if [[ -n "$STAGE_DIR" && -d "$STAGE_DIR" ]]; then
  if command -v mountpoint >/dev/null 2>&1 && mountpoint -q "$STAGE_DIR"; then
    TMPFS_ACTIVE=1
  else
    warn "--stage-dir '${STAGE_DIR}' is not a mountpoint; treating tmpfs as inactive for heap sizing."
  fi
elif [[ -d "./stage" ]] && command -v mountpoint >/dev/null 2>&1 && mountpoint -q "./stage"; then
  TMPFS_ACTIVE=1
  STAGE_DIR="./stage"
fi

# Check Pi CPU temperature & throttling before launch
TEMP_STR="n/a"
if [[ -r /sys/class/thermal/thermal_zone0/temp ]]; then
  RAW_TEMP="$(cat /sys/class/thermal/thermal_zone0/temp 2>/dev/null || true)"
  if [[ "$RAW_TEMP" =~ ^[0-9]+$ ]]; then
    TEMP_C=$(( RAW_TEMP / 1000 ))
    TEMP_STR="${TEMP_C}°C"
    if [[ "$TEMP_C" -ge 80 ]]; then
      warn "CPU temperature is HIGH (${TEMP_C}°C)! Check active cooling fan before player load."
    elif [[ "$TEMP_C" -ge 70 ]]; then
      warn "CPU temperature is elevated (${TEMP_C}°C)."
    fi
  fi
fi

VCGENCMD_BIN=""
if command -v vcgencmd >/dev/null 2>&1; then
  VCGENCMD_BIN="$(command -v vcgencmd)"
elif [[ -x /usr/bin/vcgencmd ]]; then
  VCGENCMD_BIN="/usr/bin/vcgencmd"
fi
if [[ -n "$VCGENCMD_BIN" ]]; then
  THROTTLED="$("$VCGENCMD_BIN" get_throttled 2>/dev/null || true)"
  if [[ -n "$THROTTLED" && "$THROTTLED" != "throttled=0x0" ]]; then
    warn "Raspberry Pi reports throttling/power event: ${THROTTLED}"
  fi
fi

# Auto-detect GC mode (aligned with docs/ARCHITECTURE.md: G1GC default on 4-core ARM64,
# lowest CPU overhead; GenZGC available via --gc zgc for ultra-low pause spikes)
if [[ "$GC_MODE" == "auto" ]]; then
  GC_MODE="g1gc"
fi

# Auto-size JVM heap safely leaving headroom for OS page cache + tmpfs + Geyser native buffers
if [[ "$HEAP_SIZE" == "auto" ]]; then
  if [[ "$MEM_MB" -ge 14336 ]]; then
    # 16GB Pi 5 target:
    # - With 3G tmpfs + ~2-3G OS/Geyser/page cache -> 10G heap
    # - Without tmpfs -> 11G heap (leaves ~5G for OS/page cache/Geyser)
    if [[ "$TMPFS_ACTIVE" -eq 1 ]]; then
      HEAP_SIZE="10G"
    else
      HEAP_SIZE="11G"
    fi
  elif [[ "$MEM_MB" -ge 11264 ]]; then
    HEAP_SIZE="8G"
  elif [[ "$MEM_MB" -ge 7168 ]]; then
    HEAP_SIZE="5G"
  elif [[ "$MEM_MB" -ge 3584 ]]; then
    HEAP_SIZE="2560M"
  else
    HEAP_SIZE="1536M"
  fi
fi

# Detect Java major version
JAVA_BIN="${JAVA_BIN:-java}"
JAVA_MAJOR=21
if command -v "$JAVA_BIN" >/dev/null 2>&1; then
  JAVA_VER_LINE="$("$JAVA_BIN" -version 2>&1 | head -n 1 || true)"
  if [[ "$JAVA_VER_LINE" =~ \"([0-9]+) ]]; then
    JAVA_MAJOR="${BASH_REMATCH[1]}"
  fi
else
  JAVA_VER_LINE="(java not found in PATH)"
  if [[ "$DRY_RUN" -eq 0 ]]; then
    printf '[piscalemc-start][ERROR] Java 21 runtime (%s) not found. Install openjdk-21-jre-headless or set JAVA_BIN.\n' "$JAVA_BIN" >&2
    exit 1
  fi
fi

log "arch=${ARCH} cores=${CORES} ram=${MEM_GB}G(${MEM_MB}MB) cpu_temp=${TEMP_STR} tmpfs=${TMPFS_ACTIVE}"
log "java=${JAVA_VER_LINE} profile=${PROFILE} gc=${GC_MODE} heap=${HEAP_SIZE}"

# Common JVM flags tuned for ARM64 Cortex-A76 + Paper/Folia + Geyser
JVM_FLAGS=(
  "-Xms${HEAP_SIZE}"
  "-Xmx${HEAP_SIZE}"
  "-Dpiscalemc.profile=${PROFILE}"
  "-Dusing.aikars.flags=https://mcflags.emc.gs"
  "-Daikars.new.flags=true"
  "-XX:+UnlockExperimentalVMOptions"
  "-XX:+DisableExplicitGC"
  "-XX:+AlwaysPreTouch"
  "-XX:+PerfDisableSharedMem"
  "-XX:+UseStringDeduplication"
  "-Dfile.encoding=UTF-8"
)

if [[ "$GC_MODE" == "zgc" ]]; then
  JVM_FLAGS+=("-XX:+UseZGC")
  # Java 21-23 require -XX:+ZGenerational; Java 24+ uses generational mode by default.
  if [[ "$JAVA_MAJOR" -lt 24 ]]; then
    JVM_FLAGS+=("-XX:+ZGenerational")
  fi
  JVM_FLAGS+=(
    "-XX:SoftMaxHeapSize=${HEAP_SIZE}"
    "-XX:ZCollectionInterval=15"
    "-XX:ConcGCThreads=1"
  )
else
  # Aikar-inspired G1GC tuned safely for ARM64 / lower-RAM systems
  JVM_FLAGS+=(
    "-XX:+UseG1GC"
    "-XX:+ParallelRefProcEnabled"
    "-XX:MaxGCPauseMillis=200"
    "-XX:G1NewSizePercent=30"
    "-XX:G1MaxNewSizePercent=40"
    "-XX:G1HeapRegionSize=8M"
    "-XX:G1ReservePercent=20"
    "-XX:G1HeapWastePercent=5"
    "-XX:G1MixedGCCountTarget=4"
    "-XX:InitiatingHeapOccupancyPercent=15"
    "-XX:G1MixedGCLiveThresholdPercent=90"
    "-XX:G1RSetUpdatingPauseTimePercent=5"
    "-XX:SurvivorRatio=32"
    "-XX:MaxTenuringThreshold=1"
  )
fi

if [[ "${#EXTRA_JAVA_ARGS[@]}" -gt 0 ]]; then
  JVM_FLAGS+=("${EXTRA_JAVA_ARGS[@]}")
fi

SERVER_ARGS=("--nogui")
if [[ -n "$STAGE_DIR" ]]; then
  SERVER_ARGS+=("--universe" "$STAGE_DIR")
fi

CMD=("$JAVA_BIN" "${JVM_FLAGS[@]}" "-jar" "$SERVER_JAR" "${SERVER_ARGS[@]}")

if [[ "$DRY_RUN" -eq 1 ]]; then
  printf '[dry-run] Command: %s\n' "${CMD[*]}"
  exit 0
fi

exec "${CMD[@]}"
