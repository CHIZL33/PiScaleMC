#!/usr/bin/env bash
# PiScaleMC Universal macOS Setup Script (Intel x86_64 & Apple Silicon arm64)
# Great for repurposing an old MacBook Air/Pro, Mac mini, or iMac as a 24/7 Minecraft server.
# Idempotent, LF-only bash with --dry-run support.

set -euo pipefail

ENGINE="folia"
ENGINE_EXPLICIT=0
PROFILE="vanilla-faithful"
MC_VERSION="1.21.4"
INSTALL_DIR="${HOME}/piscalemc-server"
DRY_RUN=0
FORCE_CONFIGS=0
FORCE_SPARK=0
WITH_ADDONS=0
DIRECT_TEMURIN=0
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

usage() {
  cat <<'EOF'
Usage: setup-mac.sh [OPTIONS]

Options:
  --engine folia|paper          Server engine to install (default: auto; paper on <=2 physical cores, else folia)
  --profile vanilla-faithful|extreme
                                Config profile to install (default: vanilla-faithful)
  --mc-version <ver|latest>     Minecraft version (default: 1.21.4; 'latest' may pull untested 26.x)
  --install-dir <path>          Installation directory (default: ~/piscalemc-server)
  --direct-temurin              Download Adoptium Temurin OpenJDK 21 JRE directly (great for macOS 11/12)
  --with-addons                 Download trusted community addon (LuckPerms)
  --force-configs               Overwrite existing server config files
  --force-spark                 Download spark jar even on Paper 1.21+ (which bundles spark)
  --dry-run                     Print actions without making changes
  -h, --help                    Show this help message
EOF
}

log() {
  printf '[piscalemc-mac] %s\n' "$*"
}

warn() {
  printf '[piscalemc-mac][WARN] %s\n' "$*" >&2
}

err() {
  printf '[piscalemc-mac][ERROR] %s\n' "$*" >&2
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
    --engine)
      ENGINE="${2:?missing value for --engine}"
      ENGINE_EXPLICIT=1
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
    --direct-temurin)
      DIRECT_TEMURIN=1
      shift
      ;;
    --with-addons)
      WITH_ADDONS=1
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

OS_NAME="$(uname -s)"
ARCH="$(uname -m)"
if [[ "$OS_NAME" != "Darwin" ]]; then
  warn "Detected OS '${OS_NAME}' (not macOS/Darwin). Continuing in preview/dry-run compatible mode."
else
  log "Detected macOS (${ARCH})."
fi

if [[ "$ARCH" == "arm64" ]]; then
  log "Apple Silicon detected — OpenJDK 21 native ARM64 gives strong single-thread TPS."
elif [[ "$ARCH" == "x86_64" ]]; then
  log "Intel Mac detected — OpenJDK 21 x86_64 works great (keep plugged in & cool!)."
fi

# Auto-select Paper on <=2 physical cores (e.g. 2014 MacBook Air) unless --engine was explicitly set
if [[ "$ENGINE_EXPLICIT" -eq 0 ]]; then
  PHYS_CORES=""
  if [[ "$OS_NAME" == "Darwin" ]]; then
    PHYS_CORES="$(sysctl -n hw.physicalcpu 2>/dev/null || true)"
  fi
  if [[ -n "$PHYS_CORES" && "$PHYS_CORES" =~ ^[0-9]+$ && "$PHYS_CORES" -le 2 ]]; then
    ENGINE="paper"
    log "Detected ${PHYS_CORES} physical core(s) — auto-selecting 'paper' (avoids Folia thread-pool overhead on dual-core Macs)."
  fi
fi

# Detect macOS version for Big Sur / Monterey Homebrew caveat
MACOS_MAJOR=0
if [[ "$OS_NAME" == "Darwin" ]] && command -v sw_vers >/dev/null 2>&1; then
  MACOS_VER="$(sw_vers -productVersion 2>/dev/null || echo "0")"
  MACOS_MAJOR="${MACOS_VER%%.*}"
  if [[ "$MACOS_MAJOR" =~ ^[0-9]+$ && "$MACOS_MAJOR" -lt 13 ]]; then
    log "macOS ${MACOS_VER} detected (<13): Homebrew dropped support for older macOS — using direct Adoptium Temurin OpenJDK 21 download."
    DIRECT_TEMURIN=1
  fi
