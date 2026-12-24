# Domain Setup Guide: `chez.games` / `play.chez.games`

This guide provides exact copy-paste DNS records, dynamic IP updater options, zero-port-forwarding alternatives, and GitHub Pages setup for connecting **Java Edition (`TCP 25565`)** and **Bedrock Edition via Geyser (`UDP 19132`)** players to your **PiScaleMC** Raspberry Pi 5 server using **`chez.games`**.

> **Important Cloudflare Warning (Gray Cloud Only!)**  
> Standard Cloudflare proxy mode (**orange cloud ☁️**) only proxies HTTP/HTTPS web traffic—it **breaks both Minecraft Java (`TCP 25565`) and Bedrock/Geyser (`UDP 19132`)**!  
> Every game record (`play`, `bedrock`, etc.) **MUST** be set to **DNS only (gray cloud)**.

---

## Option 1: Direct DNS + Router Port Forwarding (Fastest / Lowest Latency)

Best when your ISP gives you a public IPv4 address (no CGNAT) and you are comfortable forwarding two ports on your router to the Pi 5's static LAN IP.

### Router Port Forwarding Rules
| Service | Protocol | External Port | Internal Port | Target |
|---|---|---:|---:|---|
| **Java Edition** | `TCP` | `25565` | `25565` | Pi 5 LAN IP (e.g., `192.168.1.50`) |
| **Bedrock Edition (Geyser)** | `UDP` | `19132` | `19132` | Pi 5 LAN IP (e.g., `192.168.1.50`) |

### Copy-Paste DNS Records (Replace `YOUR.PUBLIC.IP.ADDRESS`)

| Type | Name / Host | Content / Target | Port | Priority | Weight | TTL | Proxy Status |
|---|---|---|---:|---:|---:|---|---|
| **A** | `play` | `YOUR.PUBLIC.IP.ADDRESS` | — | — | — | `Auto` (or `300`) | **DNS only (gray)** |
| **SRV** _(optional — Java non-default port only)_ | `_minecraft._tcp.play` | `play.chez.games` | `25565` | `0` | `5` | `Auto` (or `300`) | **DNS only (gray)** |

> **Bedrock note:** Bedrock Edition **does not use `_minecraft._tcp` SRV records**. Bedrock players enter:
> - **Server Address:** `play.chez.games`
> - **Port:** `19132`
>
> Java Edition players enter:
> - **Server Address:** `play.chez.games` (port `25565` is default; SRV is only required if you use a custom external port like `25570`).

### Quick DNS Verification (From Any PC)
```bash
# Check A record
nslookup play.chez.games

# Check optional Java SRV record
nslookup -type=SRV _minecraft._tcp.play.chez.games
```

---

## Option 2: Dynamic DNS Auto-Updater (For Home ISPs With Changing IPs)

Most residential connections rotate your public IPv4 occasionally. Update `play.chez.games` automatically from the Pi 5.

### Method A: `ddclient` (Simple Debian/Raspberry Pi OS Package)
```bash
sudo apt update && sudo apt install -y ddclient
```
Example `/etc/ddclient.conf` for Cloudflare:
```ini
daemon=300
syslog=yes
ssl=yes
use=web, web=https://checkip.amazonaws.com/

protocol=cloudflare,\
zone=chez.games,\
ttl=1,\
login=token,\
password=YOUR_CLOUDFLARE_API_TOKEN \
play.chez.games
```
```bash
sudo chmod 600 /etc/ddclient.conf
sudo systemctl enable --now ddclient
```
Create a **scoped Cloudflare API token** with only **Zone → DNS → Edit** permission for `chez.games`.

### Method B: Lightweight Cloudflare API Cron Script (Zero Extra Daemons)
Save as `/usr/local/bin/update-cf-dns.sh` (`chmod 700`):
```bash
#!/usr/bin/env bash
set -euo pipefail

CF_TOKEN="YOUR_CLOUDFLARE_API_TOKEN"
ZONE_ID="YOUR_CLOUDFLARE_ZONE_ID"
RECORD_NAME="play.chez.games"

PUBLIC_IP="$(curl -fsS https://checkip.amazonaws.com/ | tr -d '[:space:]')"
RECORD_ID="$(curl -fsS -H "Authorization: Bearer ${CF_TOKEN}" \
  "https://api.cloudflare.com/client/v4/zones/${ZONE_ID}/dns_records?type=A&name=${RECORD_NAME}" \
  | jq -r '.result[0].id')"

curl -fsS -X PUT \
  -H "Authorization: Bearer ${CF_TOKEN}" \
  -H "Content-Type: application/json" \
  "https://api.cloudflare.com/client/v4/zones/${ZONE_ID}/dns_records/${RECORD_ID}" \
  --data "{\"type\":\"A\",\"name\":\"${RECORD_NAME}\",\"content\":\"${PUBLIC_IP}\",\"ttl\":300,\"proxied\":false}" \
  | jq -r '.success'
```
Run every 10 minutes via crontab (`crontab -e`):
```cron
*/10 * * * * /usr/local/bin/update-cf-dns.sh >/dev/null 2>&1
```

