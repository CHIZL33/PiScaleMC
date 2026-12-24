# PiScaleMC Beta Experiments (`beta` Branch)

This document describes the experimental features developed on the **`beta`** branch while keeping **`main`** (at `f27fed7`) untouched and production-ready for your Vilros Raspberry Pi 5 16GB launch.

> **Stability note:** Both beta features live in isolated packages (`dev.piscalemc.beta.*` and `tools/delta-prune/block_delta.py`) so they do not alter the battle-tested `main` runtime behavior (`PSDM` v1, Folia scheduler, TPS governor, hub/portal/RTP, and essentials).

---

## 1. Switching Between `main` (Stable) and `beta` (Experimental)

```bash
# Use stable production branch (recommended for launch day)
git checkout main

# Try experimental beta features
git checkout beta
```

To compare or merge later, inspect diffs cleanly with `git diff main..beta --stat`.

---

## 2. Experiment A: `ThermalPredictor` (Proactive Pre-Throttle Guard)

**Files:**
- `plugin/src/main/java/dev/piscalemc/beta/ThermalPredictor.java`
- `plugin/src/test/java/dev/piscalemc/ThermalPredictorTest.java`

### Why Reactive Thermal Monitoring Isn't Enough
On a Raspberry Pi 5 16GB, the active PWM fan and Cortex-A76 heatsink handle sustained loads well, **but** when ambient room temperature rises or dust restricts airflow, CPU temperature climbs rapidly toward the **80.0 °C** soft-throttle cliff. Reacting *after* hitting 80 °C means the firmware has already dropped clock frequency, causing an immediate MSPT spike across all Folia regions.

### OLS Linear Regression Math
`ThermalPredictor` keeps a bounded rolling ring buffer of $(t_i, T_i)$ samples (`epochSec`, `tempCelsius`). With at least the minimum required sample count:

$$\bar{t} = \frac{1}{n}\sum_{i=1}^{n} t_i, \qquad \bar{T} = \frac{1}{n}\sum_{i=1}^{n} T_i$$

$$\text{slope } m = \frac{\sum_{i=1}^{n} (t_i - \bar{t})(T_i - \bar{T})}{\sum_{i=1}^{n} (t_i - \bar{t})^2} \quad (^\circ\text{C/s})$$

When $m > 0$, predicted time until the throttle cliff $T_{\text{cliff}}$ (default `80.0 °C`) is:

$$t_{\text{throttle}} = \frac{T_{\text{cliff}} - T_{\text{current}}}{m} \quad (\text{seconds})$$

### Thermal Advice Classification
| State | Trigger Condition | Suggested Governor Action |
|---|---|---|
| **`COOL`** | Steady low temp / cooling trend ($m \le 0$) | Normal operation |
| **`WARM`** | Elevated temp, slow/no rapid ramp | Monitor closely; keep target distances |
| **`PRE_THROTTLE`** | $m > 0.05\,^\circ\text{C/s}$ **and** $t_{\text{throttle}} \le 45\text{ s}$ | Proactively tighten `view-distance` / `simulation-distance` *before* firmware drops clocks |
| **`THROTTLING`** | $T_{\text{current}} \ge 80.0\,^\circ\text{C}$ | Stay in protective low-load tier until cooled |

---

## 3. Experiment B: `PSBD` v1 (Block-Level Seed-Delta Format)

**Files:**
- `plugin/src/main/java/dev/piscalemc/beta/BlockDeltaCodec.java`
- `plugin/src/test/java/dev/piscalemc/BlockDeltaCodecTest.java`
- `tools/delta-prune/block_delta.py`
- `tools/delta-prune/test_block_delta.py`

### Concept: Store Only Changed Blocks Relative to World Seed
Whereas `PSDM` v1 (`main`) tracks **which chunks are dirty** (keeping the whole Anvil `.mca` chunk on disk), **`PSBD` v1** explores storing **only individual changed blocks** against the deterministic Minecraft world seed.

### Binary Format Overview (Big-Endian)
- **Header:** `magic` 4B `"PSBD"`, `version` `uint16` (`1`), `flags` `uint16` (`0`), `worldSeed` `int64`, `mcDataVersion` `int32`, `paletteCount` `uint16`, `chunkCount` `uint32`.
- **Palette:** `paletteCount` length-prefixed UTF-8 block-state strings (e.g., `"minecraft:oak_planks"`).
- **Chunk Groups (sorted by `chunkX, chunkZ`):** `[int32 chunkX][int32 chunkZ][uint16 blockCount]` followed by `blockCount` bit-packed records (`localX`, `localZ`, `y + 64`, `paletteId`). See `BlockDeltaCodec.java` and `block_delta.py` for the exact canonical bit layout verified byte-for-byte.
- **Trailer:** IEEE `crc32` (`uint32`) over all preceding bytes.

### Tradeoff: When Block-Delta Wins vs. When Anvil `.mca` Wins

| Scenario | Winner | Why |
|---|---|---|
| **Sparsely edited chunks (1–20 block changes: torches, chests, signs, mined ore)** | **`PSBD` v1** | Tiny payload vs real Paper 1.21.4 average `~4,515 B/chunk` — massive savings for backups & off-device sync |
| **Long-term archival / cloud sync over slow upload** | **`PSBD` v1** | Minimal bytes transferred + palette deduplication across chunks |
| **Heavily built bases / redstone farms (hundreds–thousands of edits)** | **Anvil `.mca` (+ zstd `pack`)** | Whole-chunk zlib/zstd compresses dense repetitive structures better without replay overhead |
| **Live gameplay chunk loading on 4× Cortex-A76** | **Anvil `.mca` (RAM / page-cached)** | Never regenerate base terrain + replay block patches on the hot tick path during live play |
| **Minecraft version upgrades** | **Anvil `.mca` (with `--expected-mc-version`)** | Replaying block deltas onto a *new* world generator version risks terrain mismatch/cliff seams |

### Benchmark Reference
Run the standalone Python benchmark directly on `beta`:
```bash
python3 tools/delta-prune/block_delta.py bench
```
This compares `1 / 5 / 20 / 100` changed blocks per chunk against the real Paper 1.21.4 build 232 average chunk size (`4,515 B/chunk`) measured during v5 live integration testing.
