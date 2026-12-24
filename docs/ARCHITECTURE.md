# PiScaleMC System Architecture

This document defines the canonical system design, module boundaries, cross-module binary/API contracts, Folia-safe threading model, tuning profiles, telemetry schema, and hardware generalization guide for **PiScaleMC**.

---

## 1. System Overview

PiScaleMC optimizes a **Paper or Folia (Minecraft 1.21, Java 21 ARM64)** server with **Geyser + Floodgate** crossplay for **25–50+ simultaneous Java and Bedrock players** on a stock **Vilros Raspberry Pi 5 16GB Starter Kit** (4× Cortex-A76, 16 GB RAM, microSD storage).

```mermaid
flowchart TB
    subgraph Clients["Clients (25–50+ Concurrent)"]
        Java["Java Edition Players"]
        Bedrock["Bedrock Edition Players"]
    end

    subgraph Runtime["Raspberry Pi 5 16GB (ARM64 / Linux)"]
        Geyser["Geyser + Floodgate (ARM64 / optional Velocity proxy)"]
        Server["Folia (Primary) or Paper (Fallback) — Java 21"]
        Plugin["PiScaleMC Plugin (Profiles, Governor, Entity Opt, Telemetry, Idle Maint)"]
        Delta["Delta Engine (In-Memory Dirty Chunk Tracker + PSDM Codec)"]
    end

    subgraph Storage["RAM-First Storage Hierarchy"]
        RAM["JVM Heap (8–11 GB) + OS Page Cache"]
        TmpFS["tmpfs Staging (2–4 GB Write-Coalescing)"]
        SD["microSD SDR104 (Persistent Anvil .mca + .psdm)"]
    end

    subgraph Tooling["Offline / Ops Tooling"]
        Prune["tools/delta-prune (delta_prune.py CLI)"]
        Bench["benchmark/ (run_bench.py + analyze_results.py)"]
        Deploy["deploy/ (setup-pi.sh, start.sh, systemd)"]
    end

    Java --> Server
    Bedrock --> Geyser --> Server
    Server --> Plugin
    Plugin -. "optional DeltaBridge" .-> Delta
    Server <--> RAM
    RAM <--> TmpFS
    TmpFS -- "periodic / ExecStop atomic flush" --> SD
    Delta -- "async CRC32 .psdm manifest" --> SD
    SD <--> Prune
    Plugin -- "telemetry.json" --> Bench
    Deploy --> Runtime
```

---

## 2. Repository Layout & Module Boundaries

| Directory | Owner | Responsibility | Must Not Touch |
|---|---|---|---|
| `docs/` | `@architect` | Research report, architecture spec, cross-module contracts | `plugin/`, `tools/`, `deploy/`, `benchmark/` |
| `plugin/` (except `delta/`) | `@plugin-core` | Paper/Folia Gradle plugin: profiles, scheduler wrapper, TPS governor, entity optimizer, telemetry collector, idle maintenance, CLI command, JUnit 5 tests | `plugin/.../delta/`, `docs/`, `tools/`, `deploy/`, `benchmark/` |
| `plugin/src/main/java/dev/piscalemc/delta/` | `@delta-engine` | Thread-safe dirty chunk tracker, `PSDM` binary codec, event listener, standalone bootstrap | Other `plugin/` packages, `docs/`, `deploy/`, `benchmark/` |
| `tools/delta-prune/` | `@delta-engine` | Zero-dependency Python 3 CLI for inspecting `.psdm` + `.mca`, dry-run/apply pruning, delta `.tar.gz` packing, version guard, unit tests | `docs/`, `plugin/`, `deploy/`, `benchmark/` |
| `deploy/` | `@pi-ops` | `setup-pi.sh`, `start.sh`, `piscalemc.service`, profile config packs (`vanilla-faithful/`, `extreme/`) | `docs/`, `plugin/`, `tools/` |
| `benchmark/` | `@pi-ops` | `run_bench.py`, `analyze_results.py`, `test_benchmark.py`, load-testing guide | `docs/`, `plugin/`, `tools/` |

---

## 3. Plugin Architecture & `DeltaBridge` Contract

### 3.1 Core Components (`dev.piscalemc`)