---

## Option 3: Zero Port-Forwarding & Home IP Hiding (Best Privacy / CGNAT)

If your ISP uses **CGNAT**, you cannot port-forward at home, or you don't want to expose your residential IP publicly:

### Option 3A: `playit.gg` (Easiest TCP + UDP Tunnel)
1. Install the `playit` agent on your Raspberry Pi 5 (ARM64 supported).
2. Create two tunnels inside `playit.gg`:
   - **Minecraft Java (`TCP`):** local `127.0.0.1:25565`
   - **Minecraft Bedrock (`UDP`):** local `127.0.0.1:19132`
3. Bind your custom domain `play.chez.games` (via `playit.gg` custom domain / CNAME or SRV instructions provided in your tunnel dashboard).
4. **Pros:** Zero router changes, works behind CGNAT, hides your home IP.  
   **Cons:** Adds slight relay latency compared to direct routing.

### Option 3B: Tailscale + Cheap VPS running Velocity + Geyser (Pro / 50+ Player Setup)
```mermaid
flowchart LR
    Players["Java (TCP 25565) & Bedrock (UDP 19132)"] --> VPS["Public VPS (play.chez.games): Velocity + Geyser + Floodgate"]
    VPS -- "Encrypted Tailscale WireGuard Tunnel" --> Pi5["Home Pi 5 16GB: Folia + PiScaleMC"]
```
1. Rent a small public VPS near your players (with a static public IPv4 and good DDoS protection).
2. Point `play.chez.games` (`A` record, **DNS only / gray cloud**) to the **VPS IP**.
3. Run **Velocity + Geyser-Velocity + Floodgate-Velocity** on the VPS — this *also* offloads Bedrock packet translation CPU and native memory from the Pi 5!
4. Join both the VPS and your Pi 5 to a private **Tailscale** tailnet, and point Velocity's backend server config to the Pi 5's private `100.x.y.z` Tailscale IP.
5. **Pros:** Hides home IP, bypasses CGNAT, protects Pi 5 from direct internet traffic, and frees up Pi 5 CPU cores for Folia ticking.

---

## Option 4: GitHub Pages for Project Docs & Benchmarks (`docs.chez.games` or `chez.games`)

Host static documentation, changelog, or exported benchmark reports directly from your GitHub repository.

### Copy-Paste DNS Records for GitHub Pages

**For subdomain `docs.chez.games` (Recommended — keeps root `chez.games` flexible):**

| Type | Name / Host | Content / Target | TTL | Proxy Status |
|---|---|---|---|---|
| **CNAME** | `docs` | `<your-github-username>.github.io` | `Auto` | **DNS only (gray)** |

**Or for apex domain `chez.games`:**

| Type | Name / Host | Content / Target | Proxy Status |
|---|---|---|---|
| **A** | `@` | `185.199.108.153` | **DNS only (gray)** |
| **A** | `@` | `185.199.109.153` | **DNS only (gray)** |
| **A** | `@` | `185.199.110.153` | **DNS only (gray)** |
| **A** | `@` | `185.199.111.153` | **DNS only (gray)** |

Then in GitHub: **Repo → Settings → Pages → Custom domain** → enter `docs.chez.games` (or `chez.games`), wait for DNS verification, and enable **Enforce HTTPS**.

---

## Quick Checklist Before Inviting Friends

- [ ] `play.chez.games` resolves to the intended IP (`nslookup play.chez.games`) and is **DNS only (gray cloud)**.
- [ ] Java Edition joins on `play.chez.games` (`TCP 25565`).
- [ ] Bedrock Edition joins on `play.chez.games` port `19132` (`UDP 19132`).
- [ ] `white-list` / `online-mode` configured appropriately in `server.properties` (and Floodgate enabled for Bedrock auth).
- [ ] If using dynamic DNS, `ddclient` or cron updater ran successfully once.
