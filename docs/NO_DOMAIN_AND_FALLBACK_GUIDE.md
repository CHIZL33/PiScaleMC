# No Domain, Phone Players, or Can't Run `playit.gg` (Fallback Guide)

You do **not** need a paid domain or `playit.gg` Premium to play with friends on **PiScaleMC**. Use the decision tree below to pick the easiest free setup for your hardware and network.

```mermaid
flowchart TD
    Start["Want friends to join PiScaleMC"] --> Q1{"Can the host run playit.gg?"}
    Q1 -- "Yes" --> Q2{"Own a custom domain?"}
    Q2 -- "Yes" --> FreeSRV["Free SRV + CNAME workaround (docs/DOMAIN_SETUP.md)"]
    Q2 -- "No" --> FreePlayit["Share free *.gl.joinmc.link / DuckDNS"]
    Q1 -- "No (firewall / mobile / outage)" --> Q3{"Same Wi-Fi or Hotspot?"}
    Q3 -- "Yes" --> LAN["Direct LAN IP:25565 / :19132"]
    Q3 -- "No (over internet)" --> Q4{"Trusted friend group?"}
    Q4 -- "Yes" --> Tailscale["Free Tailscale mesh (100.x.y.z)"]
    Q4 -- "No (public friends)" --> Alt["Router Port Forward + DuckDNS, or zrok / Oracle Free VPS"]
```

---

## 1. No Domain, But `playit.gg` Works
- **Java Edition:** Share the free `*.gl.joinmc.link` address `playit.gg` assigns — no port number needed and zero cost.
- **Bedrock Edition (phones/tablets/consoles):** Share the assigned `*.gl.at.ply.gg` host and numeric UDP port.
- **Free custom name option:** Sign up for a free **DuckDNS** subdomain (`yourname.duckdns.org`) if you want a memorable name without buying a domain (works best with router port forwarding below; free DuckDNS does not offer arbitrary SRV records).

## 2. Friends Joining From Phones (iOS / Android) or Consoles
- **Phone players do NOT install `playit.gg`.** Only the **host** computer (PC, MacBook, Pi 5, or Linux box) runs the tunnel.
- Phone players simply open **Minecraft Bedrock → Play → Servers → Add Server** and enter:
  - **Server Address:** your `playit.gg` host, LAN IP, Tailscale IP, or `bedrock.example.com`
  - **Port:** the assigned UDP port (default `19132` for LAN/Tailscale/port-forward)
- **Can you host the server *on* an iPhone?** Not practically — iOS aggressively suspends background processes and restricts JIT/RAM. Keep the server on a PC, old laptop, or Pi at home and use your iPhone as the **PiScaleMC Phone Remote** controller instead.
- **Console players (Switch / Xbox / PlayStation):** Use a BedrockConnect DNS helper on the console if it hides the "Add Server" button — or see [BEDROCK_SIMPLE_JOIN_RESEARCH.md](BEDROCK_SIMPLE_JOIN_RESEARCH.md) for 1-tap Friends-tab joining (`MCXboxBroadcast`, alt Microsoft account required) and the $0 Oracle Always Free ARM VM blueprint.

## 3. Can't Run `playit.gg`? (Blocked Network, Mobile Host, or Outage)

### Option A: Tailscale (Best All-Around Fallback — Encrypted & Phone-Friendly)
Works on **Windows, macOS, Linux, Raspberry Pi, Android, and iOS**, bypasses ISP CGNAT, requires **zero port forwarding**, and keeps your PC's Wi-Fi on **Public** firewall mode.
1. Install free **Tailscale** on the host and on each friend's device (phones or PCs).
2. In your Tailscale admin console, use **Share** to share **only the host machine** with your friends' emails (they cannot see your other home devices).
3. Friends join directly using your host's private `100.x.y.z` Tailscale IP:
   - **Java Edition:** `100.x.y.z:25565`
   - **Bedrock Edition:** `100.x.y.z` (port `19132`)
4. Bonus: That same `100.x.y.z` IP gives you encrypted access to the **PiScaleMC Phone Remote** (`http://100.x.y.z:8787/`) from anywhere — even on cellular data.

### Option B: Same Wi-Fi or Mobile Hotspot (Zero Tunnel, Lowest Latency)
1. Open the **PiScaleMC Desktop App → Tunnel** tab to read your host's live local LAN IP (e.g., `192.168.1.50`).
2. Make sure the host and players are on the **same Wi-Fi** (not a Guest network, which blocks device-to-device traffic).
3. On Windows, allow TCP `25565` (Java) and UDP `19132` (Bedrock) on the **Private** firewall profile only.
4. Players join `<LAN-IP>:25565` (Java) or `<LAN-IP>` port `19132` (Bedrock).

### Option C: Router Port Forwarding + Free DuckDNS (Direct Public IP)
Best if your home ISP gives you a real public IPv4 (no CGNAT) and you want default ports with zero relay latency:
1. Give your server a static LAN IP via router DHCP reservation.
2. Forward **TCP `25565`** (Java) and **UDP `19132`** (Bedrock) to that LAN IP.
3. Point a free **DuckDNS** (`yourname.duckdns.org`) subdomain at your home IP using DuckDNS's 5-minute updater cron.
4. Keep `white-list=true` enabled in `server.properties` to block random internet scanners.

### Option D: Free Open-Source Tunnels (`zrok`, `SSH -R` / `FRP` on Oracle Free VM)
- **`zrok`:** Open-source zero-trust tunneling (supports TCP/UDP) if `playit.gg` is blocked or down.
- **Oracle Cloud Always Free ARM VM + Tailscale:** Run a tiny **Velocity + Geyser + Floodgate** proxy (or `ssh -R` / `FRP` tunnel) on a free static IPv4 VM connected to your home PiScaleMC host over Tailscale. Gives you clean default ports, hides your home IP, and requires zero `playit.gg`.

---

## Quick Comparison

| Fallback Method | Needs Domain? | Needs Router Access? | Works on Phones? | Best For |
| :--- | :---: | :---: | :---: | :--- |
| **Free `playit.gg`** | No | No | Yes (players only) | Easiest public friend server |
| **Free Custom SRV (`DOMAIN_SETUP.md`)** | Yes | No | Yes (`bedrock.` + port) | Clean `play.example.com` without Premium |
| **Tailscale** | No | No | Yes (iOS & Android) | Blocked networks, CGNAT, encrypted Phone Remote |
| **Same Wi-Fi / Hotspot** | No | No | Yes | Playing in the same house / LAN party |
| **DuckDNS + Port Forward** | Free | Yes | Yes | Lowest latency, default ports (no CGNAT) |
| **Oracle Free VM + Tailscale** | Optional | No | Yes | Always-on static IP, hides home IP |
