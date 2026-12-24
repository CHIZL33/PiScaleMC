# PiScaleMC — Tomorrow's Raspberry Pi 5 16GB Quickstart

Unboxing-to-playable guide for a stock **Vilros Raspberry Pi 5 16GB Starter Kit** (4x Cortex-A76 @ 2.4GHz, 16GB LPDDR4X RAM, microSD card, active fan/heatsink case, 27W 5V/5A PSU).

> Estimated time: ~20 minutes from unboxing to Java + Bedrock crossplay live.

---

## 1. Flash OS & First Boot (5 min)

1. Insert the microSD card into your PC and open **Raspberry Pi Imager**.
2. Choose:
   - **Device:** Raspberry Pi 5
   - **OS:** **Raspberry Pi OS Lite (64-bit)** (Debian Bookworm, headless — saves RAM & CPU vs Desktop)
   - **Storage:** Your microSD card
3. Click **Edit Settings** (OS customization):
   - Hostname: `piscalemc`
   - Username / Password: e.g. `pi` / strong password
   - Enable **SSH** (password or public-key auth)
   - Configure Wi-Fi (or better: plug in **Ethernet** for lowest jitter!)
4. Flash, insert microSD into the Pi 5, attach the **active cooling fan** (plug 4-pin PWM header into the board), and power on with the **27W PSU**.
5. Find the Pi's IP from your router or test:
   ```powershell
   ssh pi@piscalemc.local
   ```

---

## 2. Push PiScaleMC + Built Plugin From Windows (1 min)

From PowerShell on your Windows PC (in the `piscalemc` repo root):

```powershell
# Preview first (no changes):
.\deploy\push-to-pi.ps1 -PiHost piscalemc.local -PiUser pi -IncludeJar -DryRun

# Push deploy/, benchmark/, tools/, docs/, and built PiScaleMC.jar:
.\deploy\push-to-pi.ps1 -PiHost piscalemc.local -PiUser pi -IncludeJar
```

If you haven't built `PiScaleMC.jar` yet, omit `-IncludeJar` and pass `--build-plugin` to `setup-pi.sh` on the Pi (or build on Windows/WSL first).

---

## 3. Run Setup on the Pi 5 (5 min)

SSH into the Pi 5:

```bash
ssh pi@piscalemc.local
cd ~/piscalemc
chmod +x deploy/setup-pi.sh deploy/start.sh

# 1. Dry run first to inspect every action:
./deploy/setup-pi.sh --engine folia --profile vanilla-faithful --dry-run

# 2. Real install (downloads Folia + Geyser + Floodgate + Chunky + spark,
#    sets up 3G RAM-backed tmpfs staging, microSD sysctl, performance governor, systemd):
sudo ./deploy/setup-pi.sh --engine folia --profile vanilla-faithful
```

Copy the built plugin jar into `/opt/piscalemc/plugins/` (if pushed with `-IncludeJar`):

```bash
if [ -f ~/piscalemc/PiScaleMC.jar ]; then
  sudo cp ~/piscalemc/PiScaleMC.jar /opt/piscalemc/plugins/PiScaleMC.jar
  sudo chown piscalemc:piscalemc /opt/piscalemc/plugins/PiScaleMC.jar
fi
```

