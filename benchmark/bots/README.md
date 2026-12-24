# PiScaleMC Mineflayer Load-Test Bots

Lightweight Node.js runner (`load_bots.js`) to generate realistic **1–60 Java bot** load against a PiScaleMC test server (Paper or Folia).

> **Important:** Run bots from a **separate PC/laptop on the same LAN** (never on the Raspberry Pi 5 itself) so bot CPU/RAM never contaminates server metrics. Only use `online-mode=false` on an isolated LAN test server.

## Setup

```bash
cd benchmark/bots
npm install
```

## Usage Examples

Validate arguments without connecting:
```bash
node load_bots.js --count 30 --mode explore --dry-run
```

10-bot SMP baseline for 2 minutes:
```bash
node load_bots.js --host 127.0.0.1 --port 25565 --count 10 --mode smp --duration-sec 120 --out ../results/bots_10_smp.json
```

30-bot exploration stress test (forces chunk sends/loads):
```bash
node load_bots.js --host 192.168.1.50 --port 25565 --count 30 --mode explore --ramp-ms 400 --duration-sec 180 --out ../results/bots_30_explore.json
```

50-bot peak test:
```bash
node load_bots.js --host 192.168.1.50 --port 25565 --count 50 --mode smp --ramp-ms 300 --duration-sec 300 --out ../results/bots_50_peak.json
```

## Output Metrics
Writes a JSON summary with:
- `peak_online`, `spawned_total`, `disconnects`, `errors`
- `chunks_loaded` (total `chunkColumnLoad` events across all bots)
- `latency_ms` (`samples`, `avg`, `p50`, `p95`, `max`)
