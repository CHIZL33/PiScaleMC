# PiScaleMC Research Report

**Target Hardware:** Stock Vilros Raspberry Pi 5 16GB Starter Kit (BCM2712 4× Cortex-A76 @ 2.4 GHz, 16 GB LPDDR4X-4267, microSD SDR104 storage, active fan/heatsink case, 27W 5V/5A USB-C PD PSU — no assumed NVMe SSD)  
**Target Workload:** 25–50+ simultaneous Java + Bedrock Edition players (Paper/Folia + Geyser + Floodgate)  
**Core Thesis:** *Treat abundant RAM (16 GB) and all 4 ARM64 cores as the primary compute/storage buffer so slow, wear-prone microSD flash is almost never on the hot path.*

---

## 1. Executive Summary

Running a vanilla Minecraft 1.21 server with 25–50 concurrent Java and Bedrock players on a stock Raspberry Pi 5 (16 GB) fails for predictable architectural reasons—**not** because 16 GB of RAM is insufficient. In fact, 16 GB is massive relative to a microSD card's slow random 4 KB write performance.

PiScaleMC combines five evidence-backed layers:

1. **Regionized Multithreading (Folia):** Distributes world ticking across all 4 Cortex-A76 cores instead of pinning every player to one thread.
2. **RAM-First Storage & Write Coalescing:** Reserves generous heap *and* leaves headroom for Linux page cache, off-heap Netty/Geyser buffers, and an optional `tmpfs` staging directory (2–4 GB) with coalesced atomic flushes to microSD.
3. **ARM64 Java 21 GC Discipline:** Balances **G1GC (Aikar-tuned)** vs **Generational ZGC (`-XX:+UseZGC -XX:+ZGenerational`)** based on the real CPU overhead tradeoff on quad-core Cortex-A76.
4. **Crossplay & Pre-generation:** Integrates **Geyser + Floodgate** (native ARM64 `aarch64`) and aggressive **Chunky** pre-generation so live gameplay avoids terrain-gen spikes.
5. **Seed-Delta Dirty-Chunk Storage (`PSDM`):** Tracks player-modified chunks in memory with zero tick-thread I/O, emits CRC32-protected binary manifests on coalesced flush, and enables safe offline pruning/delta backups during zero-player idle windows.

This architecture generalizes directly to any repurposed office PC, mini-PC, or SBC with modest CPU cores, abundant RAM, and slow/wear-sensitive storage (microSD, eMMC, USB flash, or aging spinning HDD).

---

## 2. Hardware Baseline: Vilros Raspberry Pi 5 16GB Starter Kit

| Component | Specification | Implication for Minecraft Server |
|---|---|---|
| **SoC / CPU** | Broadcom BCM2712 (D0 stepping on 16 GB rev 1.1+), 4× 64-bit Arm Cortex-A76 @ 2.4 GHz, 512 KB L2/core, 2 MB shared L3, crypto extensions | Strong single-thread IPC for an SBC, but still far below modern desktop x86. All 4 cores must be usable via Folia + async I/O. |
| **Memory** | 16 GB LPDDR4X-4267 SDRAM | Massive advantage vs microSD. Allows 8–10 GB JVM heap *plus* 2–4 GB `tmpfs` staging *plus* healthy OS page cache and native buffers. |
| **Storage** | microSD slot with SDR104 bus mode (up to 104 MB/s theoretical sequential peak) | Sequential reads are decent; **random 4 KB writes, fsync storms, and sustained write amplification** cause tick stalls and accelerate flash wear. |
| **Cooling** | Active PWM fan + heatsink case connected to Pi 5 4-pin fan header | Essential for sustained 2.4 GHz boost across 4 loaded cores. Software must still monitor `/sys/class/thermal/thermal_zone0/temp` and `vcgencmd get_throttled`. |
| **Power** | 27W USB-C PD PSU (5V/5A, supports PD profiles) | Prevents under-voltage throttling (`0x1` / `0x10000` flags) under combined CPU + fan + I/O load. Sudden power loss remains a risk for in-memory buffers. |

**Key thermal note:** On Raspberry Pi 5, active fan curves ramp automatically via the 4-pin PWM header, while thermal throttling degrades clocks around 80°C–85°C. Telemetry MUST track both temperature and firmware throttling flags so benchmarks distinguish CPU bottlenecks from thermal/power throttling.

---

## 3. Why Stock Minecraft Chokes on Pi 5 + microSD

