# PiScaleMC — Next Session Handoff Prompt (Pi 5 Arrival Day)

Copy-paste this single message into any new Antigravity chat on your **Raspberry Pi 5** (or PC):

> **Read `NEXT_SESSION_PROMPT.md` in `PiScaleMC` and help me finish setting up `play.chez.games` on my Vilros Raspberry Pi 5 16GB.**

---

## Context for the Agent

We already built, security-hardened, tested, and pushed **PiScaleMC v1–v10** to [`https://github.com/CHIZL33/PiScaleMC`](https://github.com/CHIZL33/PiScaleMC).

### Hardware & Target
- **Hardware:** Stock **Vilros Raspberry Pi 5 16GB Starter Kit** (4× Cortex-A76 @ 2.4 GHz, 16 GB LPDDR4X RAM, microSD storage, active cooling fan, 27W PSU).
- **Goal:** Official-feeling **Java + Bedrock crossplay** Minecraft 1.21.x server at **`play.chez.games`** supporting **25–50+ players**, with strong security and minimal microSD wear.
- **Profiles:** `vanilla-faithful` (default, safe for farms/redstone) and `extreme` (aggressive scaling for max players), switchable via `/piscalemc profile <name>`.

### Already Verified (Do Not Rebuild From Scratch)
- **51/51 automated tests passing:**
  - `28/28` JUnit 5 tests in `plugin/` (compiled with Temurin JDK 21 + Gradle `8.10.2`)
  - `15/15` Python tests in `tools/delta-prune/` (incl. real Paper 1.21.4 `pack → prune → restore → SHA-256 NBT verify`, **`1.31%` backup size**, **`98.06%` reclaimable**)
  - `8/8` Python tests in `benchmark/` (incl. offline zero-CDN dashboard & API)
- **Live integration tested with 0 errors:**
  - Real **Paper 1.21.4 build 232** & real **Folia 1.21.4 build 6**
  - All external download APIs live-verified HTTP 200: PaperMC Fill v3 (`paper`/`folia`), GeyserMC v2 (`Geyser-Spigot`/`Floodgate-Spigot`), Modrinth (`Chunky`), `sparkapi.lucko.me` (`spark`), `metadata.luckperms.net` (`LuckPerms`)
- **Built-in PiScaleMC plugin features (`folia-supported: true`):**
  - TPS/MSPT Governor (hysteresis anti-flap), EntityOptimizer, `HostProfile`, `PiTelemetryCollector` (`127.0.0.1`-only metrics disabled by default), `IdleMaintenanceScheduler` (optional soft `Chunky` pause/resume)
  - `PSDM` v1 CRC32 dirty-chunk tracker (`dev.piscalemc.delta`) + `tools/delta-prune/delta_prune.py`
  - **Hub & Survival Return (`dev.piscalemc.hub`):** `/hub` (`/spawn`), `/back`, `/rtp` (async safe ground check), and **Nether Portal in `world_hub`** returning players to their exact last survival spot (or safe `/rtp` on first visit)
  - **Official Server Essentials (`dev.piscalemc.essentials`):** `/sethome [name]`, `/home [name]`, `/delhome <name>`, `/homes`, `/tpa <player>`, `/tpaccept`, `/tpdeny`, `/rules`, `/ping`, styled `+ Player`/`- Player` join/quit, first-join `play.chez.games` welcome banner, Adventure tablist header/footer
- **Security Hardening (`v10`):**
  - `online-mode=true`, `enforce-secure-profile=true`, `enable-rcon=false`, `enable-query=false`, `enable-command-block=false`, `log-ips=false`, `prevent-proxy-connections=false` (keeps Geyser/`playit.gg` working)
  - `piscalemc` admin command strictly `default: op`; home-name sanitization, `NaN`/`Infinity` coordinate rejection, `3s` `/home` & `/tpa` cooldowns, `UFW` + `fail2ban` + `--use-playit`

### Existing Domain & Accounts (IMPORTANT — Do NOT Break!)
- **GitHub:** `https://github.com/CHIZL33/PiScaleMC` (Public, CI workflow at `.github/workflows/ci.yml`)
- **Name.com domain:** `chez.games` (existing **7 live DNS records — DO NOT EDIT OR DELETE**):
  - `A chez.games → 75.2.60.5` (live Netlify site)
  - `CNAME www.chez.games → chez-games.netlify.app` (live Netlify site)
  - 3× `MX` + 2× `TXT` for **Zoho Mail**
  - Only add a **new** record for **`play.chez.games`**!
- **`playit.gg`:** Account created (user stopped at *"Where will you run playit?"* → pick **`Your computer`** for Linux/Pi 5).

---

## Step-by-Step Checklist for Today

1. **Verify Pi 5 OS & Storage**
   - Confirm `uname -m` is `aarch64` (64-bit OS), `free -h` shows ~16 GB RAM, and check active cooling / PSU.
2. **Run PiScaleMC Setup**
   ```bash
   git clone https://github.com/CHIZL33/PiScaleMC.git
   cd PiScaleMC
   sudo bash deploy/setup-pi.sh --engine folia --build-plugin plugin --with-addons --enable-firewall --use-playit
   ```
   *(Review `eula.txt` and set `eula=true` when ready; start via `sudo systemctl enable --now piscalemc`.)*
3. **Install & Link `playit.gg` (No Router Port Forwarding, Home IP Hidden)**
   ```bash
   curl -SsL https://playit-cloud.github.io/ppa/key.gpg | gpg --dearmor | sudo tee /etc/apt/trusted.gpg.d/playit.gpg >/dev/null
   echo "deb [signed-by=/etc/apt/trusted.gpg.d/playit.gpg] https://playit-cloud.github.io/ppa/data ./public/" | sudo tee /etc/apt/sources.list.d/playit-cloud.list
   sudo apt update && sudo apt install -y playit
   playit
   ```
   - Link using the claim code (pick **`Your computer`** in the `playit.gg` wizard).
   - Create **two** free tunnels:
     - **Minecraft Java** → local TCP port **`25565`**
     - **Minecraft Bedrock** → local UDP port **`19132`**
4. **Point `play.chez.games` on Name.com**
   - Add **only** the new DNS record(s) for **`play.chez.games`** pointing to the `playit.gg` tunnel address (leave Netlify & Zoho Mail records untouched).
5. **Optional Lobby Spawn (`world_hub`)**
   - Install a compact 1.21.x spawn map from `docs/SPAWN_MAP_PICKS.md` (recommended: **Survival Spawn by GamerPlayz183**) as `/opt/piscalemc/world_hub` and verify a Nether Portal inside `world_hub` returns players to survival (or `/rtp` on first visit).
6. **Verify Live Health & Players**
   - Run `vcgencmd get_throttled` (expect `0x0`) and check CPU temp under load.
   - Join **`play.chez.games`** on Java (`:25565`) and Bedrock (`:19132`) and test `/hub`, `/rtp`, `/back`, `/sethome`, `/home`, `/tpa`, `/rules`, `/ping`, and `/piscalemc status`.
   - Set up **LuckPerms** ranks if desired and review `benchmark/README.md` for optional 25–50 bot load tests.

---

## Key Files
- `README.md` — Project overview & quick commands
- `deploy/TOMORROW_PI5_QUICKSTART.md` — Full unboxing-to-playable guide & security checklist
- `docs/DOMAIN_SETUP_CHEZ_GAMES.md` — DNS records, dynamic DNS, `playit.gg`, and Tailscale options
- `docs/SPAWN_MAP_PICKS.md` — Lightweight 1.21.x lobby maps & install steps
- `docs/ARCHITECTURE.md` & `docs/RESEARCH_REPORT.md` — Design & performance deep dives
- `tools/delta-prune/README.md` — World backup/pruning CLI
- `benchmark/README.md` — Load tests & offline live dashboard (`benchmark/serve_dashboard.py`)
