#!/usr/bin/env bash
# PiScaleMC Hardware-Aware JVM Launcher (Pi 5 16GB, Linux PCs, & macOS Intel/Apple Silicon)
# Supports tuned G1GC (default for 4-core / thrifted hardware per ARCHITECTURE.md)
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

# Detect hardware capabilities (cross-platform: macOS + Linux)
OS_NAME="$(uname -s)"
ARCH="$(uname -m)"
if [[ "$OS_NAME" == "Darwin" ]]; then
  CORES="$(sysctl -n hw.ncpu 2>/dev/null || echo 4)"
else
  CORES="$(nproc 2>/dev/null || getconf _NPROCESSORS_ONLN 2>/dev/null || echo 4)"
fi

MEM_MB=16384
if [[ "$OS_NAME" == "Darwin" ]] && command -v sysctl >/dev/null 2>&1; then
  MEM_BYTES="$(sysctl -n hw.memsize 2>/dev/null || echo 0)"
  if [[ "$MEM_BYTES" =~ ^[0-9]+$ && "$MEM_BYTES" -gt 0 ]]; then
    MEM_MB=$(( MEM_BYTES / 1024 / 1024 ))
  fi
elif [[ -r /proc/meminfo ]]; then
  MEM_KB="$(awk '/^MemTotal:/ {print $2}' /proc/meminfo)"
  if [[ -n "$MEM_KB" && "$MEM_KB" -gt 0 ]]; then
    MEM_MB=$(( MEM_KB / 1024 ))
  fi
elif command -v free >/dev/null 2>&1; then
  FREE_MB="$(free -m | awk '/^Mem:/ {print $2}' || echo 0)"
  if [[ "$FREE_MB" =~ ^[0-9]+$ && "$FREE_MB" -gt 0 ]]; then
    MEM_MB="$FREE_MB"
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

# Auto-size JVM heap safely for any thrifted PC / Mac / Pi 5 (leaves OS + page cache headroom)
if [[ "$HEAP_SIZE" == "auto" ]]; then
  if [[ "$MEM_MB" -ge 18944 ]]; then
    # >18 GB RAM
    HEAP_SIZE="12G"
  elif [[ "$MEM_MB" -ge 12800 ]]; then
    # 13-18 GB RAM (Pi 5 16GB / 16GB OptiPlex / 16GB MacBook):
    # - With 3G tmpfs + ~2-3G OS/Geyser/page cache -> 10G heap
    # - Without tmpfs -> 11G heap
    if [[ "$TMPFS_ACTIVE" -eq 1 ]]; then
      HEAP_SIZE="10G"
    else
      HEAP_SIZE="11G"
    fi
  elif [[ "$MEM_MB" -ge 8704 ]]; then
    # 9-12 GB RAM
    HEAP_SIZE="7G"
  elif [[ "$MEM_MB" -ge 6656 ]]; then
    # 7-8 GB RAM
    HEAP_SIZE="5G"
  elif [[ "$MEM_MB" -ge 4608 ]]; then
    # 5-6 GB RAM
    HEAP_SIZE="3G"
  else
    # <=4 GB RAM (thrifted 4GB OptiPlex / old MacBook Air)
    HEAP_SIZE="2G"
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
