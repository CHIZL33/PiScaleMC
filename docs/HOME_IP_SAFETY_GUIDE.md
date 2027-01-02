# Home-IP Safety Guide (Radically Honest Threat Model)

If you port-forward a Minecraft server from your home PC or Raspberry Pi (`TCP 25565` / `UDP 19132`) and point a domain like `play.example.com` straight at your residential IPv4, **there is no magic setting that makes a direct public home IP "un-DDoSable" or invisible.**

This guide separates **what hardening actually protects** from **the hard physical limits of networking** — so you can make an informed choice.

---

## 1. Honest Threat Model: What Hardening Can (and Cannot) Stop

| Threat | Prevented by Hardening? | Why |
| :--- | :---: | :--- |
| **Uninvited grief bots / world-scanning crawlers** (e.g., Copenheimer-style scanners) | **YES** | `white-list=true` + `enforce-whitelist=true` + `online-mode=true` slam the door shut on random join attempts. |
| **Online player-name scraping & plugin fingerprinting** | **YES** | `hide-online-players=true`, `enable-query=false`, and `enable-rcon=false` stop status-ping leaks. |
| **PC / OS / remote-admin compromise** | **YES** | Forwarding *only* `TCP 25565` & `UDP 19132` keeps your Phone Remote (`8787`), RDP (`3389`), and SMB (`445`) unreachable from the internet. |
| **Random scanners waking a sleeping server** | **YES** | `sleep_proxy.py --wake-allowlist` ignores unauthorized Java login attempts without booting the JVM. |
| **Volumetric ISP-pipe DDoS flood** | **NO** | A flood fills your **ISP's inbound pipe** *before* packets ever reach your router or Windows Firewall. No home firewall can stop that. |
| **City / ISP geolocation if your IP leaks** | **NO** | Every public IPv4 belongs to an ISP ASN with approximate city-level lookup. A plain DNS `A` record makes that IP trivial to read. |

> **Bottom line:** Hardening protects your **PC and Minecraft world**. It does **not** hide your home IP or absorb volumetric DDoS traffic.

---

## 2. The 7-Point Home-IP Hardening Checklist

Run `audit_server_security()` (built into `launcher/manage_server.py`) to verify the first 6 `server.properties` keys automatically:

1. **Lock down player access:**
   ```properties
   online-mode=true
   white-list=true
   enforce-whitelist=true
   ```
   Prevents cracked/spoofed logins, blocks uninvited bots immediately, and kicks removed players on reload.
2. **Disable discovery & remote admin ports:**
   ```properties
   hide-online-players=true
   enable-query=false
   enable-rcon=false
   ```
   Hides who is online from random server-list pings and prevents exposing an RCON admin surface.
3. **Forward ONLY game ports — NEVER anything else:**
   - **Allow on router:** `TCP 25565` (Java) and `UDP 19132` (Bedrock/Geyser).
   - **NEVER** put your PC in the router's **DMZ**.
   - **NEVER** forward Phone Remote (`8787`), Windows RDP (`3389`), SMB (`445`), or SSH (`22` to the public internet without hardening).
4. **Keep Phone Remote (`8787`) private:**
   Access the PIN-protected Phone Remote **only** over your home Wi-Fi or **Tailscale** (`100.x.y.z`).
5. **Gate idle wake-ups (`sleep_proxy.py --wake-allowlist`):**
   If using Sleep-on-Empty hibernation, pass `--wake-allowlist Alice,Bob` so port scanners cannot repeatedly wake your server on Java TCP. *(Remember: Bedrock UDP `0x05` has no username, so avoid exposing raw UDP wake to untrusted strangers if abuse is a concern.)*
6. **Use a non-obvious subdomain (defense-in-depth only):**
   Something like `mc-friends-8f2a.example.com` cuts down blind dictionary scans — **but it is NOT real secrecy.** Once anyone types it into a client or shares it, it can be resolved in one command.
7. **Know your ISP's IP-rotation recovery steps:**
   If a residential IP ever leaks or gets targeted, most home ISPs issue a new dynamic IPv4 after power-cycling the modem/ONT for several minutes (or releasing/renewing the WAN DHCP lease, or calling ISP support). Verify your new IP and update your DNS `A` record.

---

## 3. Common Myths (Busted)

- **Myth: *"Cloudflare Orange Cloud hides and DDoS-protects my Minecraft server."***  
  **False.** Standard free Cloudflare proxying (orange cloud) handles **HTTP/HTTPS web traffic only**. Turning it on breaks both Java (`TCP 25565`) and Bedrock (`UDP 19132`). Minecraft game records must stay **DNS only (gray cloud)**.
- **Myth: *"My router firewall or Windows Firewall stops DDoS attacks."***  
  **False.** Firewalls drop packets *after* they consume your ISP's download bandwidth. If an attacker sends more Mbps than your home plan supports, your internet drops even when every packet is blocked.
- **Myth: *"A regular consumer VPN makes home hosting effortless and safe."***  
  **Mostly false.** Most consumer VPNs do not provide static inbound port-forwarding for both `TCP 25565` and `UDP 19132`, add jitter, and frequently break Bedrock UDP connections.

---

## 4. The True "Home-Hosted, Zero Open Ports" Alternative: Tailscale

If you want to host **100% on your home PC or Pi 5** with **zero cloud VM**, **zero `playit.gg`**, **default ports (`25565` / `19132`)**, and **your home IP 100% invisible** even if leaked:

1. Install free **Tailscale** on your host and on each invited friend's PC or phone (iOS / Android).
2. In Tailscale admin, use **Share** to grant friends access **only** to your Minecraft host machine.
3. Friends connect directly to your host's private `100.x.y.z` Tailscale IP (`25565` Java / `19132` Bedrock).
4. **Result:** **Zero** router ports forwarded, **zero** exposure to internet scanners, **encrypted WireGuard transport**, and your residential IP stays completely hidden.

*(Want public players without installing Tailscale? See [docs/BEDROCK_SIMPLE_JOIN_RESEARCH.md](BEDROCK_SIMPLE_JOIN_RESEARCH.md) for the **$0 Oracle Cloud Always Free ARM VM + Tailscale** proxy blueprint or `playit.gg`.)*
