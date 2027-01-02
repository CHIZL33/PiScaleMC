# Domain Setup Guide: `example.com` / `play.example.com`

This guide provides exact copy-paste DNS records, dynamic IP updater options, zero-port-forwarding alternatives, and GitHub Pages setup for connecting **Java Edition (`TCP 25565`)** and **Bedrock Edition via Geyser (`UDP 19132`)** players to your **PiScaleMC** server using your own domain (shown here as **`example.com`** / **`play.example.com`**).

> **Important Cloudflare Warning (Gray Cloud Only!)**  
> Standard Cloudflare proxy mode (**orange cloud ☁️**) only proxies HTTP/HTTPS web traffic—it **breaks both Minecraft Java (`TCP 25565`) and Bedrock/Geyser (`UDP 19132`)**!  
> Every game record (`play`, `bedrock`, etc.) **MUST** be set to **DNS only (gray cloud)**.

---

## Option 1: Direct DNS + Router Port Forwarding (Fastest / Lowest Latency)

Best when your ISP gives you a public IPv4 address (no CGNAT) and you are comfortable forwarding two ports on your router to your server's static LAN IP.

### Router Port Forwarding Rules
| Service | Protocol | External Port | Internal Port | Target |
|---|---|---:|---:|---|
| **Java Edition** | `TCP` | `25565` | `25565` | Server LAN IP (e.g., `192.168.1.50`) |
| **Bedrock Edition (Geyser)** | `UDP` | `19132` | `19132` | Server LAN IP (e.g., `192.168.1.50`) |

### Copy-Paste DNS Records (Replace `YOUR.PUBLIC.IP.ADDRESS`)

| Type | Name / Host | Content / Target | Port | Priority | Weight | TTL | Proxy Status |
|---|---|---|---:|---:|---:|---|---|
| **A** | `play` | `YOUR.PUBLIC.IP.ADDRESS` | — | — | — | `Auto` (or `300`) | **DNS only (gray)** |
| **SRV** _(optional — Java non-default port only)_ | `_minecraft._tcp.play` | `play.example.com` | `25565` | `0` | `5` | `Auto` (or `300`) | **DNS only (gray)** |

> **Bedrock note:** Bedrock Edition **does not use `_minecraft._tcp` SRV records**. Bedrock players enter:
> - **Server Address:** `play.example.com`
> - **Port:** `19132`
>
> Java Edition players enter:
> - **Server Address:** `play.example.com` (port `25565` is default; SRV is only required if you use a custom external port like `25570`).

### Quick DNS Verification (From Any PC)
```bash
# Check A record
nslookup play.example.com

# Check optional Java SRV record
nslookup -type=SRV _minecraft._tcp.play.example.com
```

---

## Option 2: Dynamic DNS Auto-Updater (For Home ISPs With Changing IPs)

Most residential connections rotate your public IPv4 occasionally. Update `play.example.com` automatically from your server.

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
zone=example.com,\
ttl=1,\
login=token,\
password=YOUR_CLOUDFLARE_API_TOKEN \
play.example.com
```
```bash
sudo chmod 600 /etc/ddclient.conf
sudo systemctl enable --now ddclient
```
Create a **scoped Cloudflare API token** with only **Zone → DNS → Edit** permission for `example.com`.

### Method B: Lightweight Cloudflare API Cron Script (Zero Extra Daemons)
Save as `/usr/local/bin/update-cf-dns.sh` (`chmod 700`):
```bash
#!/usr/bin/env bash
set -euo pipefail

CF_TOKEN="YOUR_CLOUDFLARE_API_TOKEN"
ZONE_ID="YOUR_CLOUDFLARE_ZONE_ID"
RECORD_NAME="play.example.com"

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
1. Install the `playit` agent on your server (ARM64 & x86_64 supported; use `--install-playit` in `deploy/setup-pi.sh`).
2. Create two tunnels inside `playit.gg`:
   - **Minecraft Java (`TCP`):** local `127.0.0.1:25565`
   - **Minecraft Bedrock (`UDP`):** local `127.0.0.1:19132`
3. Bind your custom domain `play.example.com` (via `playit.gg` custom domain / CNAME or SRV instructions provided in your tunnel dashboard).
4. **Pros:** Zero router changes, works behind CGNAT, hides your home IP.  
   **Cons:** Adds slight relay latency compared to direct routing.

#### Option 3A-Free: Custom Domain on Free `playit.gg` (No Premium Required)

You can connect your own domain (**`play.example.com`**) to a **free** `playit.gg` tunnel using standard DNS records at Name.com, Cloudflare, or any registrar — no `playit.gg` Premium subscription needed.

