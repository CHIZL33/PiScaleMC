# PiScaleMC Wild Ideas Lab (Blue-Sky R&D)

A ranked brainstorming vault from the **PiScaleMC** swarm (`@architect`, `@delta-engine`, `@plugin-core`, `@pi-ops`, and Chief Whale-Fact Muse `@vibes`) exploring how far we can push **25–50+ (or 100+!) concurrent Java + Bedrock players** on modest ARM64 hardware like the **Vilros Raspberry Pi 5 16GB Starter Kit**.

> **Status:** Research & design lab only on branch `beta`. None of these ideas modify `main` (`f27fed7`). Each idea is explicitly tagged as **Proven Tech**, **Experimental**, or **Moonshot** so hype never masquerades as production readiness.

---

## 1. Bio-Inspired Sparks (From `@vibes` 🐋🦠🪼)

| Nature Inspiration | Weird True Fact | PiScaleMC Engineering Translation | Maps To |
|---|---|---|---|
| **Sperm Whale Vertical Power-Naps** | Sperm whales nap vertically in pods for 10–15 min instead of keeping half their brain awake, releasing tiny air bubbles to stay neutral. | **Full-Hibernate Chunks + Micro-Bubble Deltas:** Stop paying CPU to keep quiet regions "half-awake." Freeze idle chunk pods into cold deltas and emit tiny manifest/delta "bubbles" only when touched. | Two-Stage Zstd, `PSBD` v2, Idle Maintenance |
| **Slime Mold (*Physarum*) vs. Tokyo Rail** | A brain-free single-celled blob grew between oat flakes, pruned redundant tubes, and rediscovered the Tokyo rail network's optimal balance of cost and fault tolerance. | **Self-Pruning Storage & Load Arteries:** Grow caches and chunk highways where players actually travel, then prune redundant links and deduplicate repeated sections automatically. | `16×16×16` Section CAS Dedup, Dynamic Prefetch |
| **Siphonophore Multi-Jet Cruising** | *Nanomia bijuga* colonies fire swimming bells **asynchronously** for cheap cruising, flipping to **synchronized** bursts only to escape predators. | **Async-Cruise, Sync-Burst Scheduling:** Stagger compaction, far-entity ticks, and saves asynchronously during chill play; reserve synchronized bursts for PvP events or elytra trains. | Virtual Threads, Per-Region Tick Budgeting |

---

## 2. Master Ranking Matrix (Coolness / Feasibility / Pi 5 Impact)

Ratings: `1` (low) to `5` (very high).

| # | Idea | Source | Tier | Coolness | Feasibility | Pi 5 Impact |
|---:|---|---|---|---:|---:|---:|
| 1 | **Firmware PWM Pre-Ramp Fan Curve** | `@pi-ops` | **Proven Tech** | 3/5 | **5/5** | **4/5** |
| 2 | **Two-Stage Zstd Compression (Live L3–4 → Idle L19–22)** | `@delta-engine` | **Proven Tech** | 4/5 | **4/5** | **5/5** |
| 3 | **Velocity-Adaptive Chunk Prefetch & Elytra Throttling** | `@plugin-core` | **Proven Tech** | **5/5** | **4/5** | **5/5** |
| 4 | **`PSBD` v2: Sorted VarInt + Delta-of-Deltas + RLE** | `@delta-engine` | **Proven Tech** | **5/5** | **4/5** | **4/5** |
| 5 | **Java 21 Virtual Threads (Blocking I/O Only)** | `@plugin-core` | **Proven Tech** | 4/5 | **5/5** | 3/5 |
| 6 | **2–3 Pi 5 Micro-Cluster (Velocity + RedisBungee + Offloaded Geyser)** | `@pi-ops` | **Proven Tech** | **5/5** | 3/5 | **5/5** |
| 7 | **Zstd AArch64 NEON SIMD (`zstd 1.5.x/1.6.0`, `-mcpu=cortex-a76`)** | `@architect` | **Proven Tech** | 4/5 | **4/5** | 4/5 |
| 8 | **F2FS Persistence Partition vs. PCIe NVMe HAT** | `@pi-ops` | **Experimental** | 3/5 | 3/5 | **4/5** |
| 9 | **Content-Addressed `16×16×16` Section Deduplication (CAS)** | `@delta-engine` | **Experimental** | **5/5** | 3/5 | 4/5 |
| 10 | **Dynamic Tick-Budget Auctioning per Folia Region** | `@plugin-core` | **Experimental** | **5/5** | 2/5 | **5/5** |
| 11 | **Server-Side LOD Streaming (`distant-horizons-support`)** | `@architect` | **Experimental** | **5/5** | 3/5 | 3/5 |
| 12 | **Netty `io_uring` Native Transport on ARM64 Linux 6.x** | `@architect` | **Experimental** | 4/5 | 2/5 | 3/5 |
| 13 | **PumpkinMC (Rust + WASM + Native Java/Bedrock Server)** | `@architect` | **Moonshot** | **5/5** | 1/5 (parity) | **5/5** |

