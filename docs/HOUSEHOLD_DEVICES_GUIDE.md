# Running PiScaleMC on Spare Household Devices

Practical breakdown of what can (and can't) host a **PiScaleMC** Minecraft server using hardware already laying around the house.

## 2014 MacBook Air (4 GB or 8 GB RAM) — YES

A 2014 MacBook Air (dual-core Haswell `i5-4260U` / `i7-4650U`, fast PCIe SSD, quiet fan) works cleanly for **~4–10 friends** on **Paper**:

- **Why `Paper` (not `Folia`):** With only **2 physical cores**, Folia's region thread-pool overhead hurts more than it helps. Both `deploy/setup-mac.sh` and `launcher/hardware_protocol.py` automatically detect `<= 2` physical cores and pick **`paper`**.
- **Big Sur / Monterey Homebrew caveat:** Apple's 2014 MacBook Air stops officially at **macOS 11 Big Sur**, where Homebrew dropped support for many modern formulas. Pass **`--direct-temurin`** (also triggered automatically when `sw_vers` reports macOS `< 13` or when Homebrew is absent):
  ```bash
  bash deploy/setup-mac.sh --direct-temurin --profile extreme
  ```
  This downloads **Adoptium Temurin OpenJDK 21 JRE** directly into `~/piscalemc-server/jdk21`.
- **Bonus RAM boost (optional Linux install):** Installing **Ubuntu Server 22.04/24.04** or **Debian 12** cuts idle OS RAM from ~2 GB (macOS) down to **~200 MB** — a huge win on a 4 GB Air!
- **Mandatory 24/7 safety checks:**
  1. Inspect the bottom case / trackpad for **battery swelling** before leaving it plugged in 24/7.
  2. **Crack the lid open** — the 2014 MacBook Air exhausts hot air through the screen hinge, so running clamshell-closed traps heat.
  3. Launch with `caffeinate -dimsu` (handled automatically by `launcher/Launch-PiScaleMC.command` and `desktop/Launch-App.command`).

## iPhones & iPads — NO (for hosting 24/7)

iOS aggressively kills background server processes, restricts dynamic JIT compilation required by Java's JVM, and limits raw socket/thermal autonomy for 24/7 hosting.

- **Best role for an iPhone/iPad:** Use it as a **Bedrock client** connecting via Geyser/Floodgate, or open PiScaleMC's PIN-protected **Mobile Admin Panel** (`launcher/admin_panel.py`) on your home Wi-Fi to monitor TPS/RAM, toggle settings, or run delta backups.

## Spare Household Device Matrix

| Device | Can Host? | Recommended Stack | Realistic Friends | Notes |
| :--- | :--- | :--- | :--- | :--- |
| **2014 MacBook Air (4 GB)** | Yes | Paper (`-Xmx2G`) + `extreme` (or PumpkinMC/Fabric+FerriteCore) | 3–6 | Crack lid, check battery, pre-gen with Chunky, use `--direct-temurin` |
| **2014 MacBook Air (8 GB)** | Yes | Paper (`-Xmx4G`) + `extreme` | 5–10 | Linux frees ~1.5 GB extra RAM |
| **Old Android Phone / Tablet (6–12 GB)** | Yes (separately) | **Anvil-MC** (formerly ARM-MC) or Termux + OpenJDK 21 / **PumpkinMC** | 3–10 | Disable battery optimization, remove thick case, leave 1–2 GB free for Android |
| **Old Windows Laptop / Dell OptiPlex** | Yes | Paper (2c) or Folia (4c+), auto-sized heap | 8–40+ | Replace spinning HDDs with a cheap SSD if possible; use `Launch-App.vbs` |
| **x86 Chromebook** | Maybe | Crostini Linux container or full Linux | 3–8 | Skip 2 GB RAM models |
| **Mini PC / Thin Client (Wyse, HP T630, N100)** | Yes | Paper or Folia via `setup-pi.sh` | 8–30+ | Great low-wattage 24/7 home servers |
| **Synology / TrueNAS NAS Box** | Yes | `docker-compose.yml` | 5–20+ | Sandboxed, zero host `systemd` edits |
| **iPhone / iPad** | No | — | — | Background kill + JIT limits; use as player or mobile admin client |
| **Xbox / PlayStation / Switch / Apple TV / Roku** | No | — | — | Locked OS; cannot run arbitrary server runtimes |

## Low-End Optimizations Borrowed from Anvil-MC & Community Research

1. **Tighter GC Pause Target (`MaxGCPauseMillis=50`) on <= 4 GB Hosts:** `launcher/hardware_protocol.py` now sets `jvm_pause_target_ms: 50` on <= 4 GB RAM machines (vs. `200` ms on larger heaps) to keep micro-stutters down on small 2–3 GB heaps.
2. **Optional Ultra-Low-RAM Core Advisory (`alternative_core_hint`):** On <= 4 GB hosts, `hardware_protocol.py` suggests **PumpkinMC** (Rust, ~100 MB idle, experimental vanilla/plugin parity) or **Fabric + FerriteCore + Lithium** (~10–15% lower memory footprint than standard Java cores).
3. **Spread Chunk Writes (`max-auto-save-chunks-per-tick: 6`):** Lowered in `deploy/configs/extreme/paper-world-defaults.yml` to prevent microSD/SSD save spikes.
4. **Live Inline SVG TPS History Sparkline:** Added to the Desktop App `Overview` view (strictly offline, zero CDNs, matching `DESIGN.md` / `ANTI_SLOP.md`).
5. **Pre-Generate With Chunky:** Still the #1 single lag killer on every low-end CPU — pre-generate a 2,500–3,000 block radius *before* friends join.
