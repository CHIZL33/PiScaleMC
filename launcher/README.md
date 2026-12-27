# PiScaleMC Universal Control Panel Launcher

One double-click control panel (`manage_server.py`, zero external dependencies) for **Windows 11**, **macOS (Intel & Apple Silicon)**, **Linux PCs**, and **Raspberry Pi 5**.

## What's Inside
- `[1] First-Time Setup Wizard` — sets up server directory, `eula.txt`, MOTD, and guides the OS setup script.
- `[2] Start Server (auto-RAM)` — runs `deploy/start.sh` (w/ `caffeinate -dimsu` on macOS) or `deploy/build-and-run-windows.ps1` (Windows).
- `[3] Turn Features On / Off` — atomic `server.properties` editor (`pvp`, `white-list`, `online-mode`, `allow-flight`, `spawn-animals`, `spawn-monsters`, `difficulty`, `gamemode`, `max-players`, `view-distance`, `simulation-distance`, `motd`).
- `[4] Manage Owners, Admins & Whitelist` — edits `ops.json` (Owner = level `4`, Admin = level `3`) and `whitelist.json` with username validation.
  - *Tip:* On `online-mode=true` servers, once a player has joined, prefer running `op <Name>` in the live server console so Mojang's exact UUID is recorded.
- `[5] Built-in Tutorials & Guides` — quick in-terminal guides (*First-Time Setup*, *Java + Bedrock Join Info*, *`playit.gg`*, *Owner/Admin Commands*, *Backups & Restore*).
- `[6] Backups` — USB Vault (`deploy/usb-vault-backup.sh`) / `delta_prune.py`.
- `[7] Live Telemetry Dashboard` — launches `benchmark/serve_dashboard.py`.
- `[8] Hardware Check` — detects OS, arch, CPU cores, RAM, recommended JVM heap, and Java 21 status.

## Launch Commands
- **Windows 11:** Double-click **`Launch-PiScaleMC.bat`**
- **macOS (old MacBooks & Mac mini):** First time only, **right-click → Open** on **`Launch-PiScaleMC.command`** (auto-wraps with `caffeinate -dimsu`!)
- **Linux / Raspberry Pi 5:**
  ```bash
  chmod +x launcher/launch-piscalemc.sh
  ./launcher/launch-piscalemc.sh
  ```
- **Direct CLI check:** `python3 launcher/manage_server.py --hardware-check`