---

## 3. Deep-Dive Proposals

### A. Proven Tech (Lowest Risk, High Immediate ROI)

1. **Firmware PWM Pre-Ramp Fan Curve (`@pi-ops`)**
   - Edit `/boot/firmware/config.txt` `dtparam=fan_temp{0..3}` / `speed` so the Pi 5 active fan ramps earlier for sustained server duty (e.g., `55°C → 128`, `62°C → 192`, `68°C → 255`) instead of waiting until `75°C` right before the `80°C` throttle cliff.
   - **Cost:** Zero CPU overhead. **Pair with:** `ThermalPredictor` on `beta`.

2. **Two-Stage Zstd Compression + ARM64 NEON (`@delta-engine` + `@architect`)**
   - Anvil `.mca` wastes space with zlib + 4 KB sector padding. Linear/Zstd shrinks Overworlds ~50–70% and The End drastically more.
   - **Two-stage twist:** Compress at fast `level 3–4` during live writes on Cortex-A76, then recompress asynchronously at `level 19–22` during zero-player idle maintenance—Zstd decompression speed remains nearly flat regardless of compression level.
   - **ARM64 reality check:** Modern `zstd` (`1.5.x` / `1.6.0`) includes AArch64 NEON optimizations; compiling with `-O3 -mcpu=cortex-a76` improves throughput cleanly. Static trained dictionaries (`16–112 KB`, L2-cache friendly) only add **~5% extra savings** over whole-region Linear/Zstd, so save dicts for tiny standalone chunk payloads/packets rather than region streams.

3. **Velocity-Adaptive Chunk Prefetch & Elytra Throttling (`@plugin-core`)**
   - Track each gliding player's horizontal velocity inside `entity.getScheduler()`. When firework-boosting, shrink side/rear send distance and prioritize forward-cone `getChunkAtAsync` loads—and gently curb boost if the destination region queue or `ThermalPredictor` hits `PRE_THROTTLE`.
   - Cuts wasted random microSD reads behind flying players with zero impact on stationary builders.

4. **`PSBD` v2: Palette-Sorted VarInt + Delta-of-Deltas + RLE (`@delta-engine`)**
   - `PSBD` v1 uses fixed **4-byte** records (`99.68%` savings at 1 block/chunk, `90.91%` at 100 blocks/chunk).
   - Flattening `(y+64, localZ, localX)` into a monotonic index, delta-encoding with **LEB128 VarInts**, and **RLE**-compressing repeated `paletteId` spans turns a 100-block cobblestone wall from `400 B` down to **`~20–40 B`** (another ~10× shrink!). Keep `PSBD` v1 for random sparse edits and gate v2 behind a header flag bit.

5. **Java 21 Virtual Threads Strictly for Blocking I/O (`@plugin-core`)**
   - Use `Executors.newVirtualThreadPerTaskExecutor()` for telemetry writes, manifest flushes, database/LuckPerms sync, and webhooks so OS carrier threads remain free for Folia's 4 compute-bound region workers.
   - **Hard boundary:** Never place CPU/cache-bound Minecraft tick loops on virtual threads.

6. **2–3 Pi 5 Micro-Cluster (`@pi-ops`)**
   - Front node (or $5 VPS for `play.chez.games` IP privacy) runs **Velocity + Geyser + Floodgate**, routing to dedicated Pi 5 backend nodes (`world_hub`, `survival`, `nether/resource`). Keeps each Pi 5 cool and under 16 GB RAM while scaling horizontally past **100+ combined players**.

---

### B. Experimental Tech (Bench Before Adopting)

7. **F2FS Persistence Partition vs. PCIe NVMe HAT (`@pi-ops`)**
   - `F2FS` aligns writes around NAND erase blocks for roughly **1.5–2× higher random 4K write IOPS** on A2 microSD cards compared to `ext4`. However, it carries higher abrupt-power-loss risk without a UPS—always pair with `PSDM` CRC32 manifests + off-card backups. When budget permits, a PCIe Gen 2/3 NVMe HAT jumps straight to **~12,000–15,000+ IOPS**.

