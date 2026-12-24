# PiScaleMC

Open-source performance, crossplay, and microSD-survival suite targeting **25–50+ simultaneous Java + Bedrock players** on a **stock Vilros Raspberry Pi 5 16GB Starter Kit** (4x Cortex-A76 @ 2.4GHz, 16GB LPDDR4X RAM, microSD storage, active cooling) — and cleanly generalizable to any older PC/SBC with modest cores and slow disk I/O.

> **Custom domain (`play.chez.games`):** See [docs/DOMAIN_SETUP_CHEZ_GAMES.md](docs/DOMAIN_SETUP_CHEZ_GAMES.md) for DNS-only records (Java `25565` + Bedrock/Geyser UDP `19132`), Dynamic DNS, and zero-port-forward options (`playit.gg` / Tailscale VPS).

## Verified Results (Pre-Hardware Live Testing)

| Check | Result |
| :--- | :--- |
| **Java 21 Gradle Build** | `PiScaleMC-0.1.0-SNAPSHOT.jar` built cleanly with Temurin 21 + Gradle 8.10.2 |
| **Automated Test Suite (`main`)** | **77/77 PASSED** (`42` JUnit 5 + `27` `delta-prune` + `8` `benchmark`) |
| **Live Paper 1.21.4 (build 232)** | Booted, hooked `DeltaTrackerBootstrap`, live profile switch, flushed `world.psdm`, **0 errors / 0 exceptions** |
| **Live Folia 1.21.4 (build 6)** | Auto-detected `Platform: Folia`, region-safe scheduling & flush, **0 errors / 0 `UnsupportedOperationException`** |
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

## One-Command Raspberry Pi 5 Install

After flashing **Raspberry Pi OS Lite (64-bit)** and connecting via SSH (full unboxing walkthrough in [deploy/TOMORROW_PI5_QUICKSTART.md](deploy/TOMORROW_PI5_QUICKSTART.md)):

```bash
git clone https://github.com/<your-user>/piscalemc.git && cd piscalemc && chmod +x deploy/*.sh && sudo ./deploy/setup-pi.sh --engine folia --profile vanilla-faithful
```

Then accept the Mojang EULA, copy your built `PiScaleMC-*.jar` (from CI artifact or `--build-plugin`) into `/opt/piscalemc/plugins/`, and start the service:

```bash
sudo sed -i 's/eula=false/eula=true/' /opt/piscalemc/eula.txt
sudo systemctl start piscalemc.service
sudo journalctl -u piscalemc.service -f
```

### Runtime Profiles
- **`vanilla-faithful`** (default): preserves redstone, villagers, and farm mechanics (`view-distance=8`, `simulation-distance=5`, up to ~35 players).
- **`extreme`**: aggressive entity/mob/tick scaling for **50+ concurrent players** (`view-distance=6`, `simulation-distance=4`).
- Switch live anytime: `/piscalemc profile vanilla-faithful|extreme`

## Repository Layout

| Path | Description |
| :--- | :--- |
| [plugin/](plugin/) | Java 21 **Paper + Folia** plugin (`folia-supported: true`), TPS governor with hysteresis, entity caps, `HostProfile`, idle maintenance + optional Chunky pause/resume, telemetry collector, and `PSDM` delta tracker ([plugin/BUILD.md](plugin/BUILD.md)) |
| [tools/delta-prune/](tools/delta-prune/) | Zero-dependency Python 3 CLI (`inspect`, `prune`, `pack`, `restore`, `report`, `bench`) matching `DeltaManifestCodec.java` byte-for-byte ([tools/delta-prune/README.md](tools/delta-prune/README.md)) |
| [deploy/](deploy/) | Idempotent Pi 5 setup (`setup-pi.sh` with 3G `tmpfs` write coalescing, Fill v3 downloads, microSD `sysctl`), hardware-aware launcher (`start.sh`), `piscalemc.service`, Windows helpers (`build-and-run-windows.ps1`, `push-to-pi.ps1`), and `vanilla-faithful`/`extreme` server configs ([deploy/TOMORROW_PI5_QUICKSTART.md](deploy/TOMORROW_PI5_QUICKSTART.md)) |
| [benchmark/](benchmark/) | Zero-dependency benchmark harness (`run_bench.py`, `analyze_results.py`), offline zero-CDN dashboard (`dashboard.html`, `serve_dashboard.py`), and Mineflayer 1–60 bot runner ([benchmark/bots/README.md](benchmark/bots/README.md)) |
| [docs/](docs/) | [RESEARCH_REPORT.md](docs/RESEARCH_REPORT.md), [ARCHITECTURE.md](docs/ARCHITECTURE.md), [VERIFICATION_AND_PC_TEST_GUIDE.md](docs/VERIFICATION_AND_PC_TEST_GUIDE.md), [OPTIMIZATION_CHANGELOG.md](docs/OPTIMIZATION_CHANGELOG.md), and [DOMAIN_SETUP_CHEZ_GAMES.md](docs/DOMAIN_SETUP_CHEZ_GAMES.md) |
| [.github/workflows/ci.yml](.github/workflows/ci.yml) | GitHub Actions CI: Java 21 Gradle `test build`, Python tests, `bash -n`, `node --check`, JAR artifact upload, and tag-based release attach |

## Quick Local Checks

```bash
python3 -m unittest discover -s tools/delta-prune -p "test_*.py" -v
python3 -m unittest discover -s benchmark -p "test_*.py" -v
bash -n deploy/setup-pi.sh && bash -n deploy/start.sh
node --check benchmark/bots/load_bots.js
```