> **Critical RFC 2782 Warning (Unwrap `*.gl.joinmc.link` First!):**  
> Never point your SRV record directly at a `*.gl.joinmc.link` wrapper hostname. RFC 2782 requires an SRV target to resolve to an **A/AAAA** record, never another SRV record. First unwrap it with:
> ```bash
> nslookup -type=SRV _minecraft._tcp.<your-tunnel>.gl.joinmc.link
> ```
> (or use `launcher/domain_dns.py` / the Desktop App's **Tunnel → Custom Domain** generator, which unwraps it automatically). Copy the real underlying target hostname (for example `12345.gl.at.ply.gg`) and allocated port.

##### Name.com Copy-Paste Records (`example.com` / `play.example.com`)

| Type | Host | Priority | Answer | TTL |
|---|---|---:|---|---:|
| **SRV** _(Java)_ | `_minecraft._tcp.play` | `0` | `5 <RESOLVED_PORT> <RESOLVED_HOST>` | `300` |
| **CNAME** _(Bedrock, optional)_ | `bedrock` | — | `<BEDROCK_ALLOCATION_HOST>` | `300` |

> **Name.com syntax & double-domain traps:**  
> - Put Priority (`0`) in its **own** Priority field — do **NOT** include `0` inside the Answer box. Answer is strictly `<weight> <port> <target>`.  
> - Enter Host as **`_minecraft._tcp.play`** (NOT `_minecraft._tcp.play.example.com`, or Name.com appends `.example.com` twice).  
> - If you tested before creating the record, wait out any negative `NXDOMAIN` DNS cache before re-checking (keep TTL at `300`).

##### Cloudflare Copy-Paste Records (DNS Only / Gray Cloud!)

| Type | Name | Content / Fields | TTL | Proxy Status |
|---|---|---|---|---|
| **SRV** _(Java)_ | `_minecraft._tcp.play` | Service `_minecraft`, Proto `_tcp`, Priority `0`, Weight `5`, Port `<RESOLVED_PORT>`, Target `<RESOLVED_HOST>` | `300` | **DNS only (gray)** |
| **CNAME** _(Bedrock, optional)_ | `bedrock` | `<BEDROCK_ALLOCATION_HOST>` | `300` | **DNS only (gray)** |

##### Bedrock Separate Subdomain & Port Note (RFC 1034)
- DNS forbids placing a **CNAME** and another record (like **SRV**) on the exact same hostname. That is why Bedrock uses **`bedrock.example.com`** instead of `play.example.com`.
- Bedrock Edition ignores `_minecraft._tcp` SRV records, so Bedrock players enter **Address:** `bedrock.example.com` and **Port:** `<BEDROCK_PORT>` (e.g. `19132` or the allocated UDP port shown by `playit.gg`).
- Java Edition players simply enter **`play.example.com`** (no port needed).
- Free `playit.gg` tunnels may rotate host/port if recreated; keep TTL at `300` and re-verify with `nslookup -type=SRV _minecraft._tcp.play.example.com`.

### Option 3B: Tailscale + Cheap VPS running Velocity + Geyser (Pro / 50+ Player Setup)
```mermaid
flowchart LR
    Players["Java (TCP 25565) & Bedrock (UDP 19132)"] --> VPS["Public VPS (play.example.com): Velocity + Geyser + Floodgate"]
    VPS -- "Encrypted Tailscale WireGuard Tunnel" --> Server["Home Pi 5 / PC: Folia + PiScaleMC"]
```
1. Rent a small public VPS near your players (with a static public IPv4 and good DDoS protection).
2. Point `play.example.com` (`A` record, **DNS only / gray cloud**) to the **VPS IP**.
3. Run **Velocity + Geyser-Velocity + Floodgate-Velocity** on the VPS — this *also* offloads Bedrock packet translation CPU and native memory from your home server!
4. Join both the VPS and your home server to a private **Tailscale** tailnet, and point Velocity's backend server config to your server's private `100.x.y.z` Tailscale IP.
5. **Pros:** Hides home IP, bypasses CGNAT, protects your home box from direct internet traffic, and frees up CPU cores for Folia ticking.

---

## Option 4: GitHub Pages for Project Docs & Benchmarks (`docs.example.com` or `example.com`)

Host static documentation, changelog, or exported benchmark reports directly from your GitHub repository.

### Copy-Paste DNS Records for GitHub Pages

**For subdomain `docs.example.com` (Recommended — keeps root `example.com` flexible):**

| Type | Name / Host | Content / Target | TTL | Proxy Status |
|---|---|---|---|---|
| **CNAME** | `docs` | `<your-github-username>.github.io` | `Auto` | **DNS only (gray)** |

**Or for apex domain `example.com`:**

| Type | Name / Host | Content / Target | Proxy Status |
|---|---|---|---|
| **A** | `@` | `185.199.108.153` | **DNS only (gray)** |
| **A** | `@` | `185.199.109.153` | **DNS only (gray)** |
| **A** | `@` | `185.199.110.153` | **DNS only (gray)** |
| **A** | `@` | `185.199.111.153` | **DNS only (gray)** |

Then in GitHub: **Repo → Settings → Pages → Custom domain** → enter `docs.example.com` (or `example.com`), wait for DNS verification, and enable **Enforce HTTPS**.

---

## Quick Checklist Before Inviting Friends

- [ ] Port-forwarding from home? Read [HOME_IP_SAFETY_GUIDE.md](HOME_IP_SAFETY_GUIDE.md) first (honest DDoS/privacy limits, 7-point hardening checklist, and Tailscale zero-open-port alternative).
- [ ] No domain, on a phone, or can't run `playit.gg`? See [NO_DOMAIN_AND_FALLBACK_GUIDE.md](NO_DOMAIN_AND_FALLBACK_GUIDE.md) for Tailscale, LAN/hotspot, DuckDNS, and Oracle Free VM fallbacks.
- [ ] `play.example.com` resolves to the intended IP (`nslookup play.example.com`) and is **DNS only (gray cloud)**.
- [ ] Java Edition joins on `play.example.com` (`TCP 25565`, or via `_minecraft._tcp.play` SRV on free `playit.gg`).
- [ ] Bedrock Edition joins on `play.example.com` port `19132` (direct DNS) — OR on **`bedrock.example.com` port `<BEDROCK_PORT>`** (free `playit.gg`, since Bedrock ignores SRV records).
- [ ] `white-list` / `online-mode` configured appropriately in `server.properties` (and Floodgate enabled for Bedrock auth).
- [ ] If using dynamic DNS, `ddclient` or cron updater ran successfully once.