### 3.1 Single-Thread Tick Loop Saturation
Minecraft maintains a 20 TPS target = **50 ms per tick budget**. On stock Vanilla or Paper, the entire Overworld/Nether/End tick loop runs on a single thread. With 30–50 dispersed players loading overlapping chunks, hoppers, farms, and mobs, one Cortex-A76 core hits 100% (MSPT > 50 ms, TPS dropping below 15) while the other 3 cores remain largely idle.

### 3.2 Random 4 KB Chunk I/O & microSD Write Stalls
Stock Minecraft uses the **Anvil (`.mca`)** region format:
- Each 32×32 chunk region is stored as individually zlib-compressed chunks padded to **4096-byte (4 KB) sectors**.
- Unload/autosave cycles trigger bursts of small random writes and metadata updates.
- On a microSD card, uncoalesced random 4 KB writes cause controller garbage-collection pauses and Linux dirty-page flush stalls that freeze the server for hundreds of milliseconds to seconds while also shortening flash lifespan.

### 3.3 Garbage Collection (GC) Pauses
Java 21 is mandatory for Minecraft 1.21. With default GC settings and large heaps (8–12 GB), stop-the-world pauses can spike MSPT past 50 ms when players explore or trigger entity bursts. Choosing GC flags on ARM64 is a **latency vs. CPU-overhead tradeoff**:

| Collector (Java 21 ARM64) | Pause Profile | CPU Overhead | Memory Overhead | Best Fit on Pi 5 16GB |
|---|---|---|---|---|
| **G1GC + Aikar's Flags** | Small incremental STW pauses (usually < 5–20 ms on tuned 8–10 GB heap) | **Lowest** baseline CPU cost; leaves maximum cycles for A76 tick threads | Low | **Recommended default** when CPU-bound on 4 cores |
| **Generational ZGC** (`-XX:+UseZGC -XX:+ZGenerational`) | Sub-millisecond pauses (< 1 ms) even on 10–12 GB heaps | **~5–15% higher** CPU overhead due to concurrent load barriers & GC threads | Moderate | **Optional** for large heaps (10–12 GB) when `spark` proves G1GC hitching dominates |

> **Important rule:** Never mix Aikar's G1GC flags with ZGC flags—they conflict or are ignored. Always set `-Xms` equal to `-Xmx` for ZGC and leave OS + `tmpfs` + native headroom (never `-Xmx16G`).

### 3.4 Entity AI, Pathfinding, and Tile-Entity Cost
Villager POI/pathfinding, crammed animal farms, hostile mob spawning across 30+ player spheres, and hopper transfers scale poorly on ARM cores. In `vanilla-faithful` mode, PiScaleMC relies on Paper/Folia entity activation ranges, safe per-chunk caps, and dynamic TPS-governed `simulation-distance` rather than breaking player farms. In `extreme` mode, it applies tighter caps, faster item merging, and aggressive distant AI throttling.

### 3.5 Bedrock–Java Translation Overhead (Geyser + Floodgate)
Supporting Bedrock clients via **GeyserMC + Floodgate** adds:
- **CPU:** Translating Bedrock RakNet/NetherNet packets, chunk palettes, block states, and entity metadata into Java Edition protocol equivalents.
- **Native Memory:** Geyser/Netty buffers and native ARM64 (`aarch64`) libraries such as `libdatachannel` consume **off-heap RAM** outside `-Xmx`.
- **Folia Compatibility Nuance:** Geyser and Floodgate support Paper and Folia, and ARM64 (`aarch64`) is supported natively on Java 21. However, on heavy Bedrock populations (>35–40 Bedrock players) or when eliminating backend plugin threading quirks, running **Geyser-Velocity + Floodgate-Velocity** on a lightweight Velocity proxy in front of Folia is the cleanest topology. On a single stock Pi 5 16GB, running Geyser directly is viable for 25–50 mixed players if off-heap RAM is budgeted explicitly.

---

## 4. Server Engine Comparison (Minecraft 1.21, 4-Core ARM64)

