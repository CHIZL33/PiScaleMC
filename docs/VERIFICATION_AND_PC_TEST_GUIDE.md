# PiScaleMC Verification & Local PC Test Guide

This guide walks through verifying **PiScaleMC** from zero-setup local unit tests on your current PC all the way to a 25–50+ player **Vilros Raspberry Pi 5 16GB Starter Kit** production soak.

---

## 1. Current PC Baseline

| Component | Detected Spec | What It Means for Testing |
|---|---|---|
| **CPU** | Intel Core i7-1165G7 (4 cores / 8 threads) | Same core count (4 physical cores) as Pi 5; faster IPC, great for validating Folia region scaling before ARM64 testing |
| **RAM** | 15.6 GB | Nearly identical to the Pi 5 16GB budget — allocate **8–10 GB max** to JVM heap (`-Xms/-Xmx`), leaving headroom for OS + off-heap + page cache |
| **OS** | Windows 11 + WSL Ubuntu | Windows handles Python/PowerShell/Node tests immediately; WSL Ubuntu gives you Linux `/proc/*`, `tmpfs`, `bash`, and native Gradle/JDK 21 testing |
| **Python** | Python 3.13 | Ready for `tools/delta-prune`, `benchmark/`, and local dashboard server right now |
| **Node.js** | Node v26.13 | Ready for running **Mineflayer** 25–50 bot load-test scripts |
| **Java** | Java 8 only on Windows (no JDK 21 / Gradle yet) | Must install **Eclipse Temurin JDK 21** (on Windows or inside WSL Ubuntu) before compiling `plugin/` or booting Folia/Paper 1.21 |

> **Important reminder:** Your i7-1165G7 laptop will produce *better* raw MSPT/TPS and NVMe/SSD I/O numbers than a stock Pi 5 microSD card. Use the PC to verify **correctness, Folia threading safety, GC behavior, delta pruning, and bot concurrency**, then validate real thermal/microSD numbers on the Pi 5 itself.

---

## 2. The Confidence Ladder

Climb these 5 stages in order. Stop at the first stage that fails and fix it before advancing.

```mermaid
flowchart LR
    S1["Stage 1: Python & Shell Checks (No JDK 21 needed)"] --> S2["Stage 2: JDK 21 Gradle Build & JUnit 5 Tests"]
    S2 --> S3["Stage 3: Real Folia / Paper Boot & Commands"]
    S3 --> S4["Stage 4: Mineflayer 25–50 Bot Soak & Dashboard"]
    S4 --> S5["Stage 5: Vilros Pi 5 16GB Hardware Validation"]
```

---

### Stage 1: Local Unit Tests & Syntax Checks (Runs Immediately on Windows)

Run from the repository root (`C:\Users\mc2co\.gemini\antigravity\scratch\piscalemc`):

```powershell
# 1. Seed-delta CLI tests (PSDM codec, Anvil .mca parser, prune, pack, restore, bench)
py -3 -m unittest discover -s tools/delta-prune -p "test_*.py" -v

# 2. Benchmark harness & dashboard tests (--simulate mode)
py -3 -m unittest discover -s benchmark -p "test_*.py" -v

# 3. Preview simulated comparison report (stock vs vanilla-faithful vs extreme)
py -3 benchmark/run_bench.py --simulate --scenario 30_players_explore --profile stock --out benchmark/out/stock.json
py -3 benchmark/run_bench.py --simulate --scenario 30_players_explore --profile vanilla-faithful --out benchmark/out/vanilla.json
py -3 benchmark/run_bench.py --simulate --scenario 30_players_explore --profile extreme --out benchmark/out/extreme.json
py -3 benchmark/analyze_results.py benchmark/out/stock.json benchmark/out/vanilla.json benchmark/out/extreme.json

# 4. Syntax-check Linux deploy scripts (via WSL Ubuntu / Git Bash)
bash -n deploy/setup-pi.sh
bash -n deploy/start.sh

# 5. Quick delta-prune PSDM throughput check
py -3 tools/delta-prune/delta_prune.py bench
```

**Pass criteria:** All `unittest` suites return `OK`, `bash -n` exits `0`, and `analyze_results.py` outputs a comparison Markdown table without errors.

---

### Stage 2: JDK 21 Gradle Build & JUnit 5 Tests

