#!/usr/bin/env bash
# PiScaleMC Raspberry Pi 5 16GB Setup Script
# Targets stock Vilros Raspberry Pi 5 16GB Starter Kit (4x Cortex-A76, LPDDR4X, microSD, active cooling).
# Idempotent, POSIX-clean bash with --dry-run support.

set -euo pipefail

# Defaults
ENGINE="folia"
PROFILE="vanilla-faithful"
MC_VERSION="1.21.4"
INSTALL_DIR="/opt/piscalemc"
SERVICE_USER="piscalemc"
TMPFS_SIZE="3G"
USE_TMPFS=1
DRY_RUN=0
FORCE_CONFIGS=0
FORCE_SPARK=0
BUILD_PLUGIN=0
PLUGIN_SRC_DIR=""
ENABLE_FIREWALL=0
USE_PLAYIT=0
INSTALL_PLAYIT=0
WITH_ADDONS=0
WITH_VOICE=0
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

usage() {
  cat <<'EOF'
Usage: setup-pi.sh [OPTIONS]

Options:
  --engine folia|paper          Server engine to install (default: folia)
  --profile vanilla-faithful|extreme
                                Config profile to install (default: vanilla-faithful)
  --mc-version <ver|latest>     Minecraft version (default: 1.21.4; 'latest' may pull untested 26.x)
  --install-dir <path>          Installation directory (default: /opt/piscalemc)
  --user <name>                 System user to run server (default: piscalemc)
  --tmpfs-size <size>           RAM-backed staging tmpfs size (default: 3G)
  --no-tmpfs                    Disable RAM-backed write-coalescing staging dir
  --force-configs               Overwrite existing server config files
  --force-spark                 Download spark jar even on Paper 1.21+ (which bundles spark)
  --build-plugin [dir]          Optionally build PiScaleMC plugin via Gradle (default: ../plugin)
  --with-addons                 Download trusted community addons (LuckPerms)
  --with-voice                  Download Simple Voice Chat (Java-only UDP 24454; Bedrock unsupported)
  --enable-firewall             Configure ufw firewall (limits SSH; opens MC ports unless --use-playit)
  --use-playit                  Pair with --enable-firewall to skip opening inbound MC ports (playit.gg)
  --install-playit              Install official playit.gg agent (implies --use-playit for firewall)
  --print-fan-curve             Print recommended Pi 5 /boot/firmware/config.txt PWM fan curve and exit
  --dry-run                     Print actions without making changes
  -h, --help                    Show this help message
EOF
}

log() {
  printf '[piscalemc-setup] %s\n' "$*"
}

warn() {
  printf '[piscalemc-setup][WARN] %s\n' "$*" >&2
}

err() {
  printf '[piscalemc-setup][ERROR] %s\n' "$*" >&2
  exit 1
}

run_cmd() {
  if [[ "$DRY_RUN" -eq 1 ]]; then
    printf '[dry-run] %s\n' "$*"
  else
    "$@"
  fi
}

write_file() {
  local target="$1"
  if [[ "$DRY_RUN" -eq 1 ]]; then
    printf '[dry-run] Would write file: %s\n' "$target"
    cat >/dev/null
  else
    mkdir -p "$(dirname "$target")"
    cat >"$target"
  fi
}

