# PiScaleMC

[![CI](https://github.com/CHIZL33/PiScaleMC/actions/workflows/ci.yml/badge.svg)](https://github.com/CHIZL33/PiScaleMC/actions/workflows/ci.yml)
[![Latest Release](https://img.shields.io/github/v/release/CHIZL33/PiScaleMC?include_prereleases&sort=semver)](https://github.com/CHIZL33/PiScaleMC/releases)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

Open-source performance, crossplay, and flash-survival suite targeting **25–50+ simultaneous Java + Bedrock players** on a **Raspberry Pi 5 16GB** — and cleanly adaptable to any **old MacBook, thrifted Dell OptiPlex/Latitude PC, Linux box, or SBC** with modest cores and slow disk I/O.

> **Pre-built Release (`v1.3.1`):** Download `PiScaleMC-1.3.1.jar`, `PiScaleMC-Desktop.zip`, `PiScaleMC-launcher.zip`, and `SHA256SUMS.txt` from [GitHub Releases](https://github.com/CHIZL33/PiScaleMC/releases) (automatically verified and downloaded by `launcher/manage_server.py` if no local JAR is present).

## What's New in `v1.3.1`

- **Built-In Mod Browser (`desktop/`, `launcher/addon_manager.py`):** Browse Modrinth's live catalog right inside the Desktop App with **Plugins / Mods / Modpacks / Datapacks** tabs, sort (`Most Downloaded`, `Relevance`, `Recently Updated`, `Newest`), category chips (`Optimization`, `Worldgen`, `Utility`, `Management`, `Adventure`, `Technology`, `Storage`, `Equipment`), server-compatible-only filter, pagination, **Installed** badges, an inline **Versions Picker** drawer, and 1-click SHA-512 verified installs (including full `.mrpack` modpack unpacking).

*Builds directly on `v1.3.0`: PiScaleMC Desktop App (`desktop/`), Addons Manager, Headless Background Phone Remote & Auto-Idle-Hibernate, and 2014 MacBook Air support.*

- **PiScaleMC Desktop App (`desktop/`):** Zero-dependency dark utility UI (`Launch-App.vbs` on Windows, `Launch-App.command` on macOS) with live inline SVG TPS sparkline, interactive visual walkthroughs with spotlight arrows, strict CSP (`script-src 'self'`), DNS-rebinding protection, and `ANTI_SLOP.md` compliance.
- **Mod, Plugin & Modpack Manager (`launcher/addon_manager.py`):** Local import of `.jar` (Paper/Folia plugins auto-routed to `plugins/`, Fabric/NeoForge mods to `mods/`), vanilla datapack `.zip`, Modrinth `.mrpack` (safe override extraction, client-only skipping, SHA-512 verified downloads), and CurseForge `.zip` overrides, plus Modrinth v2 search and 1-click SHA-512 verified installs, enable/disable toggle, and remove.
- **Headless Background Phone Remote & Auto-Idle-Hibernate (`launcher/process_runner.py`, `launcher/admin_panel.py`, `desktop/background_remote.py`):** Windowless, taskbar-free background host controlled from a phone browser with PIN protection, **Start / Eco Low-RAM Start / Sleep (~10 MB) / Stop (Free All RAM)** controls, and configurable automatic idle hibernation to `sleep_proxy.py`.
- **Household & Older Device Support (`deploy/setup-mac.sh`, `docs/HOUSEHOLD_DEVICES_GUIDE.md`):** 2014 MacBook Air `--direct-temurin` fallback, dual-core auto-Paper selection, and low-RAM tuning.

*Also includes all `v1.2.0` and `v1.1.0` features: Dual Java + Bedrock Wake-on-Demand (`sleep_proxy.py`), PIN-Protected Mobile Host Controls (`admin_panel.py`), Per-Chunk Lag Culprit Isolation (`/piscalemc top`), Built-in `playit.gg` Public Tunnel Mode, and opt-in Smart Safe Idle Restarts.*

---

## 60-Second Quickstart

1. **Download or clone** this repository (or grab `PiScaleMC-launcher.zip` from [GitHub Releases](https://github.com/CHIZL33/PiScaleMC/releases)).
2. **Launch the control panel** inside [launcher/](launcher/):
   - **Windows:** double-click `Launch-PiScaleMC.bat`
   - **macOS:** right-click → Open `Launch-PiScaleMC.command`
   - **Linux / Raspberry Pi 5:** `bash launcher/launch-piscalemc.sh`
3. Pick **`[8] Hardware Check & Apply Recommended Protocol`** to auto-probe your CPU, RAM, and `server_dir` 4K `fsync` latency, then run **`[1] First-Time Setup Wizard`**.

Or provision a fresh **Raspberry Pi OS Lite (64-bit)** server in one command (full walkthrough in [deploy/PI5_QUICKSTART.md](deploy/PI5_QUICKSTART.md)):

```bash
git clone https://github.com/CHIZL33/PiScaleMC.git && cd PiScaleMC && chmod +x deploy/*.sh && sudo ./deploy/setup-pi.sh --engine folia --profile vanilla-faithful --with-addons --enable-firewall --install-playit
```

Then accept the Mojang EULA and start the service:

```bash
sudo sed -i 's/eula=false/eula=true/' /opt/piscalemc/eula.txt
sudo systemctl enable --now piscalemc.service
sudo journalctl -u piscalemc.service -f
```

---

## Supported Hardware Matrix

| Platform | Setup Path | Engine / Heap Guidance | Notes |
| :--- | :--- | :--- | :--- |
| **Raspberry Pi 5 16GB** (`aarch64`) | [deploy/PI5_QUICKSTART.md](deploy/PI5_QUICKSTART.md) (`setup-pi.sh`) | Folia, `10G` (w/ `3G tmpfs`) / `11G` (w/o), G1GC | Full `vcgencmd` thermal/throttle telemetry, PWM fan curve, `UFW` + `fail2ban` + `playit.gg`, USB Black-Box Vault |
| **Thrifted Linux PC** (OptiPlex, ThinkCentre, EliteDesk) | [docs/THRIFT_HARDWARE_GUIDE.md](docs/THRIFT_HARDWARE_GUIDE.md) (`setup-pi.sh` / `start.sh`) | Auto-sized (`2G`–`12G`); Folia on `>=4` physical cores, Paper on `<=2` | Cross-platform `server_dir` 4K `fsync` probe + physical-core detection |
| **macOS** (Intel `x86_64` & Apple Silicon `arm64`) | `deploy/setup-mac.sh` / `Launch-PiScaleMC.command` | Homebrew `openjdk@21`, auto-sized heap, G1GC | Wrapped with `caffeinate -dimsu` to prevent sleep; see MacBook thermal/battery tips |
| **Windows 10/11** | `Launch-PiScaleMC.bat` / `deploy/build-and-run-windows.ps1` | Temurin JDK 21, auto-sized heap, G1GC | Tested live on `i7-1165G7` (`4c/8t`, `15.6 GB` RAM) |
| **Docker** (sandboxed testing) | [docker-compose.yml](docker-compose.yml) | Paper + Geyser isolated container | Zero host `systemd`/fan changes; safe for quick local trials |

---

## Verified Results (Pre-Hardware Live Testing)

| Check | Result |
| :--- | :--- |
| **Java 21 Gradle Build** | `PiScaleMC-1.3.1.jar` built cleanly with Temurin 21 + Gradle 8.10.2 |
| **Automated Test Suite (`main`)** | **150+ PASSED** (56 JUnit 5 + 96 Python tests across `desktop/`, `launcher/`, `tools/delta-prune/`, `benchmark/`) |
| **Live Paper 1.21.4 (build 232)** | Booted, hooked `DeltaTrackerBootstrap`, live profile switch, flushed `world.psdm`, **0 errors / 0 exceptions** |
| **Live Folia 1.21.4 (build 6, `v1.2.0`)** | Auto-detected `Platform: Folia`, region-safe scheduling, `/piscalemc top`, telemetry & flush, **0 errors / 0 `UnsupportedOperationException`** |
| **Real `.mca` Delta Pruning** | `3.55 MB / 3.62 MB` (**98.06% reclaimable**); `world-delta.tar.gz` = **`1.31%`** of raw; **8/8** dirty chunk NBT SHA-256 matched byte-for-byte |
| **Live Download APIs** | PaperMC Fill v3 (`paper`/`folia`), GeyserMC v2 (`Geyser`/`Floodgate`), Modrinth (`Chunky`), `sparkapi.lucko.me`, `metadata.luckperms.net` — all HTTP 200 |

### Real Live Stress-Test Benchmark (Folia 1.21.4 build 6 + Mineflayer `4.39.1`)

Measured on Windows 11 (`i7-1165G7` 4c/8t, `-Xms4G -Xmx8G`, `127.0.0.1:25577`) — **0 disconnects, 0 errors, 0 exceptions**, `25,398` total chunks loaded:

| Wave | Profile | Mode | Peak Online | Disconnects | Chunks Loaded | Avg Ping (`127.0.0.1`) |
| :--- | :--- | :--- | :---: | :---: | :---: | :---: |
| `bots_10_vf` | `vanilla-faithful` | `smp` (25s) | **10 / 10** | 0 | `1,830` | `0 ms` (37 samples) |
| `bots_25_vf` | `vanilla-faithful` | `explore` (25s) | **25 / 25** | 0 | `6,553` | `0 ms` (76 samples) |
| `bots_25_ex` | `extreme` | `explore` (25s) | **25 / 25** | 0 | `7,619` | `0 ms` (86 samples) |
| `bots_40_ex` | `extreme` | `smp` (25s) | **40 / 40** | 0 | `9,396` | `0 ms` (113 samples) |

- **Server snapshots:** `vanilla-faithful` (`10+25` bots) held **`19.77 TPS`** at **`1,378 / 8,192 MB`** (`16.8%`, `view=7/sim=5`, `dirty=85`); `extreme` (`25+40` bots) held **`19.65 TPS`** at **`2,092 / 8,192 MB`** (`25.5%`, `view=6/sim=4`, `dirty=159`).
- **Live TPS Governor hysteresis verified:** `OPTIMAL -> CRITICAL (14.20 TPS)` cold boot → `THROTTLED_HEAVY (19.87)` → `THROTTLED_LIGHT (19.77)` → live switch to `extreme` → `OPTIMAL (19.87)`.
- **Honest hardware caveat:** `127.0.0.1` loopback latency reports `0 ms` integer RTT, and the `i7-1165G7` laptop has faster IPC/SSD than a stock Pi 5 microSD card; real ARM64 thermal and microSD I/O validation happens on the Vilros Pi 5 16GB itself.

### Runtime Profiles & Modularity
- **`vanilla-faithful`** (default): preserves redstone, villagers, and farm mechanics (`view-distance=8`, `simulation-distance=5`).
- **`extreme`**: aggressive entity/mob/tick scaling for **50+ concurrent players** (`view-distance=6`, `simulation-distance=4`, `ALTERNATE_CURRENT` redstone).
- Switch live anytime: `/piscalemc profile vanilla-faithful|extreme`
- Every plugin subsystem is toggleable under `modules:` in `config.yml`, and PiScaleMC gracefully yields `/home`, `/tpa`, and `/rtp` if **EssentialsX** or **CMI** is detected.

---

## Repository Layout

| Path | Description |
| :--- | :--- |
| [plugin/](plugin/) | Java 21 **Paper + Folia** plugin (`v1.3.1`, `folia-supported: true`): TPS governor, per-chunk lag culprit isolation (`/piscalemc top`), entity caps, `HostProfile`, modular `config.yml`, EssentialsX/CMI conflict yielding, opt-in safe idle restarts, telemetry collector, and `PSDM` delta tracker ([plugin/BUILD.md](plugin/BUILD.md)) |
| [desktop/](desktop/) | Zero-dependency Desktop App (`app_server.py`, `Launch-App.vbs`, `Launch-App.command`, `background_remote.py`, `Start-Background-Remote.vbs`, `Stop-Background-Remote.vbs`) with live TPS sparkline, visual spotlight guides, Addons Manager UI, and Headless Phone Remote UI |
| [tools/delta-prune/](tools/delta-prune/) | Zero-dependency Python 3 CLI (`inspect`, `prune`, `pack`, `restore`, `report`, `bench`) matching `DeltaManifestCodec.java` byte-for-byte ([tools/delta-prune/README.md](tools/delta-prune/README.md)) |
| [launcher/](launcher/) | Cross-platform double-click control panel (`manage_server.py` with GitHub Release SHA-256 auto-download, `playit.gg` tunnel mode, `sleep_proxy.py` dual Java TCP + Bedrock UDP wake proxy, `admin_panel.py` PIN-protected mobile host controls), adaptive CPU×RAM protocol selector (`hardware_protocol.py` v2), toggles, Owners/Admins/Whitelist, and built-in tutorials ([launcher/README.md](launcher/README.md)) |
| [deploy/](deploy/) | Pi 5 & macOS setup (`setup-pi.sh`, `setup-mac.sh`), cross-platform RAM auto-heap launcher (`start.sh`), `piscalemc.service`, `usb-vault-backup.sh`, `pi5-fan-curve.conf`, Windows helpers, and [deploy/PI5_QUICKSTART.md](deploy/PI5_QUICKSTART.md) |
| [web/status-widget/](web/status-widget/) | Zero-CDN drop-in server status widget (`index.html`) |
| [benchmark/](benchmark/) | Zero-dependency benchmark harness (`run_bench.py`, `analyze_results.py`), offline zero-CDN dashboard (`dashboard.html`, `serve_dashboard.py`), and Mineflayer 1–60 bot runner ([benchmark/bots/README.md](benchmark/bots/README.md)) |
| [docs/](docs/) | [RESEARCH_REPORT.md](docs/RESEARCH_REPORT.md), [ARCHITECTURE.md](docs/ARCHITECTURE.md), [THRIFT_HARDWARE_GUIDE.md](docs/THRIFT_HARDWARE_GUIDE.md), [DOMAIN_SETUP.md](docs/DOMAIN_SETUP.md), [HOME_IP_SAFETY_GUIDE.md](docs/HOME_IP_SAFETY_GUIDE.md), [BEDROCK_SIMPLE_JOIN_RESEARCH.md](docs/BEDROCK_SIMPLE_JOIN_RESEARCH.md), [NO_DOMAIN_AND_FALLBACK_GUIDE.md](docs/NO_DOMAIN_AND_FALLBACK_GUIDE.md), [VERIFICATION_AND_PC_TEST_GUIDE.md](docs/VERIFICATION_AND_PC_TEST_GUIDE.md), [OPTIMIZATION_CHANGELOG.md](docs/OPTIMIZATION_CHANGELOG.md), and [SPAWN_MAP_PICKS.md](docs/SPAWN_MAP_PICKS.md) |
| [.github/workflows/](.github/workflows/) | `ci.yml` (all 4 test suites on push/PR) and `release.yml` (`v*` tag build + `SHA256SUMS.txt` + `PiScaleMC-launcher.zip` GitHub Release) |

## Quick Local Checks

```bash
python3 -m unittest discover -s tools/delta-prune -p "test_*.py" -v
python3 -m unittest discover -s benchmark -p "test_*.py" -v
python3 -m unittest discover -s launcher -p "test_*.py" -v
bash -n deploy/setup-pi.sh deploy/setup-mac.sh deploy/start.sh deploy/usb-vault-backup.sh launcher/launch-piscalemc.sh launcher/Launch-PiScaleMC.command
node --check benchmark/bots/load_bots.js
```

## License

Released under the [MIT License](LICENSE).
