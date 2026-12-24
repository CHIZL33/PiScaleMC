# Recommended Lightweight Spawn Maps for PiScaleMC (1.21.x)

Curated free, small-footprint Minecraft 1.21.x spawn/hub builds that load fast on a **Vilros Raspberry Pi 5 16GB** and keep friends engaged right when they join.

## Top Picks

1. **[Beautiful SMP Spawn – Natural Small 35×35 (1.20.x–1.21.x)](https://www.planetminecraft.com/project/beautiful-smp-spawn-natural-small-35-x35-version-1-20-x-1-21-x/)**
   - Cozy natural survival starter area with tiny footprint — virtually zero chunk load or entity overhead.
2. **[SMP Spawn – Small 10×10 Medieval (1.20.x–1.21.x)](https://www.planetminecraft.com/project/smp-spawn-small-10x10-medieval-1-20-x-1-21-x/)**
   - Ultra-minimal medieval starter pad so players step straight into your survival world.
3. **[Magical Survival Spawn | Crystal Island (Free Download)](https://www.planetminecraft.com/project/magical-survival-spawn-free-download-crystal-island-java/)**
   - Floating crystal island vibe — memorable first impression for Java & Bedrock players.
4. **[Survival Spawn by GamerPlayz183](https://www.planetminecraft.com/project/survival-spawn-6947948/)**
   - Includes a pre-built **arena**, **crates zone**, and **RTP portal** area to keep friends engaged between survival runs.
5. **[The Spiral Parkour (1.21.1)](https://www.planetminecraft.com/project/the-spiral-parkour-1-21-1/)**
   - Relaxing jump course with checkpoints — awesome side activity while waiting for friends to join.
6. **[1.21 Server Spawn Build (Solar-Punk Island)](https://www.planetminecraft.com/project/1-21-server-spawn-build/)**
   - Unique solar-punk starter island tailored for 1.21.

## Installing on Paper / Folia

### Option A — Use as your starter world
1. Download the map `.zip` and extract the world folder (it must contain `level.dat` and `region/`).
2. Stop the server (`sudo systemctl stop piscalemc`).
3. Replace `/opt/piscalemc/world` (back up the old one first), or upload as `world_spawn` and set `level-name=world_spawn` in `server.properties`.
4. Start the server (`sudo systemctl start piscalemc`).

### Option B — Paste into your existing survival world (schematic)
If the download is a `.schem` / `.litematic` file, paste it near `(0, y, 0)` with WorldEdit/FastAsyncWorldEdit (note: check Folia compatibility before adding plugins) and set spawn with `/setworldspawn`.

> **Pi 5 tip:** Stick to compact spawns (`10×10` to `250×250` blocks) and avoid massive entity-heavy builds (tons of armor stands, item frames, or hoppers) right at world spawn.
