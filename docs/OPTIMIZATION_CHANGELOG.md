# PiScaleMC Optimization Changelog (v1 → v2 → v3)

Tracks architectural milestones, hot-path optimizations, verified test suites, and benchmark progression across **PiScaleMC** iterations targeting **25–50+ concurrent Java + Bedrock players** on a stock **Vilros Raspberry Pi 5 16GB Starter Kit** (and repurposed old PCs/SBCs).

---

## Release Progression Overview

| Version | Focus | Key Additions & Wins | Verification Status |
|---|---|---|---|
| **v1** | Core Architecture & MVP Suite | Folia-first Java 21 plugin (`folia-supported: true`), `vanilla-faithful` / `extreme` profiles, `TpsGovernor` with hysteresis, `EntityOptimizer`, `PiTelemetryCollector`, `IdleMaintenanceScheduler`, `PSDM` v1 binary delta codec + `delta_prune.py` CLI, Pi 5 `deploy/` kit, `benchmark/` harness, full research & architecture docs | **16/16** Python tests (`10` delta-prune + `6` benchmark), `bash -n` clean, `PSDM` v1 byte-for-byte parity verified |
| **v2** | Local PC Readiness, Safety & Dashboard | `HostProfile.java` (`pi5-16gb`, `sbc-low-ram`, `desktop-pc`, `linux-server`), soft `Chunky` idle pause/resume hook (default `false`), `plugin/BUILD.md`, `deploy/build-and-run-windows.ps1`, `--gc auto` aligned to `g1gc` (optional `zgc`), `delta_prune.py` `restore` (with traversal/symlink/CRC32 guards) & `bench`, offline zero-CDN `benchmark/dashboard.html` + `serve_dashboard.py`, `docs/VERIFICATION_AND_PC_TEST_GUIDE.md` | **22/22** Python tests (`14` delta-prune + `8` benchmark), `bash -n` + PowerShell AST clean |
| **v3** | Hot-Path Optimization & Live Bot Load Harness | Pre-compiled `struct.Struct` + pre-allocated `bytearray` `pack_into`/`unpack_from` + incremental CRC32 + 8 KB-only `.mca` header scanning in `delta_prune.py`; reduced tick-path allocations & lock-free scheduler/telemetry hygiene in `plugin/` (`PlatformScheduler` leak fix); tightened `config.yml` defaults; Mineflayer bot load-test runner (`benchmark/bots/load_bots.js`); dashboard `Cache-Control: no-store`, ETag/304, SIGINT shutdown & Pause/Resume toggle | **22/22** Python tests, `node --check`, `bash -n`, PowerShell AST clean |
| **v4** | Real Java 21 Build, JUnit 5 & Pi 5 Launch Kit | Portable Temurin JDK `21.0.13.1+2-LTS` + Gradle `8.10.2` in `.tools/`; `PiScaleMC-0.1.0-SNAPSHOT.jar` (`90,984` B); full E2E `.mca` lifecycle test (`inspect → pack → prune → restore → byte-verify`); `deploy/TOMORROW_PI5_QUICKSTART.md` & `deploy/push-to-pi.ps1` | **42/42** automated tests (**19/19** JUnit 5 + **15/15** delta-prune + **8/8** benchmark), real JAR verified |
| **v5** | Live Paper 1.21.4 Integration & Fill v3 Fix | Headless **Paper 1.21.4 build 232** booted with `PiScaleMC-0.1.0-SNAPSHOT.jar`, live `vanilla-faithful → extreme` switch, real Java-flushed `world.psdm` (`235 B`, `dataVersion=4189`, `8` dirty chunks) verified by `delta_prune.py` (`98.06%` reclaimable across 4 `.mca` files); caught sunset PaperMC v2 API and migrated `deploy/setup-pi.sh` to live **Fill v3** (`fill.papermc.io/v3`) | **0 errors, 0 exceptions**, real cross-language `PSDM` parity verified, `telemetry.json` valid |
| **v6** | Folia 1.21.4 Live Test & Full Gap Audit | Live headless **Folia 1.21.4 build 6** integration test (`.test-server-folia/`); live HTTP/JAR audit of all `deploy/setup-pi.sh` external downloads (Fill v3, Geyser, Floodgate, Chunky, `spark-folia`); real-world Paper 1.21.4 `.mca` `pack → prune --apply → restore → verify` run; `docs/` checked for stale v2 URLs (`0` stale refs) | Pending `@verifier` v6 audit |

---

## v3 Optimization Breakdown by Module

### 1. `tools/delta-prune/` (`@delta-engine`)
- Pre-compiled `struct.Struct` objects (`HEADER_S`, `RECORD_S`, `TRAILER_S`) eliminate repeated format-string parsing inside tight loops.
- `pack_into` / `unpack_from` against a pre-allocated `bytearray` removes intermediate per-record `bytes` allocations during `PSDM` manifest encoding/decoding.
- Incremental CRC32 avoids copying large payloads just to checksum them.
- `.mca` `inspect` reads **only the 8 KB Anvil header** (location + timestamp tables) instead of loading entire multi-megabyte region files when checking chunk occupancy.
- **Byte-for-byte `PSDM` v1 compatibility preserved** (`MAGIC=b"PSDM"`, `FORMAT_VERSION=1`, 32B header `">4sHHqiqI"`, single `worldNameLen`+UTF-8 name, 24B sorted records `">iiHHIq"`, trailing IEEE `crc32`).