```
plugin/src/main/java/dev/piscalemc/
├── PiScalePlugin.java              # Lifecycle entrypoint; soft-binds DeltaTrackerBootstrap
├── api/
│   └── DeltaBridge.java            # Minimal decoupling interface between core and delta engine
├── config/
│   ├── ProfileConfig.java          # Immutable profile snapshot (vanilla-faithful | extreme)
│   └── ProfileManager.java         # Loads config.yml, supports runtime switch & hot-reload
├── scheduler/
│   └── PlatformScheduler.java      # Folia-safe + Paper-compatible scheduler abstraction
├── governor/
│   └── TpsGovernor.java            # TPS/MSPT monitor with hysteresis (no flapping)
├── entity/
│   └── EntityOptimizer.java        # Per-chunk caps, item-merge hints, distant AI throttling
├── telemetry/
│   └── PiTelemetryCollector.java   # Reads /sys/class/thermal, /proc/*, vcgencmd -> telemetry.json
├── maintenance/
│   └── IdleMaintenanceScheduler.java # Zero-player detector; triggers flush/cleanup hooks
├── command/
│   └── PiScaleCommand.java         # /piscalemc status|profile|telemetry|gc|reload|flush
└── delta/                          # Owned exclusively by @delta-engine
    ├── ChunkKey.java               # Immutable (worldName, chunkX, chunkZ) + region math (>> 5)
    ├── DirtyReason.java            # Enum bitmask flags
    ├── DirtyChunkTracker.java      # Folia-safe ConcurrentHashMap tracker + atomic flush
    ├── DeltaManifestCodec.java     # Binary PSDM encoder/decoder with CRC32
    ├── DeltaEventListener.java     # Non-blocking edit listener
    └── DeltaTrackerBootstrap.java  # Implements DeltaBridge cleanly
```

### 3.2 `DeltaBridge` Interface Contract

`PiScalePlugin` loads `dev.piscalemc.delta.DeltaTrackerBootstrap` optionally (so the core plugin compiles and boots cleanly even if the delta module is excluded). Standard contract:

```java
package dev.piscalemc.api;

public interface DeltaBridge {
    void markDirty(String worldName, int chunkX, int chunkZ, String reason);
    int getDirtyCount();
    void flush();
    void setIdleMaintenance(boolean idle);
    default String getStatusSummary() {
        return "dirtyChunks=" + getDirtyCount();
    }
}
```

### 3.3 Dynamic TPS Governor (Hysteresis Design)
To prevent oscillating between distance tiers on noisy ticks, `TpsGovernor` enforces **separate downshift and upshift thresholds** plus a **cooldown window**:
- **Downshift** (tighten `simulation-distance` / `view-distance` / spawn limits): triggered only after TPS stays below `downshiftTps` (or MSPT above `downshiftMspt`) for consecutive sample intervals.
- **Upshift** (restore distance tiers toward profile target): triggered only after TPS stays comfortably above `upshiftTps` for a longer recovery hold window.
- Every state transition is logged clearly with previous tier, new tier, TPS/MSPT, and active profile.

---

## 4. Folia-Safe Threading Model

`plugin.yml` **must** declare:
```yaml
folia-supported: true
```

Folia groups chunks into **`16×16` chunk region sections** (`regionCoord = chunkCoord >> 4`). Regions dynamically split and merge as players move. Because there is **no single global main thread**, calling legacy `Bukkit.getScheduler()` synchronous tasks throws `UnsupportedOperationException` on Folia.

### Scheduler Mapping (`PlatformScheduler`)

| Work Type | Folia Scheduler | Paper Fallback | Examples in PiScaleMC |
|---|---|---|---|
| **Location / chunk / block access** | `Bukkit.getRegionScheduler()` | `Bukkit.getScheduler().runTask` | Localized chunk/entity cap inspection |
| **Moving entity / player ops** | `entity.getScheduler()` | `Bukkit.getScheduler().runTask` | Player feedback or entity AI adjustments |
| **Global non-world coordination** | `Bukkit.getGlobalRegionScheduler()` | `Bukkit.getScheduler().runTaskTimer` | Governor state machine, idle-player polling |
| **Blocking / off-thread I/O** | `Bukkit.getAsyncScheduler()` | `Bukkit.getScheduler().runTaskAsynchronously` | Reading `/proc/*` & thermal sysfs, writing `telemetry.json`, flushing `.psdm` manifests, embedded `/metrics` HTTP server |

### Hard Threading Rules
1. **Never** mutate blocks or entities from `AsyncScheduler` or `GlobalRegionScheduler`.
2. **Never** perform disk I/O, `fsync`, or subprocess execution (`vcgencmd`) on any tick/region thread.
3. **Never** iterate over chunks in another region without scheduling via `RegionScheduler`.
4. All shared state between event listeners, `TpsGovernor`, `DirtyChunkTracker`, and `PiTelemetryCollector` must use lock-free/thread-safe structures (`ConcurrentHashMap`, `AtomicInteger`, `AtomicBoolean`, immutable snapshots).

---

## 5. Profile Matrix: `vanilla-faithful` vs `extreme`

