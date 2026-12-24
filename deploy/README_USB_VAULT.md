# PiScaleMC 16 GB USB "Black-Box" Delta Vault

Turn any plain **16 GB USB flash drive** into an immortal off-microSD recovery vault for your Raspberry Pi 5 Minecraft server.

Because PiScaleMC stores **seed-delta world backups** (`world-delta.tar.gz` — typically ~1–2% of raw `.mca` size) alongside tiny player-state JSON files (`homes.json`, `player-locations.json`, `config.yml`), a single 16 GB USB stick easily holds **100+ verified recovery capsules** with rolling retention and `SHA256SUMS.txt` integrity checks.

---

## Honest Note: USB Stick vs. A2 microSD (and Why NEVER USB Swap!)

- **Why a USB vault works great:** Backups are **sequential, infrequent writes** (every few hours or nightly). Cheap USB 2.0/3.0 flash drives handle sequential capsule archives well, and keeping backups on a *second physical device* protects you completely if your microSD card dies or corrupts.
- **Why you should NOT run live world chunks on a cheap USB stick:** Budget flash drives often have *worse* random 4K write IOPS and endurance than a good **A2/V30 microSD card**—leave live chunks in RAM (`tmpfs`) + A2 microSD persistence (or upgrade to an M.2 NVMe HAT for 12,000–15,000 IOPS).
- **NEVER put swap on a USB stick:** On a 16 GB Raspberry Pi 5, keep swap in **`zram`** (compressed RAM). USB swap causes massive latency spikes and kills flash sticks rapidly.

---

## 1. Format & Mount the USB Drive Once

Find your USB partition (e.g., `/dev/sda1`):
```bash
lsblk
sudo mkfs.ext4 -L PISCALEMC_VAULT /dev/sda1
sudo mkdir -p /mnt/piscalemc-vault
sudo mount /dev/sda1 /mnt/piscalemc-vault
```

Add it to `/etc/fstab` with `nofail` so the Pi still boots cleanly even if the stick is unplugged:
```text
LABEL=PISCALEMC_VAULT /mnt/piscalemc-vault ext4 defaults,noatime,nofail 0 2
```

---

## 2. Run a Capsule Backup (Safe & Dry-Run First)

```bash
chmod +x deploy/usb-vault-backup.sh

# Preview first:
./deploy/usb-vault-backup.sh --usb-mount /mnt/piscalemc-vault --dry-run

# Real backup (refuses to write if USB isn't mounted!):
./deploy/usb-vault-backup.sh \
  --usb-mount /mnt/piscalemc-vault \
  --server-dir /opt/piscalemc \
  --max-snapshots 100
```

Each capsule (`piscalemc-vault/capsule-<UTC>/`) contains:
- `world-delta.tar.gz` (from `tools/delta-prune/delta_prune.py pack`)
- `homes.json`, `player-locations.json`, `config.yml`
- `ops.json`, `whitelist.json`, `server.properties` (if present)
- `SHA256SUMS.txt` (verify anytime with `sha256sum -c SHA256SUMS.txt`)

---

## 3. Schedule Automatic Nightly Backups (`cron`)

Add a root cron job (`sudo crontab -e`) to snapshot daily at 04:15 UTC:
```cron
15 4 * * * /opt/piscalemc/deploy/usb-vault-backup.sh --usb-mount /mnt/piscalemc-vault --server-dir /opt/piscalemc --max-snapshots 100 >> /var/log/piscalemc-vault.log 2>&1
```

---

## 4. 60-Second microSD Failure Recovery

1. Flash a fresh **Raspberry Pi OS Lite (64-bit)** microSD card and run `sudo ./deploy/setup-pi.sh --engine folia --profile vanilla-faithful`.
2. Plug in your **USB Black-Box Vault** and mount it at `/mnt/piscalemc-vault`.
3. Pick the newest capsule and verify checksums:
   ```bash
   CAPSULE="$(ls -d /mnt/piscalemc-vault/piscalemc-vault/capsule-* | tail -n 1)"
   (cd "$CAPSULE" && sha256sum -c SHA256SUMS.txt)
   ```
4. Restore player state & config:
   ```bash
   sudo cp -p "$CAPSULE"/{homes.json,player-locations.json,config.yml} /opt/piscalemc/plugins/PiScaleMC/
   ```
5. Restore your world delta (with exact Minecraft data version match):
   ```bash
   python3 tools/delta-prune/delta_prune.py restore \
     --archive "$CAPSULE/world-delta.tar.gz" \
     --target /opt/piscalemc/persistent/world \
     --expected-mc-version 4189
   sudo chown -R piscalemc:piscalemc /opt/piscalemc
   sudo systemctl start piscalemc.service
   ```
   *(Untouched terrain regenerates cleanly from your world seed as players explore!)*
