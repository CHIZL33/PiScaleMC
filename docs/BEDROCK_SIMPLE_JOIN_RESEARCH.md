# Bedrock "Simple Join" Research: How Big Networks Skip Port Numbers (and $0 Blueprints)

On **Java Edition**, a plain DNS `SRV` record (`_minecraft._tcp.play.example.com`) lets you point a friendly domain at *any* hidden port.  
On **Bedrock Edition** (iOS, Android, Windows, Xbox, PlayStation, Switch), **`_minecraft._tcp` SRV records are completely ignored.**

This document explains how large Bedrock networks still offer a simple `play.example.com` (default port `19132`) or **1-tap Friends-tab** join — and gives you **three honest $0 blueprints** for normal home servers running **PiScaleMC**.

---

## 1. Dedicated Public IPv4 on `UDP 19132` (Anycast / Edge Proxy)

Large networks (The Hive, CubeCraft, Lifeboat, and major GeyserMC communities) own or rent **dedicated public IPv4 addresses** bound directly to **`UDP 19132`**:

- Players enter **`play.example.com`** and leave the port on its default **`19132`**.
- DNS simply serves a standard **`A` record** (`play.example.com -> <dedicated IPv4>`).
- For DDoS mitigation and global low latency, major networks front those IPs with **Anycast / game-aware edge proxies** (such as OVH Game, Cloudflare Spectrum, TCPShield, or AWS Global Accelerator) that filter UDP floods before traffic reaches origin servers.

**Why this works:** When a single network owns the IPv4 address, nothing else competes for `UDP 19132` on that IP.

---

## 2. Multi-Tenant SNI-Style Bedrock Hostname Routing (`ServerAddress`)

How can a shared hosting proxy put *multiple* domains (`alpha.example.com`, `beta.example.com`) on the **same IP** and default **`UDP 19132`**?

- Just like TLS SNI lets HTTPS proxies inspect a hostname inside the handshake, a **Layer-7 Bedrock proxy** (**WaterdogPE**, **Geyser-Velocity**, or **Dragonfly**-based proxies) terminates RakNet/Bedrock transport, decodes the client's initial **`LoginPacket`**, and reads the JWT **`ServerAddress`** field (the domain string the player typed into Minecraft's UI).
- The proxy matches `ServerAddress` against **virtual host / forced-host** rules and routes the player to the right backend server.

### Why Free `playit.gg` Shared UDP IPs Cannot Do Default Port `19132`
- Raw UDP forwarding relays packets blindly without terminating RakNet or parsing Bedrock's **`LoginPacket.ServerAddress`**.
- Because the shared relay IP can only forward a given `(IP, port)` tuple to one tunnel, free shared UDP tunnels allocate a **non-default numeric port** (e.g., `example.gl.at.ply.gg:41234`).
- **Bottom line:** No DNS trick (`SRV`, `CNAME`, etc.) can hide a non-default port on Bedrock behind a raw UDP relay. Either use a **dedicated IPv4 on `UDP 19132`**, an **L7 Bedrock proxy**, or a **1-tap Friends-tab broadcaster** (below).

*(Modern Bedrock builds are also migrating parts of signaling/transport toward NetherNet/WebRTC over TCP/UDP, so keep firewall/proxy docs current for your Geyser version.)*

---

## 3. Zero-Typing 1-Tap Friends-Tab Join (`MCXboxBroadcast`)

**`MCXboxBroadcast`** (available as a **Geyser extension** or standalone JAR) advertises your server as a live **Xbox Live joinable game session** on a friend's list:

- **Works on ALL Bedrock devices** — including **Xbox, PlayStation, Nintendo Switch, iOS, and Android** — even consoles that hide the *"Add Server"* button!
- Players simply add the broadcast account as a friend once, then tap **Join Game** under **Play → Friends** — **zero IP typing and zero port typing**, even if the server sits behind a random free `playit.gg` UDP port!

### Mandatory Warnings & Tradeoffs
- **Use a dedicated alt Microsoft account ONLY.** Never link your main personal Xbox/Microsoft account (no purchases, no personal friends, separate password).
- **Auth tokens expire periodically.** Microsoft OAuth refresh tokens stored in `cache.json` (under `plugins/Geyser-Spigot/extensions/mcxboxbroadcast/` or standalone directory) can expire or invalidate after password/security changes. When the session silently vanishes from the Friends tab, stop the server, delete `cache.json`, restart, and re-link via `microsoft.com/link`.
- **Xbox Live friend limit:** Accounts cap out at **2,000 friends**.
- **Unofficial broadcast flow:** Because this uses an unofficial Xbox presence/session flow, Microsoft can rate-limit or change behavior at any time.

---

## 4. The $0 "Mini Big-Company" Blueprints

### Option A: Fastest ($0) — Home Router Port-Forward + Plain `A` Record
Best only for **trusted small friend groups** when your ISP provides a non-CGNAT public IPv4.

