# PiScaleMC Benchmark Suite

Zero-external-dependency Python 3 harness to measure and compare **stock** vs **`vanilla-faithful`** vs **`extreme`** on a **Vilros Raspberry Pi 5 16GB Starter Kit** (4x Cortex-A76 @ 2.4GHz, 16GB LPDDR4X, microSD storage).

## Quick Start (Simulation Mode — Any Machine)

Before deploying to the Pi 5, you can run the deterministic simulation suite locally:

```bash
python3 benchmark/run_bench.py --simulate --all-profiles --scenario all --out-dir benchmark/results
python3 benchmark/analyze_results.py benchmark/results --output benchmark/report.md
```

Run unit tests:

```bash
python3 -m unittest discover -s benchmark -p "test_*.py" -v
```

## Running Real 25–50 Player Load Tests on the Pi 5

### 1. Prepare the Pi 5
1. Deploy with `sudo ./deploy/setup-pi.sh --engine folia --profile vanilla-faithful`.
2. Pre-generate your test world with **Chunky** so you separate chunk-generation spikes from steady-state SMP load:
   ```
   chunky radius 1500
   chunky start
   ```
3. Enable `spark` profiling during each run:
   ```
   /spark profiler start --timeout 300
   ```
4. Capture microSD I/O & CPU temperature in a separate SSH terminal:
   ```bash
   iostat -dxm 5 > /tmp/iostat.log &
   while true; do cat /sys/class/thermal/thermal_zone0/temp; sleep 5; done > /tmp/temp.log &
   ```

### 2. Generate Realistic Player Load (Do NOT run bots on the Pi!)
Run bots from a **separate PC/laptop on the same LAN** so bot CPU/RAM never contaminates server metrics:

- **Java bots (Mineflayer, Node.js):** Spawn 10, 30, or 50 bots with staggered joins (`250ms`–`500ms` apart) to simulate walking, jumping, exploring across chunk borders, and opening containers. Set `online-mode=false` *only* on an isolated LAN test server with firewalling.
- **Bedrock crossplay load:** Connect real Bedrock clients (or test harnesses) via Geyser on UDP port `19132` to verify Floodgate auth, RakNet CPU usage, and item/block translation overhead.

### 3. Ingest Live PiScaleMC Telemetry
Copy `plugins/PiScaleMC/telemetry.json` (and optionally `logs/latest.log`) from each run and ingest:

```bash
python3 benchmark/run_bench.py \
  --profile vanilla-faithful \
  --scenario 30_players_explore \
  --telemetry /path/to/telemetry.json \
  --server-log /path/to/latest.log \
  --out-dir benchmark/results-real

python3 benchmark/analyze_results.py benchmark/results-real --output benchmark/report-real.md
```

### 4. Verdict Thresholds
| Verdict | Criteria |
| :--- | :--- |
| **PASS** | `TPS p5 >= 18.5`, `MSPT p95 <= 48.0ms`, `RAM max < 15GB`, `CPU temp max < 85°C` |
| **DEGRADED** | `TPS p5 >= 15.0` and `MSPT p95 <= 65.0ms` |
| **FAIL** | TPS collapse, OOM risk (`>= 15GB`), or thermal throttling (`>= 85°C`) |