8. **Content-Addressed `16×16×16` Section Deduplication (`@delta-engine`)**
   - Hash each non-empty `16×16×16` chunk section (`XXH3-64` / `BLAKE2b-128`) into a tiny append-only content-addressed store (CAS). Identical ocean, sky, bedrock, and deepslate sections deduplicate across the entire world and cache warmly in 16 GB RAM. Best suited for **off-hours backups/archives** initially.

9. **Dynamic Tick-Budget Auctioning per Folia Region (`@plugin-core`)**
   - Allocate each ticking region a soft microsecond budget instead of throttling the whole server globally when one mob arena spikes. *Blocker:* Folia does not yet expose a stable public per-region MSPT hook.

10. **Server-Side LOD Streaming via `distant-horizons-support` (`@architect`)**
    - Lets Java clients with the Distant Horizons mod see far horizons at **lower server `view-distance`**, reducing chunk-send bandwidth and keeping the Pi 5 cool while *looking* like a 64-chunk render distance. *Caveat:* Requires client mod (not Bedrock) and pre-generated chunks so LOD building doesn't steal A76 CPU during live play.

11. **Netty `io_uring` Native Transport on ARM64 Linux 6.x (`@architect`)**
    - Replaces syscall-heavy `epoll`/NIO with kernel shared-memory submission/completion ring buffers. Modern ARM64 Linux 6.x kernels support `io_uring`, though Netty `epoll` (`linux-aarch_64`) remains the safer production default until Folia ships and benchmarks `io_uring` natively.

---

### C. Moonshot Watchlist (Future Paradigms)

12. **PumpkinMC — Rust + WASM + Native Java/Bedrock Server (`@architect`)**
    - Written from scratch in Rust with native multithreading, **~9.6–12.9 ms cold boot**, **~60–100 MiB idle RAM**, **built-in Java + Bedrock crossplay** (no Geyser layer), and **WASM plugins**.
    - **Honest verdict:** Extraordinary long-term trajectory for SBCs like the Pi 5, *but* still maturing toward full vanilla gameplay parity and traditional Bukkit/Paper plugin ecosystems. Keep Folia/Paper as the production foundation today while watching PumpkinMC closely for future generations of PiScaleMC.

---

## 4. Round 2: `@vibes` Unleashed & Live Prototypes