fi

TEMURIN_ARCH="x64"
if [[ "$ARCH" == "arm64" ]]; then
  TEMURIN_ARCH="aarch64"
fi
TEMURIN_URL="https://api.adoptium.net/v3/binary/latest/21/ga/mac/${TEMURIN_ARCH}/jre/hotspot/normal/eclipse"

# 1. Check / install Java 21 + curl + jq
JAVA_HINT="java"
if [[ "$DIRECT_TEMURIN" -eq 1 ]] || ! command -v brew >/dev/null 2>&1; then
  if ! command -v brew >/dev/null 2>&1 && [[ "$DIRECT_TEMURIN" -eq 0 ]]; then
    warn "Homebrew not found — falling back to direct Adoptium Temurin OpenJDK 21 JRE download into ${INSTALL_DIR}/jdk21."
  fi
  run_cmd mkdir -p "${INSTALL_DIR}/jdk21"
  TEMURIN_TGZ="${INSTALL_DIR}/jdk21/temurin21.tar.gz"
  if [[ "$DRY_RUN" -eq 1 ]]; then
    printf '[dry-run] curl -fsSL -L "%s" -o "%s"\n' "$TEMURIN_URL" "$TEMURIN_TGZ"
    printf '[dry-run] tar -xzf "%s" -C "%s/jdk21" --strip-components=1\n' "$TEMURIN_TGZ" "$INSTALL_DIR"
    JAVA_HINT="${INSTALL_DIR}/jdk21/Contents/Home/bin/java"
  else
    log "Downloading Adoptium Temurin OpenJDK 21 JRE (${TEMURIN_ARCH}) into ${INSTALL_DIR}/jdk21..."
    curl -fsSL -L --retry 3 --retry-delay 2 "$TEMURIN_URL" -o "$TEMURIN_TGZ"
    tar -xzf "$TEMURIN_TGZ" -C "${INSTALL_DIR}/jdk21" --strip-components=1
    rm -f "$TEMURIN_TGZ"
    if [[ -x "${INSTALL_DIR}/jdk21/Contents/Home/bin/java" ]]; then
      JAVA_HINT="${INSTALL_DIR}/jdk21/Contents/Home/bin/java"
    elif [[ -x "${INSTALL_DIR}/jdk21/bin/java" ]]; then
      JAVA_HINT="${INSTALL_DIR}/jdk21/bin/java"
    fi
  fi
else
  BREW_PKGS=(openjdk@21 curl jq)
  for pkg in "${BREW_PKGS[@]}"; do
    if brew list --formula "$pkg" >/dev/null 2>&1; then
      log "Homebrew package already installed: ${pkg}"
    else
      log "Installing Homebrew package: ${pkg}"
      run_cmd brew install "$pkg"
    fi
  done
  BREW_PREFIX="$(brew --prefix openjdk@21 2>/dev/null || true)"
  if [[ -n "$BREW_PREFIX" && -x "${BREW_PREFIX}/bin/java" ]]; then
    JAVA_HINT="${BREW_PREFIX}/bin/java"
  fi
fi

# 2. Create server directories
run_cmd mkdir -p "$INSTALL_DIR" "$INSTALL_DIR/plugins" "$INSTALL_DIR/backups" "$INSTALL_DIR/logs"

# 3. Download server jar + plugins (same live-verified APIs as setup-pi.sh)
PAPER_UA="PiScaleMC-setup-mac/1.0 (https://github.com/piscalemc/piscalemc)"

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

log "Resolving ${ENGINE} (${MC_VERSION}) from PaperMC Fill v3 API..."
PAPER_API="https://fill.papermc.io/v3/projects/${ENGINE}"
if [[ "$DRY_RUN" -eq 1 ]]; then
  printf '[dry-run] Query %s (User-Agent: %s) for version=%s and latest build jar\n' "$PAPER_API" "$PAPER_UA" "$MC_VERSION"
  download_file "${PAPER_API}/versions/${MC_VERSION}/builds/latest" "${INSTALL_DIR}/server.jar"