# Parse args
while [[ $# -gt 0 ]]; do
  case "$1" in
    --engine)
      ENGINE="${2:?missing value for --engine}"
      shift 2
      ;;
    --profile)
      PROFILE="${2:?missing value for --profile}"
      shift 2
      ;;
    --mc-version)
      MC_VERSION="${2:?missing value for --mc-version}"
      shift 2
      ;;
    --install-dir)
      INSTALL_DIR="${2:?missing value for --install-dir}"
      shift 2
      ;;
    --user)
      SERVICE_USER="${2:?missing value for --user}"
      shift 2
      ;;
    --tmpfs-size)
      TMPFS_SIZE="${2:?missing value for --tmpfs-size}"
      shift 2
      ;;
    --no-tmpfs)
      USE_TMPFS=0
      shift
      ;;
    --force-configs)
      FORCE_CONFIGS=1
      shift
      ;;
    --force-spark)
      FORCE_SPARK=1
      shift
      ;;
    --build-plugin)
      BUILD_PLUGIN=1
      if [[ $# -ge 2 && "$2" != --* ]]; then
        PLUGIN_SRC_DIR="$2"
        shift 2
      else
        PLUGIN_SRC_DIR="${SCRIPT_DIR}/../plugin"
        shift
      fi
      ;;
    --with-addons)
      WITH_ADDONS=1
      shift
      ;;
    --with-voice)
      WITH_VOICE=1
      shift
      ;;
    --enable-firewall)
      ENABLE_FIREWALL=1
      shift
      ;;
    --use-playit)
      USE_PLAYIT=1
      shift
      ;;
    --install-playit)
      INSTALL_PLAYIT=1
      USE_PLAYIT=1
      shift
      ;;
    --print-fan-curve)
      if [[ -f "${SCRIPT_DIR}/pi5-fan-curve.conf" ]]; then
        cat "${SCRIPT_DIR}/pi5-fan-curve.conf"
      else
        cat <<'FANEOF'
[all]
dtparam=cooling_fan=on
dtparam=fan_temp0=50000
dtparam=fan_temp0_hyst=5000
dtparam=fan_temp0_speed=75
dtparam=fan_temp1=55000
dtparam=fan_temp1_hyst=5000
dtparam=fan_temp1_speed=128
dtparam=fan_temp2=62000
dtparam=fan_temp2_hyst=5000
dtparam=fan_temp2_speed=192
dtparam=fan_temp3=68000
dtparam=fan_temp3_hyst=5000
dtparam=fan_temp3_speed=255
FANEOF
      fi
      printf '\n# Non-destructive helper: paste the [all] block above into /boot/firmware/config.txt and reboot.\n'
      exit 0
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

case "$ENGINE" in
  folia|paper) ;;
  *) err "Invalid --engine '$ENGINE' (expected: folia or paper)" ;;
esac

case "$PROFILE" in
  vanilla-faithful|extreme) ;;
  *) err "Invalid --profile '$PROFILE' (expected: vanilla-faithful or extreme)" ;;
esac

if [[ "$DRY_RUN" -eq 0 && "$EUID" -ne 0 ]]; then
  err "Please run as root (or use --dry-run to preview actions)."
fi

log "Starting PiScaleMC setup (engine=${ENGINE}, profile=${PROFILE}, mc=${MC_VERSION}, dir=${INSTALL_DIR}, tmpfs=${USE_TMPFS}:${TMPFS_SIZE}, dry_run=${DRY_RUN})"

# 1. Hardware verification
ARCH="$(uname -m)"
if [[ "$ARCH" != "aarch64" && "$ARCH" != "arm64" ]]; then
  warn "Detected architecture '${ARCH}', not aarch64. Continuing (PC/non-Pi fallback mode)."
else
  log "Verified ARM64 architecture: ${ARCH}"
fi

MEM_KB=0
if [[ -r /proc/meminfo ]]; then
  MEM_KB="$(awk '/^MemTotal:/ {print $2}' /proc/meminfo)"
fi
MEM_GB=$(( MEM_KB / 1024 / 1024 ))
if [[ "$MEM_KB" -gt 0 && "$MEM_GB" -lt 15 ]]; then
  warn "Detected ~${MEM_GB}GB RAM (< 16GB Pi 5 target). Consider lowering --tmpfs-size (or --no-tmpfs) and using --gc g1gc on <8GB systems."
else
  log "Detected ~${MEM_GB}GB total RAM."
fi

ROOT_SRC=""
if command -v findmnt >/dev/null 2>&1; then
  ROOT_SRC="$(findmnt -n -o SOURCE / 2>/dev/null || true)"
fi
if [[ "$ROOT_SRC" == /dev/mmcblk* ]]; then
  log "Detected microSD root device (${ROOT_SRC}). RAM-backed write-coalescing staging is strongly recommended."
  if [[ "$USE_TMPFS" -eq 0 ]]; then
    warn "tmpfs staging is disabled on microSD storage; expect higher write wear and occasional save stalls."
  fi