### 2. `plugin/` (`@plugin-core`)
- Removed redundant `String` formatting and heap allocations in `TpsGovernor`, `EntityOptimizer`, and `PiTelemetryCollector` hot paths.
- Audited `PlatformScheduler` to guarantee zero lock contention on Folia/Paper dispatch paths and zero legacy `Bukkit.getScheduler()` calls.
- Tightened `config.yml` defaults to eliminate wasteful work while keeping `vanilla-faithful` safe for redstone, farms, named/tamed/boss mobs, and trading villagers (`extreme` tuned for maximum TPS under peak load).

### 3. `benchmark/` (`@pi-ops`)
- Added real **Mineflayer** load-test bot runner (`benchmark/bots/package.json`, `load_bots.js`, `README.md`) supporting `--host`, `--port`, `--count` (1–60), `--mode idle|explore|smp`, `--ramp-ms`, graceful disconnect, and structured JSON output (`latency_ms`, `disconnects`, `chunks_loaded`).
- Optimized `benchmark/serve_dashboard.py` (`Cache-Control: no-store`, lightweight ETag/304 or compact JSON serialization, clean `SIGINT` shutdown).
- Enhanced `benchmark/dashboard.html` with a **Pause/Resume polling toggle** and clear empty-state guidance.

---

## `PSDM` Throughput Benchmarks (`delta_prune.py bench`)

| Stage | Command | Size / Chunk | Encode Throughput | Decode Throughput | Notes |
|---|---|---:|---:|---:|---|
| **v2 Baseline** (#18) | `bench --chunks 10000 --iterations 5` | 24.0 B (0.586% of 4 KB/chunk) | `2,210,912.2 chunks/s` (50.61 MB/s) | `909,762.5 chunks/s` (20.83 MB/s) | Standard `struct.pack`/`unpack` |
| **v3 Optimized** (#25) | `bench --chunks 10000 --iterations 10` | 24.0 B (0.586% of 4 KB/chunk) | `2,672,560.6 chunks/s` (61.18 MB/s, **+3.5%**) | `1,360,396.1 chunks/s` (31.14 MB/s, **+43.4%**) | `37.417 ms` encode / `73.508 ms` decode (`bytearray` + `pack_into` + `memoryview` CRC32 + `iter_unpack`) |

> **Toolchain update (v4):** Portable OpenJDK Temurin `21.0.13.1+2-LTS` and Gradle `8.10.2` are now installed locally under `.tools/` (zero admin changes). `gradle clean test build` succeeded with **19/19 JUnit 5 tests PASSED**, producing `plugin/build/libs/PiScaleMC-0.1.0-SNAPSHOT.jar` (`90,984` B). See [VERIFICATION_AND_PC_TEST_GUIDE.md](file:///C:/Users/mc2co/.gemini/antigravity/scratch/piscalemc/docs/VERIFICATION_AND_PC_TEST_GUIDE.md) for live server & Pi 5 validation steps.

---

## Exact 3 Commands to Run Next for a Real Live Test

### On This Windows 11 PC (i7-1165G7, 15.6 GB RAM)
```powershell
# 1. Install JDK 21 (one-time, then open a new PowerShell window)
winget install EclipseAdoptium.Temurin.21.JDK

# 2. Build PiScaleMC plugin & launch Paper/Folia locally with 10G heap + G1GC
.\deploy\build-and-run-windows.ps1 -Build -Run -Gc auto

# 3. In a second terminal, launch the offline telemetry dashboard (optional: run Mineflayer bots in benchmark/bots/)
py -3 benchmark/serve_dashboard.py
```

### On a Stock Vilros Raspberry Pi 5 16GB Starter Kit (ARM64)
```bash
# 1. Provision OS, OpenJDK 21, zram, 3G tmpfs staging, sysctl, Folia, Geyser/Floodgate, Chunky, spark-folia
sudo bash deploy/setup-pi.sh --engine folia --profile vanilla-faithful --build-plugin plugin

# 2. Start PiScaleMC server (defaults to G1GC via --gc auto; pass --gc zgc to benchmark GenZGC)
bash deploy/start.sh --profile vanilla-faithful --gc auto

# 3. Inspect dirty vs prunable chunks safely before any cleanup
python3 tools/delta-prune/delta_prune.py inspect --manifest plugins/PiScaleMC/delta-manifests/world.psdm --region-dir world/region
```

---

## Future Roadmap Ideas (Post-Pi 5 Hardware Soak)

- **Folia-compatible Linear/zstd region format evaluation:** Benchmark modern zstd slab/region formats hooking `RegionFileStorage` (e.g., LeafAnvil / `.lca` variants) once real Anvil + `tmpfs` + `delta-prune` baselines are recorded on the Pi 5.
- **Velocity proxy offload for 50+ Bedrock-heavy players:** Run **Geyser-Velocity + Floodgate-Velocity** in front of Folia on a secondary node (or dedicated core pool) when Bedrock packet/chunk translation starts competing with tick threads.
- **Optional Prometheus / Grafana exporter:** Extend the `127.0.0.1`-only `/metrics` endpoint with native Prometheus exposition format for long-term multi-week thermal, throttling, microSD write-amplification, and MSPT trend dashboards.
- **Automated off-device delta backups:** Schedule `delta_prune.py pack` archives to rsync/S3/NAS during zero-player idle windows for true power-loss and SD-card-failure resilience.
