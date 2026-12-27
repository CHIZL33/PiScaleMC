# PiScaleMC Thrift Hardware Guide ($20–$100 Used Minecraft Servers)

Congrats on finding a cheap machine — **PiScaleMC** isn't just for a Raspberry Pi 5. Almost any thrifted office PC, mini-PC, or old MacBook with **4+ GB RAM** and **OpenJDK 21** can host a rock-solid 24/7 Minecraft 1.21.x server with Geyser/Bedrock crossplay.

This cheat sheet tells you **what to buy, what to skip, and exactly what `deploy/start.sh` does with your RAM.**

---

## 1. Best Thrifted Hits ($20–$100)

| Machine | Target Era / CPU | Typical Price | Why It Rocks for Minecraft + Folia |
|---|---|---|---|
| **Dell OptiPlex** (`3040` / `3050` / `5050` / `7050` — Micro, SFF, or MT) | Intel 6th–7th gen Core `i5-6500` / `i5-7500` / `i5-6500T` (4c/4t) | **$35–$85** | Dirt-cheap corporate surplus, easy RAM/SSD upgrades, strong single-thread IPC vs budget SBCs, built-in Gigabit Ethernet, quiet fans |
| **Lenovo ThinkCentre Tiny** (`M700` / `M710q` / `M900` / `M910q`) | Intel 6th–7th gen `i5-6500T` / `i5-7500T` (4c/4t) | **$40–$95** | Tiny desktop footprint, low idle power draw (~8–15W), super reliable 24/7 hardware, easy M.2 NVMe + SATA slot access |
| **HP EliteDesk Mini** (`800 G2` / `G3` / `G4`) | Intel 6th–8th gen `i5-6500T` / `i5-8500T` (4c–6c) | **$45–$100** | Tool-less case, great cooling for its size; **G4 (`i5-8500T`, 6 cores)** is a monster for Folia region scaling |
| **Old MacBook Pro / Air (Intel, 2015–2019)** | Dual/Quad-core Intel Core i5/i7 | **$60–$150** *(if you already own one!)* | Free if already in a closet; SSD already built-in; runs `deploy/setup-mac.sh` cleanly via Homebrew `openjdk@21` |
| **Apple Silicon MacBook Air (M1, 2020+)** | Apple M1 (4P + 4E cores, `arm64`) | **$300+** *(great if already owned)* | Blazing single-thread IPC (beats most budget x86 office PCs!), fanless silent operation, native ARM64 OpenJDK 21 |

### What Specs Actually Matter Most
1. **Single-thread CPU speed (IPC + GHz) first:** Minecraft still runs hot chunks/crowded hubs on a single core (even on Folia when everyone gathers at spawn). A 6th-gen `i5-6500` easily beats an older 12-core server Xeon with slow clocks.
2. **Core count (4+ real cores) second:** Folia scales dispersed players across cores. `4c/4t` (`i5-6500T`) is the sweet spot for 10–35 players; `6c` (`i5-8500T`) unlocks even more headroom.
3. **SSD > HDD:** Even a cheap `$12` 128 GB SATA SSD eliminates random 4 KB chunk-load hitches that plague spinning laptop/desktop hard drives.
4. **RAM (`8 GB` sweet spot, `16 GB` ideal):** Lets `PiScaleMC` keep chunks warm in RAM and avoid swap completely.

---

## 2. RAM → Auto-Sized JVM Heap → Realistic Player Count

`deploy/start.sh` automatically detects RAM on **Linux** (`free -m`) and **macOS** (`sysctl -n hw.memsize`) and reserves headroom for the OS, native Netty/Geyser buffers, and page cache:

| System RAM | `start.sh` Auto Heap (`-Xms/-Xmx`) | Recommended Engine | Recommended Profile | Realistic Players (Dispersed) |
|---:|---:|---|---|---:|
| **≤ 4 GB** | **`2G`** | Paper | `extreme` (`view=5–6`, `sim=3–4`) | **~5–8 players** |
| **5–6 GB** | **`3G`** | Paper | `vanilla-faithful` or `extreme` | **~8–12 players** |
| **7–8 GB** | **`5G`** | Paper or Folia | `vanilla-faithful` | **~10–20 players** |
| **9–12 GB** | **`7G`** | Folia (or Paper) | `vanilla-faithful` | **~15–30 players** |
| **13–18 GB** | **`10G`** (w/ `tmpfs`) / **`11G`** (w/o) | **Folia (primary)** | `vanilla-faithful` / `extreme` | **25–40+ players** |
| **> 18 GB** | **`12G`** *(plus extra page cache)* | Folia + optional Velocity | `vanilla-faithful` | **40–60+ players** |