fi

# 2. Install required packages idempotently (includes minimal Pi OS Lite deps)
PACKAGES=(openjdk-21-jre-headless ca-certificates curl jq python3 zram-tools rsync fail2ban)
if [[ "$ENABLE_FIREWALL" -eq 1 ]]; then
  PACKAGES+=(ufw)
fi
if [[ "$INSTALL_PLAYIT" -eq 1 ]]; then
  PACKAGES+=(gnupg)
fi
MISSING_PKGS=()
for pkg in "${PACKAGES[@]}"; do
  if ! dpkg -s "$pkg" >/dev/null 2>&1; then
    MISSING_PKGS+=("$pkg")
  fi
done

if [[ "${#MISSING_PKGS[@]}" -gt 0 ]]; then
  log "Installing missing packages: ${MISSING_PKGS[*]}"
  run_cmd env DEBIAN_FRONTEND=noninteractive apt-get update -qq
  run_cmd env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends "${MISSING_PKGS[@]}"
else
  log "All required packages already installed."
fi

# 3. Create service user and directories
if ! id "$SERVICE_USER" >/dev/null 2>&1; then
  log "Creating system user: ${SERVICE_USER}"
  run_cmd useradd --system --home-dir "$INSTALL_DIR" --shell /usr/sbin/nologin --create-home "$SERVICE_USER"
fi
if getent group video >/dev/null 2>&1; then
  run_cmd usermod -aG video "$SERVICE_USER" || warn "Could not add ${SERVICE_USER} to 'video' group (vcgencmd may fail)."
fi

run_cmd mkdir -p "$INSTALL_DIR" "$INSTALL_DIR/plugins" "$INSTALL_DIR/persistent" "$INSTALL_DIR/backups" "$INSTALL_DIR/logs"
if [[ "$USE_TMPFS" -eq 1 ]]; then
  run_cmd mkdir -p "$INSTALL_DIR/stage"
fi

# 4. Configure sysctl tuning for microSD protection + network headroom
log "Configuring sysctl tuning (/etc/sysctl.d/99-piscalemc.conf)"
write_file /etc/sysctl.d/99-piscalemc.conf <<'EOF'
# PiScaleMC kernel tuning for Raspberry Pi 5 16GB + microSD
# Protect microSD from sudden write-flush stalls while preserving crash safety.
vm.swappiness = 10
vm.dirty_ratio = 15
vm.dirty_background_ratio = 5
vm.dirty_writeback_centisecs = 500
vm.dirty_expire_centisecs = 3000

# Network buffer headroom for 25-50+ Java + Bedrock (UDP RakNet) players
net.core.rmem_max = 16777216
net.core.wmem_max = 16777216
net.core.rmem_default = 262144
net.core.wmem_default = 262144
EOF
run_cmd sysctl --system >/dev/null 2>&1 || warn "sysctl reload returned non-zero (may be expected in containers)."

# 5. CPU governor -> performance (with persistence service)
log "Setting CPU scaling governor to performance"
if [[ "$DRY_RUN" -eq 1 ]]; then
  printf '[dry-run] Would write "performance" to /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor\n'
else
  for gov in /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor; do
    if [[ -w "$gov" ]]; then
      echo performance >"$gov" || true
    fi
  done
fi

write_file /etc/systemd/system/piscalemc-governor.service <<'EOF'
[Unit]
Description=Set CPU scaling governor to performance for PiScaleMC
After=sysinit.target local-fs.target

[Service]
Type=oneshot
ExecStart=/bin/sh -c 'for g in /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor; do [ -w "$g" ] && echo performance >"$g" || true; done'
RemainAfterExit=yes

[Install]
WantedBy=multi-user.target
EOF