| Engine | Threading Model | Vanilla Fidelity | Plugin / Mod Ecosystem | Memory Efficiency | Best Use Case on Pi 5 16GB |
|---|---|---|---|---|---|
| **Folia** | **Regionized multithreading** (independent `16×16` chunk region sections ticking in parallel) | High (Paper-level gameplay patches) | Strict: **Folia-supported plugins only** (`folia-supported: true`); `spark-folia` specific build required | Good (slightly higher metadata overhead than bare Paper) | **Primary PiScaleMC target** for 25–50+ *dispersed* players using all 4 A76 cores |
| **Paper** | Single main tick thread + async chunk I/O/lighting | High (industry standard SMP compatibility) | Broadest Bukkit/Spigot/Paper ecosystem | Good | **Fallback target** for hub/spawn events where all players stand in one region, or legacy plugins |
| **Purpur** | Same as Paper + `purpur.yml` gameplay/AI toggles | Configurable (can break vanilla if tweaked) | Same as Paper | Good | Optional Paper replacement when admins want villager lobotomization or custom gameplay toggles |
| **Fabric** (`+ Lithium`, `C2ME`, `FerriteCore`) | Single main tick thread + C2ME multi-threaded chunk gen/I/O | **Highest** (near-100% technical redstone/farms) | Fabric mods only (no standard Bukkit plugins) | **Best** (`FerriteCore` cuts heap noticeably) | Small private technical SMPs (5–20 players) without Bukkit plugin requirements |

### Why Folia Wins for Dispersed 25–50+ Players—and Its Limits
- **Strength:** Players spread across towns, mining tunnels, Nether hubs, and exploration routes execute on independent Folia tick regions across all 4 Cortex-A76 cores.
- **Hard Limit:** If *all 50 players crowd into the same 16×16 chunk region* (e.g., a spawn PvP event or giant ender-pearl stasis gathering), Folia merges those chunks into **one** region thread and falls back to single-core performance.
- **Operational Requirement:** Standard `spark` does not load on Folia; servers must install the dedicated **`spark-folia`** build. **Chunky** natively supports Folia pre-generation.

---

## 5. RAM-First microSD Survival Architecture

### 5.1 Realistic 16 GB RAM Budget (Never Allocate 16 GB to `-Xmx`)

| Slice | G1GC Profile (Default) | Generational ZGC Profile | Purpose |
|---|---:|---:|---|
| **JVM Heap (`-Xms/-Xmx`)** | 8–10 GB | 10–11 GB | World chunks in RAM, entities, plugins, GC headroom |
| **`tmpfs` Write-Coalescing Stage** | 2–3 GB | 2 GB | Absorbs hot region writes & delta manifest staging before batched microSD sync |
| **Linux OS + Kernel + `zram` + Systemd** | 1.5 GB | 1.0 GB | OS services, SSH, journald, kernel slab |
| **Off-Heap (JVM Metaspace, Netty, Geyser native)** | 1.5 GB | 1.5 GB | Direct byte buffers, `libdatachannel`, Geyser translation caches |
| **Linux Page Cache / Free Buffer** | 1–3 GB | 0.5–1.5 GB | Read caching of `.mca` / `.psdm` files, OOM safety margin |
| **Total** | **16 GB** | **16 GB** | Prevents Linux OOM killer while eliminating hot-path flash reads/writes |

### 5.2 Kernel & Writeback Tuning
To avoid both premature flash wear and sudden multi-second I/O stalls:
- `vm.swappiness` lowered (e.g., `10` with `zram-tools` compressed swap as emergency cushion, avoiding swap on microSD).
- `vm.dirty_background_ratio` / `vm.dirty_ratio` tuned conservatively so writes trickle smoothly rather than dumping gigabytes at once.
- `vm.dirty_writeback_centisecs` increased modestly to let the kernel coalesce repeated sector updates in RAM before hitting the SD controller.
- CPU frequency governor set to `performance` so Cortex-A76 cores do not pay ramp-up latency spikes during bursty ticks.

### 5.3 Safe Coalesced Sync & Power-Loss Realism
A `tmpfs` staging directory cuts microSD write amplification dramatically, **but RAM is volatile**:
- Periodic atomic `rsync`/flush copies dirty files from `tmpfs` staging to persistent microSD storage during idle windows and scheduled intervals.
- Systemd `ExecStop` guarantees a final flush on graceful shutdown/reboot.
- All PiScaleMC binary manifests (`.psdm`) write to a temp file, `fsync`, and atomically rename, protected by a **CRC32 checksum** so a sudden power cut never silently corrupts tracking state.

### 5.4 Aggressive Pre-generation
World generation is one of the heaviest CPU + disk operations in Minecraft. Pre-generating the playable radius (e.g., 3,000–5,000 blocks for SMP) offline or during setup with **Chunky** converts unpredictable runtime stalls into fast read-only chunk loads cached in RAM.

---

## 6. Storage Format Analysis: Linear (`.linear`) / Zstd vs Anvil (`.mca`)