1. Reserve a static LAN IP for your host PC/Pi in your router DHCP settings.
2. Forward **`TCP 25565`** (Java) and **`UDP 19132`** (Bedrock) to that LAN IP.
3. Add a DNS-only **`A` record**: `play.example.com -> <YOUR_PUBLIC_IP>`.
4. On Windows, allow **`TCP 25565`** and **`UDP 19132`** on the **Private** firewall profile for your Java binary (note: a portable `local-server/.jre21/bin/java.exe` counts as a new executable to Windows Firewall!).
5. Keep **`white-list=true`** in `server.properties` and **`auth-type: floodgate`** in `plugins/Geyser-Spigot/config.yml`.

> **Privacy Warning (Read Before Doing This!):**  
> Putting your residential public IP into a **public DNS `A` record** exposes your home ISP connection to scanners, grief bots, and DDoS traffic. **Only share with trusted friends** and follow the full 7-point checklist in [HOME_IP_SAFETY_GUIDE.md](HOME_IP_SAFETY_GUIDE.md) — for public communities, use **Option B** or a relay instead.

---

### Option B: Hides Home IP ($0 Forever) — Oracle Cloud Always Free ARM VM + Tailscale
This is the exact **mini enterprise edge architecture** using **$0/month** infrastructure:

```mermaid
flowchart LR
    Java["Java Players (play.example.com:25565 TCP)"] --> Edge
    Bedrock["Bedrock Players (play.example.com:19132 UDP)"] --> Edge
    subgraph Edge["Oracle Cloud Always Free A1.Flex (Static Public IPv4)"]
        Vel["Velocity + Geyser-Velocity + Floodgate"]
    end
    Vel -- "Encrypted Tailscale Tunnel (100.x.y.z)" --> Home["Home PC / Pi 5: Paper or Folia + PiScaleMC"]
```

1. Provision an **Oracle Cloud Always Free `VM.Standard.A1.Flex`** ARM64 instance (up to 4 OCPUs / 24 GB RAM shared across Always Free quota) and attach a **Reserved (static) Public IPv4**.
2. Open **`TCP 25565`** and **`UDP 19132`** in **both** the OCI VCN **Security List** *and* the VM OS firewall (`ufw` or `firewall-cmd`).
3. Install **Tailscale** on both the Oracle VM and your home PiScaleMC host so the backend stays completely private (zero home router port forwarding!).
4. Run **Velocity + Geyser-Velocity + Floodgate** on the Oracle VM pointing to your home server's `100.x.y.z` Tailscale IP.
5. Point a plain DNS-only **`A` record** (`play.example.com -> <Oracle Static IPv4>`) — both Java and Bedrock players join **`play.example.com`** on default ports, and your home IP stays completely hidden!

> **Honest Oracle Free Tier Caveats:**
> - Free `A1.Flex` capacity in popular regions can be **out of stock for days or weeks** while trying to provision.
> - Oracle **reclaims idle Always Free ARM instances** (sustained low CPU/network/RAM utilization under ~20% over 7 days). Keep automated external backups (`delta_prune.py pack` / USB vault) — Always Free has no SLA.

---

### Option C: Zero IP/Port Typing on Phones & Consoles ($0, Hides Home IP)
- Keep **free `playit.gg`** (or **Option B**) running for transport.
- Set **`auth-type: floodgate`** in `plugins/Geyser-Spigot/config.yml` (so Bedrock players do **not** need a Java Edition account; keep `plugins/floodgate/key.pem` private and gitignored!).
- Add **`MCXboxBroadcast`** using a **dedicated alt Microsoft account** so Xbox, PlayStation, Switch, iOS, and Android players join in **1 tap from the Friends tab** without typing any IP or port.

---

## Quick Decision Matrix

| Approach | Cost | Default `19132`? | Hides Home IP? | Consoles (Xbox/PS/Switch)? | Main Caveat |
| :--- | :---: | :---: | :---: | :---: | :--- |
| **Home Port-Forward + `A` record** | $0 | Yes | **No** | Needs BedrockConnect | Exposes residential IP; fails behind CGNAT |
| **Oracle Free `A1.Flex` + Tailscale** | $0 | **Yes** | **Yes** | Needs BedrockConnect | Capacity waits; idle reclamation policy |
| **Free `playit.gg` + `bedrock.` CNAME** | $0 | No (custom port) | **Yes** | Needs BedrockConnect | Players must type assigned UDP port |
| **`Geyser` + `MCXboxBroadcast`** | $0 | N/A (1-tap Friends) | **Yes** (w/ relay) | **Yes (native 1-tap!)** | Needs alt MS account; periodic token refresh |
| **Anycast Edge (OVH/Spectrum/etc.)** | Paid | **Yes** | **Yes** | Needs BedrockConnect | Monthly hosting cost |

---

## Local Verification Checklist (Geyser + Portable JRE 21)

1. Keep portable `.jre21/` and Floodgate `key.pem` strictly inside gitignored `local-server/` — **never commit binaries or secrets**.
2. Verify `local-server/plugins/Geyser-Spigot/config.yml` has **`auth-type: floodgate`** (default `online` forces Bedrock players to own Java Edition!).
3. On Windows, allow **`TCP 25565`** and **`UDP 19132`** on the **Private** firewall profile when testing over LAN or port forwarding.
4. For free custom-domain DNS setup on Java + Bedrock, see [docs/DOMAIN_SETUP.md](DOMAIN_SETUP.md).