# 6. Configure optional RAM-backed write-coalescing staging dir (tmpfs)
if [[ "$USE_TMPFS" -eq 1 ]]; then
  log "Configuring RAM-backed tmpfs staging dir (${INSTALL_DIR}/stage, size=${TMPFS_SIZE})"
  SVC_UID="$(id -u "$SERVICE_USER" 2>/dev/null || echo 1000)"
  SVC_GID="$(id -g "$SERVICE_USER" 2>/dev/null || echo 1000)"
  FSTAB_LINE="tmpfs ${INSTALL_DIR}/stage tmpfs defaults,noatime,nodiratime,size=${TMPFS_SIZE},uid=${SVC_UID},gid=${SVC_GID},mode=0750 0 0"
  if [[ "$DRY_RUN" -eq 1 ]]; then
    printf '[dry-run] Would ensure /etc/fstab contains: %s\n' "$FSTAB_LINE"
  elif ! awk -v p="${INSTALL_DIR}/stage" '!/^[[:space:]]*#/ && $2 == p { found=1 } END { exit !found }' /etc/fstab; then
    printf '%s\n' "$FSTAB_LINE" >>/etc/fstab
    systemctl daemon-reload >/dev/null 2>&1 || true
    mount "${INSTALL_DIR}/stage" || warn "Failed to mount ${INSTALL_DIR}/stage right now; check fstab/size."
  else
    log "tmpfs entry already present in /etc/fstab."
  fi
fi

# Helper script to sync RAM stage <-> persistent microSD store safely
write_file "${INSTALL_DIR}/sync-stage.sh" <<EOF
#!/usr/bin/env bash
set -euo pipefail
MODE="\${1:-flush}"
STAGE_DIR="${INSTALL_DIR}/stage"
PERSIST_DIR="${INSTALL_DIR}/persistent"
LOCK_FILE="${INSTALL_DIR}/.sync.lock"
USE_TMPFS="${USE_TMPFS}"

if [[ "\$USE_TMPFS" -ne 1 ]]; then
  exit 0
fi

if [[ ! -d "\$STAGE_DIR" || ! -d "\$PERSIST_DIR" ]]; then
  exit 0
fi

# Safety guard: refuse to sync if tmpfs is not actually mounted (prevents wiping persistent store)
if command -v mountpoint >/dev/null 2>&1 && ! mountpoint -q "\$STAGE_DIR"; then
  echo "[sync-stage][WARN] \$STAGE_DIR is not mounted; skipping \$MODE to protect persistent data." >&2
  exit 0
fi

exec 9>"\$LOCK_FILE"
flock -w 30 9 || { echo "[sync-stage] Could not acquire lock" >&2; exit 1; }

case "\$MODE" in
  restore)
    if [[ -z "\$(ls -A "\$STAGE_DIR" 2>/dev/null || true)" && -n "\$(ls -A "\$PERSIST_DIR" 2>/dev/null || true)" ]]; then
      echo "[sync-stage] Restoring persistent world data into RAM stage..."
      rsync -a --delete "\$PERSIST_DIR/" "\$STAGE_DIR/"
    fi
    ;;
  flush)
    if [[ -z "\$(ls -A "\$STAGE_DIR" 2>/dev/null || true)" && -n "\$(ls -A "\$PERSIST_DIR" 2>/dev/null || true)" ]]; then
      echo "[sync-stage][WARN] \$STAGE_DIR is empty while \$PERSIST_DIR has data; refusing destructive flush." >&2
      exit 0
    fi
    echo "[sync-stage] Flushing RAM stage -> persistent microSD store..."
    rsync -a --delete --inplace --no-whole-file "\$STAGE_DIR/" "\$PERSIST_DIR/"
    sync
    ;;
  *)
    echo "Usage: \$0 restore|flush" >&2
    exit 1
    ;;
esac
EOF
run_cmd chmod +x "${INSTALL_DIR}/sync-stage.sh"

# Periodic sync timer (every 15 min) to coalesce writes while bounding crash loss window
write_file /etc/systemd/system/piscalemc-sync.service <<EOF
[Unit]
Description=PiScaleMC periodic RAM-stage to microSD sync
ConditionPathExists=${INSTALL_DIR}/sync-stage.sh