| Dimension | Anvil (`.mca`) | Linear (`.linear`) | Modern Slab/Zstd (e.g., `.lca`) |
|---|---|---|---|
| **Compression** | zlib (DEFLATE) | Zstandard (zstd) | Zstandard (zstd) |
| **Layout** | Individual chunks padded to 4 KB sectors | Entire 32×32 region as one continuous zstd stream | Optimized slab/region chunks |
| **World Size** | 100% baseline (wasted padding, `.mcc` overflow >1 MB) | **~30–50%+ smaller** (Overworld/Nether); up to **~95% smaller** (The End) | **~40–50%+ smaller** |
| **Disk I/O Pattern** | High random IOPS, fragmented | Sequential whole-region reads/writes | Optimized random reads/writes |
| **Folia Compatibility** | **Native (zero patches)** | Requires specialized forks/patches due to concurrent multi-region access within one 32×32 file | Requires dedicated plugin/mod hooking `RegionFileStorage` |

**PiScaleMC Decision:** Keep **Anvil (`.mca`)** as the mandatory zero-patch runtime baseline on stock Folia/Paper so world data remains 100% portable and compatible with Chunky, backup tools, and future Minecraft upgrades. Gain zstd-class I/O and backup savings immediately via:
1. `tmpfs` write-coalescing (eliminating random 4 KB microSD hits during live ticks), and
2. Seed-delta pruning + compressed backup archives (`tools/delta-prune` `pack` mode).

Admins who later migrate to a Folia-compatible Linear/zstd format can do so optionally without changing PiScaleMC's `PSDM` tracking contract.

---

## 7. Seed-Delta Dirty-Chunk Storage: CPU-vs-Disk Tradeoff

Storing unmodified wilderness chunks forever wastes microSD space, write cycles, and backup bandwidth. Conversely, blindly deleting chunks and regenerating them on-demand while players are online **destroys MSPT** on Cortex-A76 cores.

### Decision Matrix: Keep vs. Cache vs. Prune

| Chunk State | Player-Modified (Dirty)? | Recently Visited? | Action | Rationale |
|---|---|---|---|---|
| **Player builds, chests, farms, terrain edits** | **Yes** | Any | **Keep permanently on disk** (+ include in delta backups) | Irreplaceable player state; tracked via `PSDM` dirty bitmask. |
| **Spawn hub, roads, popular biomes** | No | **Yes** | **Cache in RAM / keep pre-generated on disk** | Fast read-only load avoids repeated CPU regeneration spikes. |
| **Cold exploration corridors (never edited)** | No | No | **Prune safely during offline/idle maintenance** | Saves microSD capacity and backup size; regenerates from seed if ever revisited. |
| **Chunks created on an older MC version** | No | Any | **Block pruning unless `--expected-mc-version` matches** | Regenerating across terrain-gen version changes causes ugly **cliff seams** at chunk borders. |

### Guardrails
1. **Zero tick-thread I/O:** `DeltaEventListener` only updates an in-memory `ConcurrentHashMap`. All manifest serialization happens asynchronously or during idle maintenance.
2. **Version-mismatch guard:** `delta_prune.py` requires `--expected-mc-version` so upgrading Minecraft versions never accidentally prunes old-generator chunks into modern cliff seams.
3. **Inhabited-time safety:** Even unmodified chunks can be cross-checked against Anvil `.mca` region headers before pruning so populated structures/chunks are handled transparently in `--dry-run` reports first.

---

## 8. Key Risks & Honest Limitations

- **Single-region crowd limit:** Folia scales horizontally across *spread-out* players. 50 players standing inside the same 16×16 chunk region will still saturate one Cortex-A76 core.
- **CPU headroom under GenZGC:** While Generational ZGC removes pause spikes, its 5–15% CPU overhead can hurt peak throughput on 4 cores compared to tuned G1GC. Always benchmark both with `spark-folia`.
- **microSD variance:** Cheap or counterfeit SD cards degrade sharply under sustained writes even with write coalescing. Use an A2-rated card from a reputable vendor and keep off-device delta backups.
- **Power loss:** `tmpfs` accelerates I/O by deferring writes; a power cut between flushes can lose recent minutes of unsaved state. Mitigate with frequent coalesced delta flushes and a small UPS if running publicly.
- **Plugin compatibility:** Folia rejects non-Folia plugins. Admins needing legacy single-thread plugins should switch `--engine paper` and accept lower dispersed-player headroom.