else
  if [[ "$MC_VERSION" == "latest" ]]; then
    RESOLVED_VER="$(curl -fsSL -A "$PAPER_UA" "$PAPER_API" | jq -r '[.versions[] | .[]] | .[0]')"
  else
    RESOLVED_VER="$MC_VERSION"
  fi
  [[ -n "$RESOLVED_VER" && "$RESOLVED_VER" != "null" ]] || err "Failed to resolve ${ENGINE} version from Fill v3 API."

  BUILD_JSON="$(curl -fsSL -A "$PAPER_UA" "${PAPER_API}/versions/${RESOLVED_VER}/builds/latest")"
  BUILD_NUM="$(printf '%s' "$BUILD_JSON" | jq -r '.id')"
  JAR_NAME="$(printf '%s' "$BUILD_JSON" | jq -r '.downloads["server:default"].name')"
  JAR_URL="$(printf '%s' "$BUILD_JSON" | jq -r '.downloads["server:default"].url')"
  JAR_SHA256="$(printf '%s' "$BUILD_JSON" | jq -r '.downloads["server:default"].checksums.sha256 // empty')"
  [[ -n "$JAR_URL" && "$JAR_URL" != "null" ]] || err "Failed to resolve download URL for ${ENGINE} ${RESOLVED_VER} build ${BUILD_NUM}."

  log "Downloading ${JAR_NAME} (${RESOLVED_VER} build ${BUILD_NUM})"
  download_file "$JAR_URL" "${INSTALL_DIR}/server.jar"
  if [[ -n "$JAR_SHA256" ]]; then
    if command -v shasum >/dev/null 2>&1; then
      printf '%s  %s\n' "$JAR_SHA256" "${INSTALL_DIR}/server.jar" | shasum -a 256 -c -
    elif command -v sha256sum >/dev/null 2>&1; then
      printf '%s  %s\n' "$JAR_SHA256" "${INSTALL_DIR}/server.jar" | sha256sum -c -
    fi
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
  url="$(curl -fsSL -A "$PAPER_UA" "https://api.modrinth.com/v2/project/${slug}/version?loaders=%5B%22${loader_primary}%22%5D" | jq -r '.[0].files[0].url // empty')"
  if [[ -z "$url" && "$loader_primary" != "paper" ]]; then
    url="$(curl -fsSL -A "$PAPER_UA" "https://api.modrinth.com/v2/project/${slug}/version?loaders=%5B%22paper%22%5D" | jq -r '.[0].files[0].url // empty')"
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

# 4. Copy universal launcher & configs
if [[ -f "${SCRIPT_DIR}/start.sh" ]]; then
  run_cmd cp "${SCRIPT_DIR}/start.sh" "${INSTALL_DIR}/start.sh"
  run_cmd chmod +x "${INSTALL_DIR}/start.sh"
fi

CONFIG_SRC="${SCRIPT_DIR}/configs/${PROFILE}"
copy_cfg() {
  local src="$1"
  local dst="$2"
  [[ -f "$src" ]] || return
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

if [[ ! -f "${INSTALL_DIR}/eula.txt" ]]; then
  if [[ "$DRY_RUN" -eq 1 ]]; then
    printf '[dry-run] Would create %s/eula.txt with eula=false\n' "$INSTALL_DIR"
  else
    cat >"${INSTALL_DIR}/eula.txt" <<'EOF'
# By changing the setting below to TRUE you are indicating your agreement to Mojang's EULA (https://aka.ms/MinecraftEULA).
eula=false
EOF
  fi
fi

log "macOS setup complete!"
log "Next steps:"
log "  1. Copy PiScaleMC-*.jar into ${INSTALL_DIR}/plugins/"
log "  2. Set eula=true in ${INSTALL_DIR}/eula.txt"
log "  3. Launch without sleep using caffeinate (keeps an old MacBook awake):"
log "     cd ${INSTALL_DIR} && JAVA_BIN=\"${JAVA_HINT}\" caffeinate -dimsu ./start.sh --profile ${PROFILE} --gc auto --jar server.jar"
log "  (Tip: leave a MacBook lid slightly cracked for airflow & monitor battery health when plugged in 24/7.)"