[Service]
Type=oneshot
User=${SERVICE_USER}
Group=${SERVICE_USER}
ExecStart=${INSTALL_DIR}/sync-stage.sh flush
EOF

write_file /etc/systemd/system/piscalemc-sync.timer <<'EOF'
[Unit]
Description=Run PiScaleMC RAM-stage flush every 15 minutes

[Timer]
OnBootSec=10min
OnUnitActiveSec=15min
AccuracySec=30s

[Install]
WantedBy=timers.target
EOF

# 7. Download server jar + plugins
PAPER_UA="PiScaleMC-setup/1.0 (https://github.com/piscalemc/piscalemc)"

download_file() {
  local url="$1"
  local dest="$2"
  if [[ "$DRY_RUN" -eq 1 ]]; then
    printf '[dry-run] curl -fsSL -A "%s" "%s" -o "%s"\n' "$PAPER_UA" "$url" "$dest"
  else
    curl -fsSL -A "$PAPER_UA" --retry 3 --retry-delay 2 "$url" -o "$dest.tmp"
    if [[ ! -s "$dest.tmp" ]]; then
      rm -f "$dest.tmp"
      err "Downloaded file from ${url} is empty."
    fi
    if [[ "$dest" == *.jar ]]; then
      local magic
      magic="$(head -c 2 "$dest.tmp" || true)"
      if [[ "$magic" != "PK" ]]; then
        rm -f "$dest.tmp"
        err "Downloaded file for ${dest} is not a valid JAR/ZIP (magic='${magic}')."
      fi
    fi
    mv "$dest.tmp" "$dest"
  fi
}

log "Resolving latest ${ENGINE} build from PaperMC Fill v3 API..."
PAPER_API="https://fill.papermc.io/v3/projects/${ENGINE}"
if [[ "$DRY_RUN" -eq 1 ]]; then
  printf '[dry-run] Query %s (User-Agent: %s) for version=%s and latest build jar\n' "$PAPER_API" "$PAPER_UA" "$MC_VERSION"
  download_file "${PAPER_API}/versions/${MC_VERSION}/builds/latest" "${INSTALL_DIR}/server.jar"
else
  if [[ "$MC_VERSION" == "latest" ]]; then
    # Fill v3 returns .versions as a map of version-family -> [versions], newest first.
    RESOLVED_VER="$(curl -fsSL -A "$PAPER_UA" "$PAPER_API" | jq -r '[.versions[] | .[]] | .[0]')"
  else
    RESOLVED_VER="$MC_VERSION"
  fi
  [[ -n "$RESOLVED_VER" && "$RESOLVED_VER" != "null" ]] || err "Failed to resolve latest ${ENGINE} version from Fill v3 API."

  BUILD_JSON="$(curl -fsSL -A "$PAPER_UA" "${PAPER_API}/versions/${RESOLVED_VER}/builds/latest")"
  BUILD_NUM="$(printf '%s' "$BUILD_JSON" | jq -r '.id')"
  JAR_NAME="$(printf '%s' "$BUILD_JSON" | jq -r '.downloads["server:default"].name')"
  JAR_URL="$(printf '%s' "$BUILD_JSON" | jq -r '.downloads["server:default"].url')"
  JAR_SHA256="$(printf '%s' "$BUILD_JSON" | jq -r '.downloads["server:default"].checksums.sha256 // empty')"
  [[ -n "$JAR_URL" && "$JAR_URL" != "null" ]] || err "Failed to resolve download URL for ${ENGINE} ${RESOLVED_VER} build ${BUILD_NUM}."

  log "Downloading ${JAR_NAME} (${RESOLVED_VER} build ${BUILD_NUM})"
  download_file "$JAR_URL" "${INSTALL_DIR}/server.jar"
  if [[ -n "$JAR_SHA256" ]]; then
    printf '%s  %s\n' "$JAR_SHA256" "${INSTALL_DIR}/server.jar" | sha256sum -c -
  fi
fi

log "Downloading Geyser-Spigot and Floodgate-Spigot (GeyserMC API v2)..."
download_file \
  "https://download.geysermc.org/v2/projects/geyser/versions/latest/builds/latest/downloads/spigot" \
  "${INSTALL_DIR}/plugins/Geyser-Spigot.jar"
