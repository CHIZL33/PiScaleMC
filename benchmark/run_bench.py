#!/usr/bin/env python3
"""PiScaleMC benchmark harness (zero external dependencies).

Supports:
1. Ingesting live PiScaleMC telemetry.json snapshots (single JSON, array, or JSONL)
   and optional Paper/Folia server logs.
2. Deterministic physics-informed local simulation (`--simulate`) for comparing
   `stock` vs `vanilla-faithful` vs `extreme` on a Raspberry Pi 5 16GB model
   (4x Cortex-A76 @ 2.4GHz, 16GB LPDDR4X RAM, microSD storage).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import random
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

SCENARIOS: Dict[str, Dict[str, Any]] = {
    "idle": {
        "players": 0,
        "java_players": 0,
        "bedrock_players": 0,
        "chunk_gen_pressure": 0.0,
        "entity_density": 0.2,
        "description": "Empty server with spawn chunks loaded",
    },
    "10_players_smp": {
        "players": 10,
        "java_players": 7,
        "bedrock_players": 3,
        "chunk_gen_pressure": 0.25,
        "entity_density": 1.0,
        "description": "10 mixed Java+Bedrock players building, farming, trading",
    },
    "30_players_explore": {
        "players": 30,
        "java_players": 20,
        "bedrock_players": 10,
        "chunk_gen_pressure": 0.75,
        "entity_density": 1.8,
        "description": "30 players spreading across regions & loading chunks",
    },
    "50_players_peak": {
        "players": 50,
        "java_players": 32,
        "bedrock_players": 18,
        "chunk_gen_pressure": 1.0,
        "entity_density": 2.6,
        "description": "Peak 50-player crossplay stress test (redstone + exploration + combat)",
    },
}

PROFILES: tuple[str, ...] = ("stock", "vanilla-faithful", "extreme")

# Model parameters for stock Vilros Raspberry Pi 5 16GB (4x A76, 16GB RAM, microSD)
_PROFILE_MODELS: Dict[str, Dict[str, float]] = {
    "stock": {
        # Single-threaded Paper/vanilla defaults, no tmpfs write coalescing, G1 default pauses
        "base_mspt": 6.5,
        "mspt_per_player": 1.02,
        "chunk_gen_mspt": 22.0,
        "threading_gain": 1.00,
        "gc_spike_prob": 0.09,
        "gc_spike_ms": 48.0,
        "ram_base_mb": 4200.0,
        "ram_per_player_mb": 145.0,
        "temp_base_c": 48.0,
        "temp_load_scale": 34.0,
        "sd_mb_s_base": 0.9,
        "sd_mb_s_per_player": 0.42,
        "sd_iops_base": 45.0,
        "sd_iops_per_player": 11.5,
    },
    "vanilla-faithful": {
        # Folia 4-core regionization, ZGC generational, 3G tmpfs write coalescing, pre-gen
        "base_mspt": 5.2,
        "mspt_per_player": 0.56,
        "chunk_gen_mspt": 9.5,
        "threading_gain": 0.72,
        "gc_spike_prob": 0.02,
        "gc_spike_ms": 8.0,
        "ram_base_mb": 5600.0,
        "ram_per_player_mb": 115.0,
        "temp_base_c": 47.0,
        "temp_load_scale": 27.0,
        "sd_mb_s_base": 0.2,
        "sd_mb_s_per_player": 0.11,
        "sd_iops_base": 12.0,
        "sd_iops_per_player": 2.4,
    },
    "extreme": {
        # Folia + aggressive caps/view-6/sim-4 + ZGC + tmpfs coalescing + delta pruning
        "base_mspt": 4.4,
        "mspt_per_player": 0.39,
        "chunk_gen_mspt": 6.5,
        "threading_gain": 0.62,
        "gc_spike_prob": 0.015,
        "gc_spike_ms": 6.0,
        "ram_base_mb": 5200.0,
        "ram_per_player_mb": 92.0,
        "temp_base_c": 46.0,
        "temp_load_scale": 23.5,
        "sd_mb_s_base": 0.15,
        "sd_mb_s_per_player": 0.075,
        "sd_iops_base": 8.0,
        "sd_iops_per_player": 1.6,
    },
}

# Log parsing regexes (Paper/Spigot/Folia)
_OVERLOAD_RE = re.compile(
    r"Can't keep up!.*Running\s+(\d+(?:\.\d+)?)ms\s+or\s+(\d+)\s+ticks behind",
    re.IGNORECASE,
)
_TPS_LINE_RE = re.compile(
    r"TPS from last 1m, 5m, 15m:\s*\*?(\d+(?:\.\d+)?)",
    re.IGNORECASE,
)
_MSPT_LINE_RE = re.compile(
    r"Server tick times.*avg/min/max\)?\s*:\s*(\d+(?:\.\d+)?)/(\d+(?:\.\d+)?)/(\d+(?:\.\d+)?)",
    re.IGNORECASE,
)


def percentile(values: Sequence[float], pct: float) -> float:
    """Linear-interpolated percentile in [0, 100]. Returns 0.0 for empty input."""
    if not values:
        return 0.0
    sorted_vals = sorted(values)
    if len(sorted_vals) == 1:
        return float(sorted_vals[0])
    rank = (pct / 100.0) * (len(sorted_vals) - 1)
    low = math.floor(rank)
    high = math.ceil(rank)
    if low == high:
        return float(sorted_vals[low])
    weight = rank - low
    return float(sorted_vals[low] * (1.0 - weight) + sorted_vals[high] * weight)


def compute_verdict(summary: Dict[str, Any], players: int) -> str:
    """Determine player-capacity verdict from summary metrics."""
    tps_p5 = float(summary.get("tps_p5", 0.0))
    mspt_p95 = float(summary.get("mspt_p95", 999.0))
    temp_max = float(summary.get("cpu_temp_c_max", 0.0))
    ram_max = float(summary.get("ram_used_mb_max", 0.0))

    if ram_max >= 15360:
        return "FAIL (OOM risk >= 15GB)"
    if temp_max >= 85.0:
        return "FAIL (Thermal throttle >= 85C)"
    if tps_p5 >= 18.5 and mspt_p95 <= 48.0:
        if players >= 50:
            return "PASS: 50+ players"
        if players >= 30:
            return "PASS: 30+ players"
        if players >= 10:
            return "PASS: 10+ players"
        return "PASS: idle healthy"
    if tps_p5 >= 15.0 and mspt_p95 <= 65.0:
        return "DEGRADED (playable w/ lag spikes)"
    return "FAIL (TPS collapse)"


def summarize_samples(samples: Sequence[Dict[str, Any]], players: int) -> Dict[str, Any]:
    """Aggregate per-sample metrics into p5/p50/p95/p99 summary statistics."""
    if not samples:
        return {
            "sample_count": 0,
            "tps_p50": 0.0,
            "tps_p5": 0.0,
            "mspt_p50": 0.0,
            "mspt_p95": 0.0,
            "mspt_p99": 0.0,
            "ram_used_mb_avg": 0.0,
            "ram_used_mb_max": 0.0,
            "cpu_temp_c_avg": 0.0,
            "cpu_temp_c_max": 0.0,
            "disk_write_mb_s_avg": 0.0,
            "disk_write_iops_avg": 0.0,
            "disk_write_iops_p95": 0.0,
            "verdict": "NO_DATA",
        }

    tps = [float(s.get("tps", 20.0)) for s in samples]
    mspt = [float(s.get("mspt", 0.0)) for s in samples]
    ram = [float(s.get("ram_used_mb", 0.0)) for s in samples]
    temp = [float(s.get("cpu_temp_c", 0.0)) for s in samples]
    sd_mb = [float(s.get("disk_write_mb_s", 0.0)) for s in samples]
    sd_iops = [float(s.get("disk_write_iops", 0.0)) for s in samples]

    summary: Dict[str, Any] = {
        "sample_count": len(samples),
        "tps_p50": round(percentile(tps, 50), 2),
        "tps_p5": round(percentile(tps, 5), 2),
        "mspt_p50": round(percentile(mspt, 50), 2),
        "mspt_p95": round(percentile(mspt, 95), 2),
        "mspt_p99": round(percentile(mspt, 99), 2),
        "ram_used_mb_avg": round(sum(ram) / len(ram), 1),
        "ram_used_mb_max": round(max(ram), 1),
        "cpu_temp_c_avg": round(sum(temp) / len(temp), 1),
        "cpu_temp_c_max": round(max(temp), 1),
        "disk_write_mb_s_avg": round(sum(sd_mb) / len(sd_mb), 3),
        "disk_write_iops_avg": round(sum(sd_iops) / len(sd_iops), 1),
        "disk_write_iops_p95": round(percentile(sd_iops, 95), 1),
    }
    summary["verdict"] = compute_verdict(summary, players)
    return summary


def simulate_samples(
    profile: str,
    scenario: str,
    sample_count: int = 60,
    seed: int = 42,
) -> List[Dict[str, Any]]:
    """Generate deterministic, realistic Pi 5 16GB telemetry samples."""
    if profile not in _PROFILE_MODELS:
        raise ValueError(f"Unknown profile '{profile}'. Expected one of {PROFILES}.")
    if scenario not in SCENARIOS:
        raise ValueError(f"Unknown scenario '{scenario}'. Expected one of {list(SCENARIOS)}.")

    rng = random.Random(f"{seed}:{profile}:{scenario}")
    sc = SCENARIOS[scenario]
    m = _PROFILE_MODELS[profile]
    players = int(sc["players"])
    chunk_p = float(sc["chunk_gen_pressure"])
    density = float(sc["entity_density"])

    samples: List[Dict[str, Any]] = []
    start_ts = dt.datetime(2026, 1, 1, 0, 0, 0, tzinfo=dt.timezone.utc)

    for i in range(sample_count):
        # Mild wave simulates player activity bursts
        wave = 0.5 + 0.5 * math.sin(i / 6.0)
        mspt = (
            m["base_mspt"]
            + players * m["mspt_per_player"] * m["threading_gain"]
            + chunk_p * m["chunk_gen_mspt"] * (0.4 + 0.6 * wave)
            + density * 1.4
            + rng.gauss(0.0, 1.3 + 0.04 * players)
        )
        # Occasional GC pause or microSD sync stall
        if rng.random() < m["gc_spike_prob"]:
            mspt += rng.uniform(0.5, 1.35) * m["gc_spike_ms"]

        mspt = max(2.0, round(mspt, 2))
        # TPS capped at 20.0; degrades smoothly above 50ms/tick
        if mspt <= 50.0:
            tps = min(20.0, 20.0 - max(0.0, rng.gauss(0.02, 0.05)))
        else:
            tps = max(1.0, min(20.0, 1000.0 / mspt))
        tps = round(tps, 2)

        ram_used = (
            m["ram_base_mb"]
            + players * m["ram_per_player_mb"]
            + chunk_p * 650.0 * wave
            + rng.gauss(0.0, 120.0)
        )
        ram_used = max(1500.0, min(15800.0, round(ram_used, 1)))

        load_ratio = min(1.0, (mspt / 55.0) * 0.65 + (players / 55.0) * 0.35)
        cpu_temp = m["temp_base_c"] + load_ratio * m["temp_load_scale"] + rng.gauss(0.0, 1.1)
        cpu_temp = max(38.0, min(88.0, round(cpu_temp, 1)))

        sd_mb_s = max(
            0.01,
            round(
                m["sd_mb_s_base"]
                + players * m["sd_mb_s_per_player"] * (0.6 + 0.4 * wave)
                + chunk_p * (1.8 if profile == "stock" else 0.35)
                + rng.uniform(0.0, 0.25 if profile == "stock" else 0.08),
                3,
            ),
        )
        sd_iops = max(
            1.0,
            round(
                m["sd_iops_base"]
                + players * m["sd_iops_per_player"] * (0.6 + 0.4 * wave)
                + chunk_p * (140.0 if profile == "stock" else 18.0)
                + rng.uniform(0.0, 25.0 if profile == "stock" else 6.0),
                1,
            ),
        )

        ts = (start_ts + dt.timedelta(seconds=i * 5)).isoformat().replace("+00:00", "Z")
        samples.append(
            {
                "timestamp": ts,
                "online_players": players,
                "tps": tps,
                "mspt": mspt,
                "ram_used_mb": ram_used,
                "ram_total_mb": 16384.0,
                "cpu_temp_c": cpu_temp,
                "disk_write_mb_s": sd_mb_s,
                "disk_write_iops": sd_iops,
            }
        )

    return samples


def _normalize_telemetry_record(raw: Dict[str, Any]) -> Dict[str, Any]:
    """Normalize flexible PiScaleMC telemetry.json field names into canonical schema."""
    def pick(*keys: str, default: Any = 0.0) -> Any:
        for k in keys:
            if k in raw and raw[k] is not None:
                return raw[k]
        return default

    # Nested dict support (e.g. {"memory": {"usedMb": ...}, "thermal": {"cpuTempC": ...}})
    mem = raw.get("memory") if isinstance(raw.get("memory"), dict) else {}
    thermal = raw.get("thermal") if isinstance(raw.get("thermal"), dict) else {}
    disk = raw.get("disk") if isinstance(raw.get("disk"), dict) else {}
    perf = raw.get("performance") if isinstance(raw.get("performance"), dict) else {}

    ram_used = pick(
        "ram_used_mb", "memoryUsedMb", "heap_used_mb",
        default=mem.get("usedMb", mem.get("used_mb", 0.0)),
    )
    ram_total = pick(
        "ram_total_mb", "memoryTotalMb", "heap_max_mb",
        default=mem.get("totalMb", mem.get("total_mb", 16384.0)),
    )
    cpu_temp = pick(
        "cpu_temp_c", "cpuTempC", "temp_c",
        default=thermal.get("cpuTempC", thermal.get("cpu_temp_c", 0.0)),
    )
    disk_mb = pick(
        "disk_write_mb_s", "diskWriteMbS",
        default=disk.get("writeMbS", disk.get("write_mb_s", 0.0)),
    )
    disk_iops = pick(
        "disk_write_iops", "diskWriteIops",
        default=disk.get("writeIops", disk.get("write_iops", 0.0)),
    )
    tps = pick("tps", "tps1m", default=perf.get("tps", 20.0))
    mspt = pick("mspt", "msptAvg", default=perf.get("mspt", 0.0))
    players = pick("online_players", "onlinePlayers", "players", default=0)

    return {
        "timestamp": pick("timestamp", default=dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z")),
        "online_players": int(players),
        "tps": float(tps),
        "mspt": float(mspt),
        "ram_used_mb": float(ram_used),
        "ram_total_mb": float(ram_total),
        "cpu_temp_c": float(cpu_temp),
        "disk_write_mb_s": float(disk_mb),
        "disk_write_iops": float(disk_iops),
    }


def load_telemetry_file(path: Path) -> List[Dict[str, Any]]:
    """Load telemetry records from JSON object, JSON array, or JSONL file."""
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        return []

    records: List[Dict[str, Any]] = []
    try:
        parsed = json.loads(text)
        if isinstance(parsed, list):
            for item in parsed:
                if isinstance(item, dict):
                    records.append(_normalize_telemetry_record(item))
        elif isinstance(parsed, dict):
            if "samples" in parsed and isinstance(parsed["samples"], list):
                for item in parsed["samples"]:
                    if isinstance(item, dict):
                        records.append(_normalize_telemetry_record(item))
            else:
                records.append(_normalize_telemetry_record(parsed))
        return records
    except json.JSONDecodeError:
        pass

    # Fallback: JSON Lines (one JSON object per line)
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        obj = json.loads(line)
        if isinstance(obj, dict):
            records.append(_normalize_telemetry_record(obj))
    return records


def parse_server_log(path: Path) -> Dict[str, Any]:
    """Extract TPS, MSPT, and overload warnings from a Paper/Folia server log."""
    overload_events = 0
    max_behind_ms = 0.0
    tps_readings: List[float] = []
    mspt_readings: List[float] = []

    with path.open("r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            m_ov = _OVERLOAD_RE.search(line)
            if m_ov:
                overload_events += 1
                max_behind_ms = max(max_behind_ms, float(m_ov.group(1)))
            m_tps = _TPS_LINE_RE.search(line)
            if m_tps:
                tps_readings.append(float(m_tps.group(1)))
            m_mspt = _MSPT_LINE_RE.search(line)
            if m_mspt:
                mspt_readings.append(float(m_mspt.group(1)))

    return {
        "overload_events": overload_events,
        "max_behind_ms": round(max_behind_ms, 1),
        "log_tps_samples": len(tps_readings),
        "log_tps_avg": round(sum(tps_readings) / len(tps_readings), 2) if tps_readings else None,
        "log_mspt_samples": len(mspt_readings),
        "log_mspt_avg": round(sum(mspt_readings) / len(mspt_readings), 2) if mspt_readings else None,
    }


def run_benchmark(
    profile: str,
    scenario: str,
    simulate: bool = False,
    telemetry_path: Optional[Path] = None,
    server_log_path: Optional[Path] = None,
    samples_count: int = 60,
    seed: int = 42,
) -> Dict[str, Any]:
    """Execute one benchmark run and return structured result dict."""
    if scenario not in SCENARIOS:
        raise ValueError(f"Unknown scenario '{scenario}'. Valid: {list(SCENARIOS)}")

    players = int(SCENARIOS[scenario]["players"])
    if simulate:
        mode = "simulate"
        samples = simulate_samples(profile=profile, scenario=scenario, sample_count=samples_count, seed=seed)
    elif telemetry_path is not None:
        mode = "live_ingest"
        samples = load_telemetry_file(telemetry_path)
        if samples:
            players = max(players, max(int(s.get("online_players", 0)) for s in samples))
    else:
        raise ValueError("Specify either --simulate or --telemetry <path>.")

    result: Dict[str, Any] = {
        "schema_version": 1,
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z"),
        "hardware_target": "Vilros Raspberry Pi 5 16GB (4x Cortex-A76 @ 2.4GHz, LPDDR4X, microSD)",
        "mode": mode,
        "profile": profile,
        "scenario": scenario,
        "scenario_meta": SCENARIOS[scenario],
        "summary": summarize_samples(samples, players=players),
        "samples": samples,
    }

    if server_log_path is not None:
        result["server_log"] = parse_server_log(server_log_path)

    return result


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="PiScaleMC benchmark runner")
    p.add_argument("--profile", choices=PROFILES, default="vanilla-faithful", help="Server profile label")
    p.add_argument("--scenario", choices=list(SCENARIOS) + ["all"], default="all", help="Load scenario")
    p.add_argument("--simulate", action="store_true", help="Run deterministic local Pi 5 simulation")
    p.add_argument("--samples", type=int, default=60, help="Number of samples per simulated scenario")
    p.add_argument("--seed", type=int, default=42, help="RNG seed for --simulate mode")
    p.add_argument("--telemetry", type=Path, default=None, help="Path to PiScaleMC telemetry.json / JSONL")
    p.add_argument("--server-log", type=Path, default=None, help="Optional Paper/Folia latest.log path")
    p.add_argument("--out-dir", type=Path, default=Path("results"), help="Output directory for JSON results")
    p.add_argument("--all-profiles", action="store_true", help="In --simulate mode, run stock, vanilla-faithful, and extreme")
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    args.out_dir.mkdir(parents=True, exist_ok=True)

    profiles_to_run = list(PROFILES) if (args.simulate and args.all_profiles) else [args.profile]
    scenarios_to_run = list(SCENARIOS) if args.scenario == "all" else [args.scenario]

    written: List[Path] = []
    for prof in profiles_to_run:
        for scen in scenarios_to_run:
            res = run_benchmark(
                profile=prof,
                scenario=scen,
                simulate=args.simulate,
                telemetry_path=args.telemetry,
                server_log_path=args.server_log,
                samples_count=args.samples,
                seed=args.seed,
            )
            out_file = args.out_dir / f"{prof}__{scen}.json"
            out_file.write_text(json.dumps(res, indent=2), encoding="utf-8")
            written.append(out_file)
            s = res["summary"]
            print(
                f"[{prof:16s} | {scen:18s}] TPS p50/p5={s['tps_p50']:5.2f}/{s['tps_p5']:5.2f} "
                f"MSPT p95={s['mspt_p95']:6.2f}ms TempMax={s['cpu_temp_c_max']:4.1f}C "
                f"IOPS={s['disk_write_iops_avg']:5.1f} -> {s['verdict']}"
            )

    print(f"Wrote {len(written)} result file(s) to {args.out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