Choose **either** native Windows or WSL Ubuntu (WSL is closer to the Pi 5 Linux environment). See [plugin/BUILD.md](file:///C:/Users/mc2co/.gemini/antigravity/scratch/piscalemc/plugin/BUILD.md) for full details.

#### Option A: Windows 11 (Temurin JDK 21)
```powershell
winget install EclipseAdoptium.Temurin.21.JDK
# Open a new PowerShell window, then verify:
java -version
# Use the helper script:
.\deploy\build-and-run-windows.ps1
```

#### Option B: WSL Ubuntu (Recommended for Linux telemetry parity)
```bash
sudo apt update && sudo apt install -y openjdk-21-jdk-headless gradle
cd /mnt/c/Users/mc2co/.gemini/antigravity/scratch/piscalemc/plugin
gradle clean test build
```

**Pass criteria:**
- `gradle clean test build` succeeds with zero compile errors.
- JUnit 5 tests pass (`TpsGovernorTest`, `ProfileConfigTest`, `PiTelemetryParserTest`, plus v2 `HostProfile` and Chunky idle-gating tests).
- Built JAR exists under `plugin/build/libs/`.

---

### Stage 3: Real Folia / Paper Boot & Runtime Verification

1. Place the built `PiScaleMC-*.jar` in your test server's `plugins/` folder alongside:
   - **Folia 1.21.x** (primary target) or Paper 1.21.x (fallback check)
   - **Chunky** (Folia-compatible)
   - **`spark-folia`** (for Folia; standard `spark` JAR will not load on Folia)
   - Optional: **Geyser-Spigot** + **Floodgate-Spigot** for Bedrock testing
2. Start the server (via `.\deploy\build-and-run-windows.ps1` on Windows or `bash deploy/start.sh --profile vanilla-faithful --gc auto` in WSL).
3. Verify in console/in-game:
   - Startup log confirms `folia-supported: true` loads cleanly with **zero** `UnsupportedOperationException` scheduler errors.
   - Run `/piscalemc status` — verify `HostProfile` detects `desktop-pc` (Windows) or `linux-server` (WSL), active profile is `vanilla-faithful`, and `DeltaBridge` is connected.
   - Run `/piscalemc profile extreme`, confirm tier/config switch logs cleanly, then switch back to `/piscalemc profile vanilla-faithful`.
   - Place/break several blocks in-game, then run `/piscalemc flush` and confirm a `.psdm` manifest file is created atomically in `plugins/PiScaleMC/delta-manifests/`.
   - Confirm `plugins/PiScaleMC/telemetry.json` updates on schedule and (if optional `/metrics` is enabled) binds to `127.0.0.1` only.
4. Inspect the generated manifest from Python:
   ```powershell
   py -3 tools/delta-prune/delta_prune.py inspect --manifest <path-to-world.psdm> --region-dir <path-to-world/region>
   ```
   Confirm your modified chunk appears as **dirty** (kept) while untouched chunks appear as prunable.
5. Verify safe version-mismatch guard: running `delta_prune.py prune --dry-run` without a matching `--expected-mc-version` must refuse to run.

**Pass criteria:** Clean boot, zero Folia threading warnings, `.psdm` manifest written and parsed cleanly by Python CLI, and `telemetry.json` matches the schema in [ARCHITECTURE.md](file:///C:/Users/mc2co/.gemini/antigravity/scratch/piscalemc/docs/ARCHITECTURE.md).

---

### Stage 4: Mineflayer 25–50 Bot Soak & Offline Dashboard

Use your installed **Node v26.13** to simulate real player dispersal across Folia regions (see [benchmark/README.md](file:///C:/Users/mc2co/.gemini/antigravity/scratch/piscalemc/benchmark/README.md) for scenario design):

1. Pre-generate a test world with Chunky (e.g., 1,500–2,000 block radius for local PC soak).
2. Run three comparable passes (10–20 min each):
   - `stock` baseline (default configs, no tuning)
   - `vanilla-faithful` profile
   - `extreme` profile
3. In a second terminal, launch the offline localhost dashboard to watch live telemetry and compare benchmark JSON outputs:
   ```powershell
   py -3 benchmark/serve_dashboard.py
   ```
4. Spread bots across **4+ distinct regions** (at least 512+ blocks apart) to exercise Folia's `16×16` chunk region multithreading across all 4 CPU cores. Also run one "crowd" test (all bots near spawn) to observe the expected single-region ceiling.
5. Capture real telemetry with `benchmark/run_bench.py` and compare runs with `benchmark/analyze_results.py`.

**Pass criteria:**
- Dispersed 30–50 bots maintain stable TPS near `20.0` on `i7-1165G7` with no unbounded heap growth or OOM kills.
- `vanilla-faithful` keeps named/tamed/trading-villager mechanics intact; `extreme` lowers MSPT p95/p99 under peak load.
- Governor transitions cleanly under forced load without rapid flapping (hysteresis verified).
- When all bots disconnect and idle grace elapses, `IdleMaintenanceScheduler` triggers coalesced flush (and optional `chunky continue` only if `idle-maintenance.chunky-auto-pause: true`).

---

### Stage 5: Vilros Raspberry Pi 5 16GB Hardware Validation

Once Stages 1–4 pass on your PC, deploy to the real **Vilros Raspberry Pi 5 16GB Starter Kit** (4× Cortex-A76 @ 2.4 GHz, 16 GB LPDDR4X, A2 microSD, PWM active cooling, 27W 5V/5A PSU):

```bash
# 1. Dry-run first to inspect planned changes
bash deploy/setup-pi.sh --dry-run --engine folia --profile vanilla-faithful

# 2. Apply setup (installs OpenJDK 21, zram, tmpfs write-coalescing stage, sysctl, systemd unit)
sudo bash deploy/setup-pi.sh --engine folia --profile vanilla-faithful

# 3. Verify HostProfile tags 'pi5-16gb' in telemetry.json and /piscalemc status
# 4. Pre-generate playable radius (e.g., 3000–5000 blocks) with Chunky BEFORE inviting players
# 5. Run live GC comparison: --gc g1gc vs --gc zgc using spark-folia profiler
# 6. Run real 25–50 mixed Java + Bedrock soak & verify delta-prune backup/restore cycle
```

---

## 3. What Metrics Prove PiScaleMC Is Working

Compare `stock` vs `vanilla-faithful` vs `extreme` on identical bot/player scenarios. Focus on these concrete indicators:

| Metric | Source | Healthy Target (25–50 Dispersed Players on Pi 5 16GB) | Red Flag |
|---|---|---|---|
| **TPS (p50 / p5)** | `telemetry.json`, `spark-folia` | p50 `≥ 19.5`, p5 `≥ 18.0` | Sustained `< 15.0` TPS |
| **MSPT (p95 / p99)** | `telemetry.json`, `spark-folia` | p95 `< 40 ms`, p99 `< 50 ms` | Frequent spikes `> 50–100 ms` |
| **JVM Heap & System RAM** | `telemetry.json` (`/proc/meminfo`) | Heap sawtooth stable; OS `sysAvailableMb ≥ 1.5–2 GB` | Climbing floor (leak) or OOM kill |
| **GC Pause / CPU Overhead** | `spark-folia` / GC logs | G1GC pauses `< 20 ms`; ZGC `< 1 ms` (check CPU delta!) | ZGC steals too much A76 CPU vs G1GC |
| **microSD Write Rate** | `/proc/diskstats` (`mmcblk0`) | Low steady baseline during live play; bursty only on scheduled `tmpfs`/idle flush | Continuous heavy MB/s random writes |
| **CPU Temp & Throttling** | `thermal_zone0` + `vcgencmd get_throttled` | Temp `< 75°C` under active PWM fan; `throttledHex: "0x0"` | Temp `≥ 80°C` or any non-zero throttle flag |
| **Seed-Delta Backup Ratio** | `delta_prune.py pack` / `report` | Noticeably smaller archive than raw `world/region/` (dirty chunks only) | Corrupt CRC32 or version-mismatch seam |
| **Player Capacity Verdict** | `benchmark/analyze_results.py` | Clear `PASS` at target player tier | Single-region crowd bottleneck misrepresented |

---

## 4. Quick Troubleshooting

- **`java -version` still shows Java 8 on Windows:** Open a fresh PowerShell session after `winget install EclipseAdoptium.Temurin.21.JDK` or explicitly check `JAVA_HOME` / `PATH`.
- **`spark` fails to load on Folia:** Replace standard `spark.jar` with the dedicated **`spark-folia`** build.
- **No `vcgencmd` or `/sys/class/thermal` metrics on Windows:** Expected — `PiTelemetryCollector` gracefully falls back to `null` / `available: false` on non-Pi hosts.
- **All 50 bots lag together at spawn:** Expected Folia behavior — bots inside one `16×16` chunk region share a single tick thread. Disperse bots across distinct regions for multi-core scaling.