download_file \
  "https://download.geysermc.org/v2/projects/floodgate/versions/latest/builds/latest/downloads/spigot" \
  "${INSTALL_DIR}/plugins/floodgate-spigot.jar"

resolve_modrinth_url() {
  local slug="$1"
  local loader_primary="$2"
  local url=""
  url="$(curl -fsSL "https://api.modrinth.com/v2/project/${slug}/version?loaders=%5B%22${loader_primary}%22%5D" | jq -r '.[0].files[0].url // empty')"
  if [[ -z "$url" && "$loader_primary" != "paper" ]]; then
    url="$(curl -fsSL "https://api.modrinth.com/v2/project/${slug}/version?loaders=%5B%22paper%22%5D" | jq -r '.[0].files[0].url // empty')"
  fi
  printf '%s' "$url"
}

log "Downloading Chunky (Modrinth API v2)..."
if [[ "$DRY_RUN" -eq 1 ]]; then
  printf '[dry-run] Resolve Modrinth slug=chunky loader=%s -> %s/plugins/Chunky.jar\n' "$ENGINE" "$INSTALL_DIR"
else
  CHUNKY_URL="$(resolve_modrinth_url "chunky" "$ENGINE")"
  [[ -n "$CHUNKY_URL" ]] || err "Failed to resolve Chunky download URL from Modrinth."
  download_file "$CHUNKY_URL" "${INSTALL_DIR}/plugins/Chunky.jar"
fi

if [[ "$ENGINE" == "folia" || "$FORCE_SPARK" -eq 1 ]]; then
  log "Downloading spark (official sparkapi.lucko.me/download/bukkit)..."
  download_file "https://sparkapi.lucko.me/download/bukkit" "${INSTALL_DIR}/plugins/spark.jar"
else
  log "Paper 1.21+ bundles spark natively; skipping separate spark download (use --force-spark to override)."
fi

if [[ "$WITH_ADDONS" -eq 1 ]]; then
  log "Downloading trusted community addon: LuckPerms (metadata.luckperms.net)..."
  if [[ "$DRY_RUN" -eq 1 ]]; then
    printf '[dry-run] Resolve https://metadata.luckperms.net/data/all (.downloads.bukkit) -> %s/plugins/LuckPerms.jar\n' "$INSTALL_DIR"
  else
    LP_URL="$(curl -fsSL -A "$PAPER_UA" "https://metadata.luckperms.net/data/all" | jq -r '.downloads.bukkit // empty')"
    [[ -n "$LP_URL" ]] || err "Failed to resolve LuckPerms download URL."
    download_file "$LP_URL" "${INSTALL_DIR}/plugins/LuckPerms.jar"
  fi
fi

if [[ "$WITH_VOICE" -eq 1 ]]; then
  log "Downloading Simple Voice Chat (Modrinth API v2; Java-only UDP 24454 — Bedrock unsupported)..."
  if [[ "$DRY_RUN" -eq 1 ]]; then
    printf '[dry-run] Resolve Modrinth slug=simple-voice-chat loader=%s -> %s/plugins/voicechat-bukkit.jar\n' "$ENGINE" "$INSTALL_DIR"
  else
    VOICE_URL="$(resolve_modrinth_url "simple-voice-chat" "$ENGINE")"
    [[ -n "$VOICE_URL" ]] || err "Failed to resolve Simple Voice Chat download URL from Modrinth."
    download_file "$VOICE_URL" "${INSTALL_DIR}/plugins/voicechat-bukkit.jar"
  fi
fi