Switching at runtime is supported via `/piscalemc profile <vanilla-faithful|extreme>`.

| Setting | `vanilla-faithful` (Default) | `extreme` (Max 50+ Player Scaling) |
|---|---|---|
| **Design Goal** | Preserve redstone, villager trading, and farm mechanics while hitting 25–40+ players comfortably | Maximize TPS & player capacity (40–50+ mixed Java+Bedrock) under heavy load |
| **Base `view-distance`** | `8` (RAM-cached pre-gen) | `6` (governor may drop to `4`) |
| **Base `simulation-distance`** | `5` (governor may drop to `4`) | `4` (governor may drop to `3`) |
| **Governor Downshift / Upshift TPS** | Down `< 18.2`, Up `> 19.4` (conservative hysteresis) | Down `< 18.8`, Up `> 19.6` (proactive scaling) |
| **Per-Chunk Entity Cap** | Generous (protects farms; soft warning/cap) | Strict (protects tick budget) |
| **Protect Named / Tamed / Boss Mobs** | **Always true** | True for named/tamed/bosses |
| **Protect Trading Villagers** | **Always true** | Configurable (distant AI throttled, never deleted) |
| **Dropped-Item Merge Radius** | Moderate (Paper default+) | Aggressive |
| **Distant AI Throttling** | Minimal / safe radius | Aggressive outside active player range |
| **Geyser Config Posture** | Full fidelity, balanced view distance | Lowered Bedrock chunk-send radius, tighter entity distance |
| **Recommended JVM GC** | G1GC (Aikar-tuned) or GenZGC (testing) | G1GC (lowest CPU overhead on 4× A76) |
| **Idle Maintenance** | Flush `.psdm` + coalesced sync on 0 players | Same + more aggressive cleanup suggestions |

---

## 6. Binary Delta Manifest Format Specification (`PSDM`)

`DeltaManifestCodec.java` and `tools/delta-prune/delta_prune.py` **must match byte-for-byte**.

### Binary Layout (Big-Endian / Network Byte Order)

`DeltaManifestCodec.java` and `tools/delta-prune/delta_prune.py` (`HEADER_STRUCT=">4sHHqiqI"`, `RECORD_STRUCT=">iiHHIq"`) match byte-for-byte:

| Offset | Field | Type | Description |
|---:|---|---|---|
| `0` | `magic` | `4 bytes ASCII` | `"PSDM"` (`0x50 0x53 0x44 0x4D`) |
| `4` | `formatVersion` | `uint16` | Manifest format version (`1`) |
| `6` | `flags` | `uint16` | Reserved bitflags (`0` in v1) |
| `8` | `worldSeed` | `int64` | Signed 64-bit Minecraft world seed |
| `16` | `mcDataVersion` | `int32` | Minecraft data version integer (e.g., `3953` for 1.21) for cliff-seam safety |
| `20` | `snapshotEpochMs` | `int64` | UTC Unix timestamp in milliseconds |
| `28` | `recordCount` | `uint32` | Number of dirty chunk records following |
| `32` | `worldNameLen` | `uint16` | UTF-8 byte length of `worldName` (stored **once per file**, per-world manifest) |
| `34` | `worldNameUtf8` | `byte[worldNameLen]` | UTF-8 world name (e.g., `"world"`, `"world_nether"`) |
| `34+L` | `records[]` | `24 bytes × recordCount` | Sorted by `(chunkX, chunkZ)` (see below) |
| `EOF-4` | `crc32` | `uint32` | IEEE CRC32 checksum computed over all preceding bytes (`0` to `EOF-5`) |

### Record Layout (`records[i]`, 24 bytes fixed)

| Field | Type | Description |
|---|---|---|
| `chunkX` | `int32` | Chunk X coordinate (`regionX = chunkX >> 5`) |
| `chunkZ` | `int32` | Chunk Z coordinate (`regionZ = chunkZ >> 5`) |
| `reasonMask` | `uint16` | Bitmask of `DirtyReason` flags (`BLOCK_PLACE`, `BLOCK_BREAK`, `EXPLOSION`, `PISTON`, `FLUID_FLOW`, `BLOCK_ENTITY`, `ENTITY_INTERACT`, `MANUAL`) |
| `reserved` | `uint16` | Reserved (`0` in v1) |
| `editCount` | `uint32` | Total recorded edits in this chunk |
| `lastModEpochMs` | `int64` | UTC Unix timestamp in **milliseconds** |

### Atomic Persistence & Safety
1. Serialize to `<manifest>.psdm.tmp` on async/idle thread.
2. `fsync` file descriptor.
3. Atomic rename to `<manifest>.psdm` (replaces prior manifest cleanly).
4. On load, verify `magic`, `version`, and trailing `crc32` before accepting any records.