Accept the Mojang EULA (after reading https://aka.ms/MinecraftEULA):

```bash
sudo sed -i 's/eula=false/eula=true/' /opt/piscalemc/eula.txt
```

---

## 4. Start the Server & Verify Health (2 min)

```bash
sudo systemctl start piscalemc.service
sudo journalctl -u piscalemc.service -f
```

Confirm healthy startup:
- Log shows `arch=aarch64 cores=4 ram=16G ... gc=g1gc heap=10G` (or `heap=11G` if `--no-tmpfs`).
- Wait for `Done (...)! For help, type "help"`.
- Check Pi thermals & throttling:
  ```bash
  vcgencmd measure_temp
  vcgencmd get_throttled   # should be throttled=0x0
  ```

Optional: switch profiles live from console or in-game:
- `/piscalemc status`
- `/piscalemc profile vanilla-faithful` (default, farm/redstone safe)
- `/piscalemc profile extreme` (50+ player scaling)

---

## 5. Connect Java + Bedrock Players

- **Java Edition:** connect to `<pi-ip>:25565` (or `play.chez.games` once DNS is set — see `docs/DOMAIN_SETUP_CHEZ_GAMES.md`).
- **Bedrock Edition (Phone / Console / Win10):** connect via Geyser to `<pi-ip>:19132` (UDP `19132`). Floodgate lets Bedrock players join without a Java account.

---

## 5b. Lobby Spawn + Return Portal Setup (`world_hub`)

For a polished server hub with arena, crates, and a working RTP / Return Portal, we recommend **Survival Spawn by GamerPlayz183** as your `world_hub` lobby world:

1. **Install the lobby world:** Stop the server (`sudo systemctl stop piscalemc.service`), place the extracted **Survival Spawn** world folder at `/opt/piscalemc/stage/world_hub` (or `/opt/piscalemc/persistent/world_hub` so `sync-stage.sh` restores it cleanly), and set ownership (`sudo chown -R piscalemc:piscalemc /opt/piscalemc/persistent/world_hub`).
2. **Verify `config.yml` defaults:** In `/opt/piscalemc/plugins/PiScaleMC/config.yml`, confirm:
   - `hub.enabled: true`
   - `hub.world: "world_hub"`
   - `hub.survival-world: "world"`
   - `hub.nether-portal-returns: true`
3. **Start & test portals:** Start the server. Players can now use `/hub` (or `/spawn`), `/back`, and `/rtp`. Entering a **Nether Portal** inside `world_hub` automatically returns returning players to their exact last survival coordinates, or safely RTPs first-time players into `world`!

---

## 6. Pre-Generate World & Watch the Offline Dashboard

Before inviting 25–50 players, pre-generate your spawn area with **Chunky** (biggest TPS win on Pi 5):

```
chunky radius 1500
chunky start
```

Launch the zero-dependency offline dashboard (either on the Pi via SSH tunnel or on your PC after copying `telemetry.json`):

```bash
python3 benchmark/serve_dashboard.py \
  --telemetry /opt/piscalemc/plugins/PiScaleMC/telemetry.json \
  --results-dir benchmark/results \
  --port 8765
```

Open `http://127.0.0.1:8765/` in your browser (if running on the Pi, forward via `ssh -L 8765:127.0.0.1:8765 pi@piscalemc.local`).

---

## 7. Optional: Safe Backup & Delta Pruning

During maintenance (server stopped or idle):

```bash
python3 tools/delta-prune/delta_prune.py inspect --regions /opt/piscalemc/persistent/world/region --manifest /opt/piscalemc/plugins/PiScaleMC/delta-manifests/world.psdm
```

See `tools/delta-prune/README.md` for `pack`, `prune --dry-run`, and `restore`.

---

## 8. Security Checklist for `play.chez.games`

- **Hide your home IP:** Use **`playit.gg`** (`--enable-firewall --use-playit` in `setup-pi.sh`) so you don't expose your home IP or open inbound router ports.
- **Never port-forward SSH (`22`):** Keep SSH LAN-only (or behind Tailscale). `fail2ban` is installed by `setup-pi.sh` and `ufw limit 22/tcp` rate-limits brute force attempts.
- **Keep authentication strict:** Both config profiles ship with `online-mode=true`, `enforce-secure-profile=true`, `enable-rcon=false`, `enable-query=false`, `enable-command-block=false`, and `log-ips=false` (privacy).
- **Ranks & permissions:** Install **LuckPerms** via `--with-addons` and grant yourself admin only via console (`lp user <YourName> permission set piscalemc.admin true`). Never give untrusted players OP.
- **Backups:** Run periodic `delta_prune.py pack` backups off the microSD card (USB drive, PC, or cloud) before updating Minecraft versions.