# 7b. Optional Gradle plugin build helper
if [[ "$BUILD_PLUGIN" -eq 1 ]]; then
  log "Building PiScaleMC plugin from ${PLUGIN_SRC_DIR}..."
  if [[ "$DRY_RUN" -eq 1 ]]; then
    printf '[dry-run] Build Gradle project in %s and copy jar to %s/plugins/PiScaleMC.jar\n' "$PLUGIN_SRC_DIR" "$INSTALL_DIR"
  elif [[ ! -d "$PLUGIN_SRC_DIR" ]]; then
    warn "Plugin source directory not found: ${PLUGIN_SRC_DIR}; skipping Gradle build."
  else
    if [[ -x "${PLUGIN_SRC_DIR}/gradlew" ]]; then
      (cd "$PLUGIN_SRC_DIR" && ./gradlew --no-daemon build)
    elif command -v gradle >/dev/null 2>&1; then
      GRADLE_MAJOR="$(gradle --version 2>/dev/null | awk '/^Gradle / {split($2, a, "."); print a[1]; exit}' || echo 0)"
      if [[ "$GRADLE_MAJOR" =~ ^[0-9]+$ && "$GRADLE_MAJOR" -ge 8 ]]; then
        (cd "$PLUGIN_SRC_DIR" && gradle --no-daemon build)
      else
        warn "System Gradle (${GRADLE_MAJOR}.x) is too old for Kotlin DSL + Java 21 (need Gradle 8.x+; Debian apt often ships 4.4.1)."
        warn "Download the pre-built PiScaleMC-*.jar from GitHub Actions/Releases or install portable Gradle 8.10.2 (see plugin/BUILD.md)."
      fi
    else
      warn "Neither ./gradlew nor system Gradle 8+ found. Download the pre-built PiScaleMC-*.jar from GitHub Releases or install portable Gradle 8.10.2 (see plugin/BUILD.md)."
    fi
    BUILT_JAR="$(find "${PLUGIN_SRC_DIR}/build/libs" -maxdepth 1 -type f -name '*.jar' ! -name '*-sources.jar' ! -name '*-javadoc.jar' 2>/dev/null | head -n 1 || true)"
    if [[ -n "$BUILT_JAR" ]]; then
      cp "$BUILT_JAR" "${INSTALL_DIR}/plugins/PiScaleMC.jar"
      log "Installed built plugin: ${BUILT_JAR} -> ${INSTALL_DIR}/plugins/PiScaleMC.jar"
    fi
  fi
fi

# 8. Install launcher script & configs
if [[ -f "${SCRIPT_DIR}/start.sh" ]]; then
  run_cmd cp "${SCRIPT_DIR}/start.sh" "${INSTALL_DIR}/start.sh"
  run_cmd chmod +x "${INSTALL_DIR}/start.sh"
else
  warn "start.sh not found next to setup-pi.sh; copy it manually."
fi

CONFIG_SRC="${SCRIPT_DIR}/configs/${PROFILE}"
copy_cfg() {
  local src="$1"
  local dst="$2"
  if [[ ! -f "$src" ]]; then
    warn "Missing config template: $src"
    return
  fi
  if [[ -f "$dst" && "$FORCE_CONFIGS" -eq 0 ]]; then
    log "Keeping existing config: $dst (use --force-configs to overwrite)"
    return
  fi
  run_cmd mkdir -p "$(dirname "$dst")"
  run_cmd cp "$src" "$dst"
}

if [[ -d "$CONFIG_SRC" ]]; then
  log "Installing tuned '${PROFILE}' configs..."
  copy_cfg "${CONFIG_SRC}/server.properties" "${INSTALL_DIR}/server.properties"
  copy_cfg "${CONFIG_SRC}/bukkit.yml" "${INSTALL_DIR}/bukkit.yml"
  copy_cfg "${CONFIG_SRC}/spigot.yml" "${INSTALL_DIR}/spigot.yml"
  copy_cfg "${CONFIG_SRC}/paper-global.yml" "${INSTALL_DIR}/config/paper-global.yml"
  copy_cfg "${CONFIG_SRC}/paper-world-defaults.yml" "${INSTALL_DIR}/config/paper-world-defaults.yml"
  copy_cfg "${CONFIG_SRC}/geyser-config.yml" "${INSTALL_DIR}/plugins/Geyser-Spigot/config.yml"
fi