### `delta-prune` CLI Modes
- `inspect`: Summarize `.psdm` manifest + Anvil `.mca` region files (sector count, populated chunks, dirty vs untouched).
- `prune --dry-run` / `--apply --expected-mc-version <ver>`: Safely identify or prune cold untouched chunks; **fails fast** if manifest data version differs from `--expected-mc-version`.
- `pack`: Produce a compact seed-delta `.tar.gz` containing the `.psdm` manifest and only dirty/inhabited chunks.
- `report`: Output structured JSON or Markdown storage/wear-reduction summary.

---

## 7. Telemetry JSON Schema (`plugins/PiScaleMC/telemetry.json`)

Written atomically on an async timer by `PiTelemetryCollector`. All Linux-only fields degrade gracefully (e.g., `null` or `available: false`) on Windows/non-Pi hosts.

```json
{
  "schemaVersion": 1,
  "timestampUtc": "2026-12-24T06:30:00Z",
  "platform": {
    "serverSoftware": "Folia",
    "foliaDetected": true,
    "mcVersion": "1.21.4",
    "javaVersion": "21.0.5",
    "arch": "aarch64",
    "os": "Linux"
  },
  "profile": {
    "active": "vanilla-faithful",
    "governorTier": 0,
    "viewDistance": 8,
    "simulationDistance": 5
  },
  "players": {
    "online": 32,
    "max": 50
  },
  "tick": {
    "tps1m": 19.95,
    "tps5m": 19.88,
    "mspt": 28.4
  },
  "memory": {
    "jvmHeapUsedMb": 5420,
    "jvmHeapMaxMb": 10240,
    "sysTotalMb": 16128,
    "sysAvailableMb": 7412
  },
  "cpu": {
    "cores": 4,
    "loadAvg1m": 2.31,
    "loadAvg5m": 2.05,
    "tempCelsius": 56.4,
    "throttledHex": "0x0"
  },
  "disk": {
    "available": true,
    "writeSectorsDelta": 1024,
    "readSectorsDelta": 256,
    "writeMbPerSec": 0.08
  },
  "delta": {
    "bridgeConnected": true,
    "dirtyChunkCount": 1482
  },
  "maintenance": {
    "idleMode": false
  }
}
```

> **Security default:** If an embedded HTTP `/metrics` endpoint is enabled in `config.yml`, it **must** bind to `127.0.0.1` by default (never `0.0.0.0` without explicit opt-in).

---

## 8. Hardware Generalization Guide (Repurposing Old PCs & SBCs)

PiScaleMC's design applies directly to any low-budget or repurposed server where **RAM is plentiful relative to disk I/O**:

| Tier | Example Hardware | RAM | Storage | Recommended Engine | GC Flag Choice | `tmpfs` Stage | Target Players |
|---|---|---:|---|---|---|---|---:|
| **Tier A (Minimal)** | Pi 4 / Pi 5 4–8 GB, old dual-core laptop | 4–8 GB | microSD / slow HDD | Paper | G1GC (Aikar, 3–5 GB heap) | Off or ≤ 512 MB | 5–20 |
| **Tier B (Mid)** | Old office PC (i5-4590), Pi 5 8 GB | 8–12 GB | SATA HDD / microSD | Paper or Folia | G1GC (6–8 GB heap) | 1–2 GB | 15–35 |
| **Tier C (PiScaleMC Target)** | **Vilros Pi 5 16GB**, N100/N305 mini-PC | **16 GB** | microSD / SATA HDD | **Folia (primary)** | G1GC (8–10 GB) or GenZGC (10 GB) | **2–4 GB** | **25–50+** |
| **Tier D (Scaled)** | Old Xeon/Ryzen desktop, NVMe SBC | 24–32+ GB | NVMe / SSD | Folia + **Velocity proxy** (Geyser offloaded) | Generational ZGC (12–16 GB+) | Optional (4 GB+ or direct NVMe) | 50–100+ |

### Porting Checklist for Any Non-Pi Host
1. Adjust `-Xms/-Xmx` in `deploy/start.sh` to leave at least **3–4 GB** outside the JVM heap for OS + off-heap + page cache (plus `tmpfs` size if enabled).
2. Disable Pi-specific `vcgencmd` assumptions (handled automatically via graceful fallback in `PiTelemetryCollector`).
3. Verify thermal monitoring path (`/sys/class/thermal/thermal_zone0/temp`) matches your CPU/SoC sensor.
4. Always run `tools/delta-prune` with `--dry-run` before `--apply`, and always specify `--expected-mc-version`.
