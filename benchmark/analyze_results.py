#!/usr/bin/env python3
"""PiScaleMC benchmark analyzer (zero external dependencies).

Compares `stock` vs `vanilla-faithful` vs `extreme` benchmark JSON files and
generates a Markdown report covering TPS p50/p5, MSPT p95/p99, RAM usage,
CPU temperature, microSD MB/s & write IOPS, and player-capacity verdicts.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

PROFILE_ORDER = ("stock", "vanilla-faithful", "extreme")
SCENARIO_ORDER = ("idle", "10_players_smp", "30_players_explore", "50_players_peak")


def load_results(paths: Sequence[Path]) -> List[Dict[str, Any]]:
    """Load benchmark JSON files from explicit file paths or directories."""
    files: List[Path] = []
    for p in paths:
        if p.is_dir():
            files.extend(sorted(p.glob("*.json")))
        elif p.is_file():
            files.append(p)
    results: List[Dict[str, Any]] = []
    for f in files:
        data = json.loads(f.read_text(encoding="utf-8"))
        if isinstance(data, dict) and "profile" in data and "scenario" in data and "summary" in data:
            results.append(data)
    return results


def _profile_rank(name: str) -> int:
    try:
        return PROFILE_ORDER.index(name)
    except ValueError:
        return len(PROFILE_ORDER)


def _scenario_rank(name: str) -> int:
    try:
        return SCENARIO_ORDER.index(name)
    except ValueError:
        return len(SCENARIO_ORDER)


def _capacity_summary(results: Sequence[Dict[str, Any]]) -> Dict[str, str]:
    """Summarize highest passing player tier per profile."""
    by_profile: Dict[str, List[Dict[str, Any]]] = {}
    for r in results:
        by_profile.setdefault(str(r["profile"]), []).append(r)

    out: Dict[str, str] = {}
    for prof in sorted(by_profile, key=_profile_rank):
        runs = by_profile[prof]
        best_pass = -1
        for r in runs:
            verdict = str(r["summary"].get("verdict", ""))
            players = int(r.get("scenario_meta", {}).get("players", 0))
            if verdict.startswith("PASS"):
                best_pass = max(best_pass, players)
        if best_pass >= 50:
            out[prof] = "50+ concurrent players (PASS)"
        elif best_pass >= 30:
            out[prof] = "30 concurrent players (PASS)"
        elif best_pass >= 10:
            out[prof] = "10 concurrent players (PASS)"
        elif best_pass == 0:
            out[prof] = "Idle only (<10 players sustainable)"
        else:
            out[prof] = "FAIL (no passing scenarios)"
    return out


def generate_markdown_report(results: Sequence[Dict[str, Any]], title: str = "PiScaleMC Benchmark Report") -> str:
    """Render a Markdown comparison report from benchmark result dicts."""
    if not results:
        return f"# {title}\n\nNo benchmark result files found.\n"

    modes = sorted({str(r.get("mode", "unknown")) for r in results})
    now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines: List[str] = [
        f"# {title}",
        "",
        f"- **Generated:** {now}",
        f"- **Target Hardware:** Vilros Raspberry Pi 5 16GB (4x Cortex-A76 @ 2.4GHz, LPDDR4X, microSD)",
        f"- **Data Mode:** `{', '.join(modes)}`",
        f"- **Runs Included:** {len(results)}",
        "",
        "## Player-Capacity Verdict",
        "",
        "| Profile | Max Passing Tier |",
        "| :--- | :--- |",
    ]
    cap = _capacity_summary(results)
    for prof, verdict in cap.items():
        lines.append(f"| `{prof}` | **{verdict}** |")

    # Group by scenario
    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for r in results:
        grouped.setdefault(str(r["scenario"]), []).append(r)

    lines.extend(["", "## Scenario Comparison", ""])
    for scen in sorted(grouped, key=_scenario_rank):
        rows = sorted(grouped[scen], key=lambda item: _profile_rank(str(item["profile"])))
        players = int(rows[0].get("scenario_meta", {}).get("players", 0))
        lines.extend([
            f"### `{scen}` ({players} players)",
            "",
            "| Profile | TPS p50 / p5 | MSPT p95 / p99 | RAM avg / max (MB) | CPU Temp avg / max (°C) | microSD MB/s | Write IOPS avg / p95 | Verdict |",
            "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- |",
        ])
        for r in rows:
            s = r["summary"]
            lines.append(
                f"| `{r['profile']}` "
                f"| {s['tps_p50']:.2f} / {s['tps_p5']:.2f} "
                f"| {s['mspt_p95']:.2f} / {s['mspt_p99']:.2f} "
                f"| {s['ram_used_mb_avg']:.0f} / {s['ram_used_mb_max']:.0f} "
                f"| {s['cpu_temp_c_avg']:.1f} / {s['cpu_temp_c_max']:.1f} "
                f"| {s['disk_write_mb_s_avg']:.3f} "
                f"| {s['disk_write_iops_avg']:.1f} / {s['disk_write_iops_p95']:.1f} "
                f"| {s['verdict']} |"
            )
        lines.append("")

    # Highlight microSD savings if both stock and tuned profiles are present
    stock_50 = next((r for r in results if r["profile"] == "stock" and r["scenario"] == "50_players_peak"), None)
    vf_50 = next((r for r in results if r["profile"] == "vanilla-faithful" and r["scenario"] == "50_players_peak"), None)
    ex_50 = next((r for r in results if r["profile"] == "extreme" and r["scenario"] == "50_players_peak"), None)

    if stock_50 and (vf_50 or ex_50):
        lines.extend(["## Key Improvements at `50_players_peak` vs `stock`", ""])
        base_iops = float(stock_50["summary"]["disk_write_iops_avg"]) or 1.0
        base_mb = float(stock_50["summary"]["disk_write_mb_s_avg"]) or 0.001
        for candidate in (vf_50, ex_50):
            if candidate is None:
                continue
            cs = candidate["summary"]
            iops_drop = (1.0 - float(cs["disk_write_iops_avg"]) / base_iops) * 100.0
            mb_drop = (1.0 - float(cs["disk_write_mb_s_avg"]) / base_mb) * 100.0
            tps_gain = float(cs["tps_p5"]) - float(stock_50["summary"]["tps_p5"])
            lines.append(
                f"- **`{candidate['profile']}`**: TPS p5 **{tps_gain:+.2f}**, "
                f"microSD write IOPS **{iops_drop:.1f}% lower**, "
                f"microSD write MB/s **{mb_drop:.1f}% lower**."
            )
        lines.append("")

    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Analyze PiScaleMC benchmark results into Markdown.")
    p.add_argument("inputs", nargs="+", type=Path, help="Result JSON files or directories")
    p.add_argument("--output", "-o", type=Path, default=None, help="Output Markdown path (default: stdout)")
    p.add_argument("--title", default="PiScaleMC Benchmark Report", help="Report title")
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    results = load_results(args.inputs)
    report = generate_markdown_report(results, title=args.title)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(report, encoding="utf-8")
        print(f"Wrote Markdown report to {args.output}")
    else:
        print(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