# Accept EULA reminder (do not silently auto-accept without user awareness)
if [[ ! -f "${INSTALL_DIR}/eula.txt" ]]; then
  log "Creating eula.txt with eula=false (review Mojang EULA and set eula=true before starting)."
  write_file "${INSTALL_DIR}/eula.txt" <<'EOF'
# By changing the setting below to TRUE you are indicating your agreement to Mojang's EULA (https://aka.ms/MinecraftEULA).
eula=false
EOF
fi

# 9. Install systemd unit
if [[ -f "${SCRIPT_DIR}/piscalemc.service" ]]; then
  log "Installing /etc/systemd/system/piscalemc.service"
  if [[ "$DRY_RUN" -eq 1 ]]; then
    printf '[dry-run] Would install piscalemc.service tailored for dir=%s user=%s profile=%s\n' "$INSTALL_DIR" "$SERVICE_USER" "$PROFILE"
  else
    sed \
      -e "s|/opt/piscalemc|${INSTALL_DIR}|g" \
      -e "s|User=piscalemc|User=${SERVICE_USER}|g" \
      -e "s|Group=piscalemc|Group=${SERVICE_USER}|g" \
      -e "s|--profile vanilla-faithful|--profile ${PROFILE}|g" \
      "${SCRIPT_DIR}/piscalemc.service" >/etc/systemd/system/piscalemc.service
  fi
else
  warn "piscalemc.service not found next to setup-pi.sh; install manually."
fi

# Optional official playit.gg agent installation
if [[ "$INSTALL_PLAYIT" -eq 1 ]]; then
  log "Installing official playit.gg agent (packages.playit.gg)..."
  if [[ "$DRY_RUN" -eq 1 ]]; then
    printf '[dry-run] Add playit.gg GPG keyring (/usr/share/keyrings/playit.gpg) + playit-debian.list and apt-get install -y playit\n'
  elif ! command -v playit >/dev/null 2>&1; then
    curl -fsSL https://packages.playit.gg/keys/playit.gpg | gpg --dearmor --yes -o /usr/share/keyrings/playit.gpg
    chmod 0644 /usr/share/keyrings/playit.gpg
    curl -fsSL -o /etc/apt/sources.list.d/playit.list https://packages.playit.gg/repo-files/playit-debian.list
    env DEBIAN_FRONTEND=noninteractive apt-get update -qq
    env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends playit
    log "playit installed! Run 'playit setup' once to link your tunnel."
  else
    log "playit is already installed."
  fi
fi

# Ownership & systemd reload
run_cmd chown -R "${SERVICE_USER}:${SERVICE_USER}" "$INSTALL_DIR"

# Optional ufw firewall hardening
if [[ "$ENABLE_FIREWALL" -eq 1 ]]; then
  log "Configuring ufw firewall (use_playit=${USE_PLAYIT})..."
  run_cmd ufw default deny incoming
  run_cmd ufw default allow outgoing
  run_cmd ufw limit 22/tcp comment 'Rate-limit SSH'
  if [[ "$USE_PLAYIT" -eq 1 ]]; then
    log "Skipping inbound Minecraft ports (25565/tcp, 19132/udp) because --use-playit is enabled."
  else
    run_cmd ufw allow 25565/tcp comment 'Minecraft Java'
    run_cmd ufw allow 19132/udp comment 'Minecraft Bedrock (Geyser)'
  fi
  run_cmd ufw --force enable
fi

run_cmd systemctl daemon-reload
run_cmd systemctl enable piscalemc-governor.service
if [[ "$USE_TMPFS" -eq 1 ]]; then
  run_cmd systemctl enable --now piscalemc-sync.timer || warn "Could not start piscalemc-sync.timer yet."
fi
run_cmd systemctl enable piscalemc.service

log "Setup complete!"
log "Next steps:"
log "  1. Copy your built PiScaleMC plugin jar into ${INSTALL_DIR}/plugins/ (or pass --build-plugin)"
log "  2. Edit ${INSTALL_DIR}/eula.txt and set eula=true"
log "  3. Start service: sudo systemctl start piscalemc.service"
log "  4. Tail logs:     sudo journalctl -u piscalemc.service -f"
