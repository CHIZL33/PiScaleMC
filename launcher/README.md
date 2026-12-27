# PiScaleMC Universal Double-Click Launcher

One simple menu to start your server (with auto-sized RAM), view the offline telemetry dashboard, run backups, or check hardware on **Windows 11**, **macOS (Intel & Apple Silicon)**, **Linux PCs**, and **Raspberry Pi 5**.

## Windows 11
- Double-click **`Launch-PiScaleMC.bat`**.
- Uses `powershell -ExecutionPolicy Bypass` to call `deploy/build-and-run-windows.ps1` cleanly.

## macOS (Old MacBooks & Mac mini)
- First time only: **right-click → Open** on **`Launch-PiScaleMC.command`** (bypasses the macOS Gatekeeper warning on downloaded scripts).
- Automatically wraps the launcher with **`caffeinate -dimsu`** so your MacBook stays awake while hosting.
- If macOS says it isn't executable, run once in Terminal:
  ```bash
  chmod +x launcher/Launch-PiScaleMC.command launcher/launch-piscalemc.sh
  ```

## Linux / Raspberry Pi 5
```bash
chmod +x launcher/launch-piscalemc.sh
./launcher/launch-piscalemc.sh
```
Option `[3]` calls `deploy/usb-vault-backup.sh` directly to save a checksummed seed-delta recovery capsule to your 16 GB USB stick.

## Optional Proximity Voice Chat (`--with-voice`)
- **Simple Voice Chat** requires **UDP** (not covered by the single TCP Minecraft tunnel on `playit.gg`) and is **Java-only** (Bedrock cannot hear it; Java players need the client mod).
- On `playit.gg`, add a second custom UDP tunnel pointing to `127.0.0.1:24454`, then set `port=<external-port>` and `voice_host=<domain>:<external-port>` in `plugins/voicechat/voicechat-server.properties`.