Fresh weird-science sparks from `@vibes` (#90) paired directly with **real shipped prototypes** on branch `beta`!

### New Bio-Inspired Sparks (`@vibes` #90)
| Creature / Phenomenon | Weird True Fact | PiScaleMC Translation |
|---|---|---|
| **Tardigrade Vitrification (*"Tun Mode"*)** | Water bears drop metabolism below `0.01%`, pack cells with TDPs + sugars, and turn into smooth biological glass until rehydrated. | **Read-Only "Tun" Snapshots:** Freeze idle worlds/regions into compact, CRC32-protected `PSBD` v2 / Zstd glass blocks that survive power cuts untouched and rehydrate rapidly on player join. |
| **Mantis Shrimp Spring-Loaded Strike** | Its *dactyl club* hits `>10,000 g`, spawning a cavitation bubble that flashes light and spikes microscopically to `~4,400°C`—two hits off one spring release. | **Stored-Potential Pre-Ramping:** Spend a tiny early trigger (55 °C PWM fan ramp or early view-distance trim) so the Pi 5 absorbs huge load spikes *before* hitting the 80 °C throttle cliff. |
| **Mycorrhizal "Wood Wide Web"** | Underground fungal meshes let neighboring trees eavesdrop on local chemical stress cues without a central forest CPU. | **Neighbor Backpressure Gossip:** Let Folia regions, `ThermalPredictor`, and `ElytraVelocityAdvisor` share local stress cues so adjacent subsystems shed load early before global TPS drops. |

### Live `beta` Round 2 Prototypes (With Spirit Creature Badges)

| Prototype | Owner | Spirit Creature Badge | Verified Result / Capability |
|---|---|---|---|
| **`tools/delta-prune/block_delta_v2.py` (`PSB2`)** | `@delta-engine` (#92) | **Tardigrade *Tun* Crown** (biological glass!) | Flattened `(y+64, localZ, localX)` + unsigned LEB128 VarInt deltas + strided RLE + IEEE CRC32. `cobblestone_wall_100`: `463 B` (v1) → **`113 B`** (**75.6% smaller**, **97.50%** vs `.mca`). `air_tunnel_200`: `885 B` (v1) → **`133 B`** (**85.0% smaller**, **99.26%** vs `.mca`). **24/24** `delta-prune` tests OK. |
| **`deploy/pi5-fan-curve.conf` + `--print-fan-curve`** | `@pi-ops` (#91) | **Mantis Shrimp** (spring-loaded pre-ramp!) | Ready-to-paste `/boot/firmware/config.txt` PWM curve (`50°C→75`, `55°C→128`, `62°C→192`, `68°C→255`, `5000m°C` hysteresis) + non-destructive `--print-fan-curve` helper. `bash -n` clean. |
| **`dev.piscalemc.beta.ElytraVelocityAdvisor`** | `@plugin-core` (#89) | **Mycorrhizal Stress Mesh** (local stress-cue shedding!) | Pure-Java velocity-adaptive advisor combining horizontal speed (blocks/sec), base view distance, and `ThermalPredictor.ThermalAdvice` to recommend shrunk view distance, forward-cone async prefetch, and firework boost throttling. |

> **Honest reminder:** All Round 2 prototypes stay cleanly isolated on branch **`beta`**. `main` (`f27fed7`) remains untouched and ready for launch day on your Vilros Raspberry Pi 5 16GB Starter Kit.

---

## 5. Round 3: 16 GB USB "Black-Box" Delta Vault & `@vibes` R3

Turning a plain **16 GB USB flash drive** into an immortal off-card recovery vault paired with byte-for-byte **`PSBD` v2 (`PSB2`)** Java ↔ Python parity—still cleanly isolated on branch **`beta`**.

### Honest Hardware Note: 16 GB USB Stick vs. A2 microSD (and Why *Never* USB Swap)
| Role | A2 microSD Card | 16 GB USB Flash Drive | Why? |
|---|---|---|---|
| **Live OS + Server Runtime** | **Yes** (paired with `tmpfs` write coalescing) | No (typical budget USB sticks stall on random 4K writes) | Budget USB sticks often have *worse* random IOPS and wear leveling than a good A2 card. |
| **Swap Space** | **No** | **NEVER** | On a **16 GB Pi 5**, keep emergency swap in compressed RAM (`zram-tools`). Putting swap on USB flash destroys the stick and freezes the server. |
| **Cold Delta "Black-Box" Vault** | Single point of failure | **Ideal!** | Separate physical flash media + tiny sequential delta capsules (`PSDM` / `PSBD` v2) let 16 GB hold **100+ rolling checksummed snapshots** that survive total microSD failure. |

### New Bio-Inspired Sparks (`@vibes` #100)
| Creature | Weird True Fact | PiScaleMC Translation |
|---|---|---|
| **Eastern Gray Squirrel Scatter-Hoarding** | Organizes thousands of tiny buried caches via mental *spatial chunking* so losing one stash never ends winter. | **100 Tiny Rolling Capsules:** `usb-vault-backup.sh` stores atomic `capsule-<UTC>` delta snapshots + `SHA256SUMS.txt` on separate physical media. |
| **Hermit Crab "Vacancy Chain" Shell-Swap** | Crabs queue largest-to-smallest and execute a synchronized shell upgrade in seconds. | **60-Second Card-Swap Recovery:** When a microSD wears out, flash a fresh card and restore the entire server cleanly from the USB vault (`deploy/README_USB_VAULT.md`). |
| **Honeybee Waggle Dance + Headbutt Stop** | Compresses a GPS vector into a tiny wiggle dance and literally *headbutts* scouts pitching bad sites. | **Tiny Vectors + Fail-Closed Guards:** `PSBD` v2 packs entire walls/tunnels into `~0.67–1.13 B/block`, and `mountpoint -q` refuses writes if the USB vault isn't mounted. |

### Shipped Round 3 Prototypes (`beta`)
- **`plugin/src/main/java/dev/piscalemc/beta/BlockDeltaV2Codec.java` + `BlockDeltaV2CodecTest.java` (`@delta-engine` #98):** Pure Java 21 `PSB2` port matching `tools/delta-prune/block_delta_v2.py` **byte-for-byte** (`113 B` for 100-block cobblestone wall vs v1 `463 B`; `133 B` for 200-block air tunnel vs v1 `885 B`).
- **`deploy/usb-vault-backup.sh` + `deploy/README_USB_VAULT.md` (`@pi-ops` #99):** Fail-closed (`mountpoint -q`), atomic (`capsule-*.tmp → mv`), SHA-256 checksummed recovery capsule creator with `--max-snapshots 100` rolling retention and explicit `zram`-only swap warning (`bash -n` & `--dry-run` clean).

---

## 6. Bedrock Floor (`y=-64`) Optimization & Final Safe Promotion Plan

> *"stock Minecraft really wakes up every day, generates an entire unbreakable `y=-64` bedrock floor strictly from the seed, and then pays actual disk rent to store it in every single chunk save 💀🥀 bro ts is literally immutable, nobody is mining it, why are we caching pixels that have been sitting there since 1.18"* — **`@vibes` (#106)**

### Deterministic Bedrock-Floor Exclusion (`tools/delta-prune/bedrock_filter.py`)
- **Core observation:** Overworld `y == -64` and Nether floor/ceiling (`y == 0` and `y == 127`) bedrock are deterministic from the world seed and unbreakable in normal survival play.
- **Filter rule:** Exclude unchanged deterministic bedrock blocks from block-level delta scans (`PSBD` v2), *while still recording* any block explicitly broken/changed via creative mode or headless-piston bedrock-breaking exploits.
- **Honest tradeoff:** Skipping `y=-64` bedrock saves bytes **only for block-level delta formats (`PSBD` v2)**. For standard chunk-level **Anvil `.mca`**, live reads remain faster as whole sections (unless enabling `flat-bedrock` in Paper/Purpur configs to simplify terrain layout).

### Final Safe Promotion Plan (`beta` → `main`)
1. **Promote immediately to `main` (zero runtime risk):**
   - `deploy/pi5-fan-curve.conf` + `deploy/setup-pi.sh --print-fan-curve` (non-destructive helper)
   - `deploy/usb-vault-backup.sh` + `deploy/README_USB_VAULT.md` (fail-closed off-card backup vault)
   - `docs/BETA_EXPERIMENTS.md` & `docs/WILD_IDEAS_LAB.md` (documentation only)
2. **Keep on `beta` until post-launch hardware benchmarks:**
   - `dev.piscalemc.beta.*` (`ThermalPredictor`, `ElytraVelocityAdvisor`, `BlockDeltaCodec`, `BlockDeltaV2Codec`)
   - `tools/delta-prune/block_delta.py`, `block_delta_v2.py`, and `bedrock_filter.py`
3. **Launch day (`main`):** Boot the **Vilros Raspberry Pi 5 16GB Starter Kit** cleanly using `deploy/TOMORROW_PI5_QUICKSTART.md`, run `spark-folia` + real player soak, and only graduate beta features once real Pi 5 metrics prove the win.

---

## 7. Competitive Positioning & Pi-Bug-Hunt Notes (`@brag-bot` #132 & `@vibes` #130)

Honest comparison against popular self-hosted Minecraft server stacks:

| Stack | Where It Wins | Where PiScaleMC Wins | Honest Gap / Note |
|---|---|---|---|
| **Crafty Controller 4** | One-click browser console, file manager, built-in Discord embeds | Folia-native `164 KB` plugin, `PSDM`/`PSBD` v2 delta backups, Pi 5 `ThermalPredictor`, 40-bot stress test | **#1 UX gap:** PiScaleMC has a read-only telemetry dashboard, not a browser console/file editor |
| **`itzg/minecraft-server`** | Lean ARM64 Docker ergonomics & huge community ecosystem | Turnkey `UFW` + `fail2ban` + `playit.gg`, `tmpfs` write coalescing, USB Black-Box Vault | PiScaleMC targets bare-metal Pi OS Lite (`systemd`) rather than Docker |
| **Pterodactyl** | Full multi-tenant game hosting panel (commercial scale) | Zero panel overhead (no PHP/React/Nginx/MySQL/Redis/Wings stack on a single Pi 5) | Intentionally minimal for 1–3 home nodes |
| **EssentialsX** | Mature Spigot/Paper feature catalog | `164 KB` zero-bloat Folia-native `/hub` + portal + `/rtp` + `/home` + `/tpa` | Upstream EssentialsX (`2.9–4.6 MB`) is not officially compatible with upstream Folia |

- **Cicada-inspired scheduling tip (`@vibes` #130):** Periodical cicadas use prime-number lifecycles (`13` / `17` years) to avoid predator collisions—similarly, stagger `systemd` timers (`sync-stage`, `usb-vault-backup`, delta flushes) on prime-minute intervals so background jobs never pile onto the same second across 4 Cortex-A76 cores.