> **Rule of thumb:** Never allocate 100% of system RAM to `-Xmx`. Always leave OS + off-heap + page-cache headroom (especially when running Geyser/Bedrock crossplay, which uses native memory outside the Java heap).

---

## 3. Old MacBook Gotchas (Intel & Apple Silicon)

If you repurpose an old MacBook using `deploy/setup-mac.sh`:

1. **Battery swelling risk (plugged in 24/7):** Older MacBooks kept on a charger at 100% for months can swell their lithium battery. Inspect the bottom case / trackpad periodically; if it feels tight or bulges, replace or safely remove the battery (or use a charge-limiter tool like AlDente to cap at ~60–80%).
2. **Prevent sleep with `caffeinate`:** macOS loves going to sleep when idle. Wrap your launch command in:
   ```bash
   caffeinate -dimsu bash deploy/start.sh --profile vanilla-faithful --gc auto
   ```
3. **Lid-closed ("clamshell") thermal warning:** Intel MacBooks vent a lot of heat through the keyboard/hinge area. Leave the lid **slightly cracked or open** with good airflow (and never bury it in a closet or on a blanket).
4. **Intel (`x86_64`) vs. Apple Silicon (`arm64`) OpenJDK 21:** Homebrew installs the right native architecture automatically (`brew install openjdk@21`). Verify with `java -version` and `uname -m` (`x86_64` vs `arm64`).

---

## 4. Thrifting Red Flags to Avoid

- **HDD-only PCs with no SSD upgrade path:** Spinning 5400/7200 RPM drives stall on chunk saves and random reads. Budget `$10–$15` for a cheap SSD or use `tmpfs` write coalescing if RAM ≥ 16 GB.
- **2 GB RAM Chromebooks / ancient netbooks:** Not enough memory for Java 21 + Minecraft 1.21.x + OS overhead (instant OOM kills).
- **Missing proprietary power bricks (especially Dell Micro / Lenovo Tiny / HP Mini):** An OptiPlex Micro uses a specific `65W`/`90W` Dell barrel charger — buying a bare unit without the brick can cost an extra `$15–$25`. Confirm the adapter is included!
- **Dead CMOS battery (`CR2032`):** If the PC forgets time/BIOS settings after every unplug, replace the `$2` coin cell so clock skew doesn't break TLS, certificates, or scheduled backups.
- **BIOS password locked / Computrace enabled:** Always ask to boot into BIOS (`F2`/`F12`/`F10`) or test boot before paying.
- **Overpaying for old Xeon space heaters:** A 2012 dual-Xeon rack server screams like a jet engine, pulls 150W+ at idle, and runs *slower* per Minecraft tick than a quiet 15W `i5-6500T` OptiPlex Micro.

---

## 5. Quick Start on Any Thrifted Machine

### Linux (Ubuntu / Debian / Raspberry Pi OS Lite 64-bit)
```bash
git clone https://github.com/CHIZL33/PiScaleMC.git
cd PiScaleMC
sudo bash deploy/setup-pi.sh --engine folia --profile vanilla-faithful --with-addons
# Accept EULA, then:
bash deploy/start.sh --profile vanilla-faithful --gc auto
```

### macOS (Old Intel MacBook or Apple Silicon M1+)
```bash
git clone https://github.com/CHIZL33/PiScaleMC.git
cd PiScaleMC
bash deploy/setup-mac.sh --engine folia --mc-version 1.21.4 --with-addons
# Accept EULA, then prevent sleep while running:
caffeinate -dimsu bash deploy/start.sh --profile vanilla-faithful --gc auto
```

### Windows 10/11 (Old Laptop / Desktop)
```powershell
.\deploy\build-and-run-windows.ps1 -Build -Run -Gc auto
```
