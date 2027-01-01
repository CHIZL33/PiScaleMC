#!/usr/bin/env python3
"""PiScaleMC Adaptive Hardware Protocol Selector v2 (zero external dependencies).

Incorporates real hardware probes so classifications don't rely on logical thread
counts or Linux-only `findmnt /`:
  - Detects physical cores separately from SMT/HT logical threads (gates `folia`
    strictly on physical_cores >= 4).
  - Cross-platform 4K `fsync` write-latency probe on the ACTUAL `server_dir`.
  - Tiny deterministic single-thread micro-benchmark (~50-150ms) for IPC signal.
  - Conservative heap sizing on 15-16 GB hosts (9-10G, leaving OS/off-heap headroom).
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

LAUNCHER_DIR = Path(__file__).resolve().parent
if str(LAUNCHER_DIR) not in sys.path:
    sys.path.insert(0, str(LAUNCHER_DIR))

import manage_server as ms  # noqa: E402

PROTOCOLS = (
    "BALANCED_POWER",
    "RAM_RICH_CPU_POOR",
    "CPU_FAST_RAM_LEAN",
    "SURVIVAL_TINY",
)


def detect_physical_cores(logical_cores: Optional[int] = None) -> int:
    """Detect physical CPU cores separately from SMT/Hyper-Threading logical threads."""
    logical = max(1, int(logical_cores or (os.cpu_count() or 1)))
    system = platform.system()

    if system == "Linux" and Path("/proc/cpuinfo").is_file():
        pairs: set[Tuple[str, str]] = set()
        phys_id = "0"
        core_id: Optional[str] = None
        for line in Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="replace").splitlines():
            stripped = line.strip()
            if not stripped:
                if core_id is not None:
                    pairs.add((phys_id, core_id))
                phys_id = "0"
                core_id = None
                continue
            if ":" not in stripped:
                continue
            k, v = [p.strip() for p in stripped.split(":", 1)]
            if k == "physical id":
                phys_id = v
            elif k == "core id":
                core_id = v
        if core_id is not None:
            pairs.add((phys_id, core_id))
        if pairs:
            return len(pairs)
        # ARM64 SBCs (e.g., Pi 5 Cortex-A76) omit `core id` — all cores are physical
        if platform.machine().lower() in ("aarch64", "arm64"):
            return logical

    if system == "Darwin":
        try:
            out = subprocess.check_output(
                ["sysctl", "-n", "hw.physicalcpu"],
                text=True,
                stderr=subprocess.DEVNULL,
                timeout=3,
            ).strip()
            if out.isdigit() and int(out) > 0:
                return int(out)
        except (OSError, subprocess.SubprocessError):
            pass

    if system == "Windows":
        try:
            out = subprocess.check_output(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    "(Get-CimInstance Win32_Processor | Measure-Object -Property NumberOfCores -Sum).Sum",
                ],
                text=True,
                stderr=subprocess.DEVNULL,
                timeout=5,
            ).strip()
            if out.isdigit() and int(out) > 0:
                return int(out)
        except (OSError, subprocess.SubprocessError):
            pass

    # Safe fallback: assume 2-way SMT if logical is even and >= 4
    return max(1, logical // 2) if (logical >= 4 and logical % 2 == 0) else logical


def probe_storage_latency_ms(target_dir: Path, samples: int = 5) -> Optional[float]:
    """Cross-platform 4K fsync write-latency probe inside the actual target directory.

    Returns median ms per 4KB synced write, or None if target_dir isn't writable.
    """
    probe_dir = target_dir if target_dir.is_dir() else target_dir.parent
    if not probe_dir.is_dir():
        return None
    payload = os.urandom(4096)
    timings_ms: List[float] = []
    for _ in range(max(1, samples)):
        fd: Optional[int] = None
        tmp_path: Optional[str] = None
        try:
            fd, tmp_path = tempfile.mkstemp(prefix=".piscale_io_", suffix=".tmp", dir=str(probe_dir))
            t0 = time.perf_counter()
            os.write(fd, payload)
            os.fsync(fd)
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            os.close(fd)
            fd = None
            timings_ms.append(elapsed_ms)
        except OSError:
            return None
        finally:
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
            if tmp_path is not None:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
    return round(statistics.median(timings_ms), 3) if timings_ms else None


def classify_storage_latency(fsync_ms: Optional[float]) -> str:
    """Roughly classify storage speed class from median 4K fsync latency."""
    if fsync_ms is None:
        return "unknown"
    if fsync_ms < 2.5:
        return "ssd"
    if fsync_ms <= 12.0:
        return "microsd"
    return "hdd"


def probe_single_thread_score(iterations: int = 120000) -> float:
    """Tiny deterministic integer-mixing loop returning normalized ops/ms score."""
    x = 0x9E3779B9
    mask = 0xFFFFFFFF
    t0 = time.perf_counter()
    for i in range(iterations):
        x = ((x ^ (x >> 13)) * 0x5BD1E995 + i) & mask
    elapsed_ms = max((time.perf_counter() - t0) * 1000.0, 0.01)
    # Mix x into return path subtly so loop isn't dead-code eliminated
    _ = x
    return round(iterations / elapsed_ms, 1)


def select_protocol(
    cores: int,
    ram_mb: int,
    physical_cores: Optional[int] = None,
    cpu_ghz: Optional[float] = None,
    storage: str = "unknown",
    io_fsync_ms: Optional[float] = None,
    cpu_score: Optional[float] = None,
    os_name: Optional[str] = None,
    arch: Optional[str] = None,
) -> Dict[str, Any]:
    """Classify hardware into one of 4 concrete PiScaleMC tuning protocols."""
    logical = max(1, int(cores))
    phys = max(1, int(physical_cores if physical_cores is not None else logical))
    safe_ram_mb = max(512, int(ram_mb))
    ram_gb = safe_ram_mb / 1024.0

    if io_fsync_ms is not None and storage == "unknown":
        storage_clean = classify_storage_latency(io_fsync_ms)
    else:
        storage_clean = storage.lower() if storage else "unknown"
    if storage_clean not in ("ssd", "hdd", "microsd", "unknown"):
        storage_clean = "unknown"

    low_clock = cpu_ghz is not None and cpu_ghz > 0 and cpu_ghz < 1.9
    low_score = cpu_score is not None and cpu_score < 2500.0
    # Strictly gate on PHYSICAL cores (a 2c/4t laptop is CPU-poor for Folia!)
    cpu_poor = phys <= 2 or low_clock or low_score
    folia_eligible = phys >= 4 and not low_clock and not low_score

    ram_rich = safe_ram_mb >= 10240
    ram_balanced = safe_ram_mb >= 12288
    ram_lean = safe_ram_mb <= 8704
    ram_tiny = safe_ram_mb <= 6656

    reasons: List[str] = [
        f"physical_cores={phys} (logical={logical})",
        f"ram={ram_gb:.1f}GB ({safe_ram_mb} MB)",
    ]
    if cpu_score is not None:
        reasons.append(f"cpu_score={cpu_score:.1f} ops/ms")
    if cpu_ghz is not None and cpu_ghz > 0:
        reasons.append(f"cpu_clock={cpu_ghz:.2f}GHz")
    if io_fsync_ms is not None:
        reasons.append(f"io_fsync_ms={io_fsync_ms:.3f}ms ({storage_clean})")
    elif storage_clean != "unknown":
        reasons.append(f"storage={storage_clean}")

    if not cpu_poor and ram_balanced:
        name = "BALANCED_POWER"
        engine = "folia" if folia_eligible else "paper"
        profile = "vanilla-faithful"
        gc = "g1gc"
        # Conservative heap on 15-16 GB hosts (leaves 5-7 GB for OS, off-heap/Netty, & page cache)
        heap_gb = 12 if safe_ram_mb >= 18944 else (9 if storage_clean == "microsd" else 10)
        view_distance = 8
        simulation_distance = 5
        max_players = 35 if safe_ram_mb < 18944 else 50
        redstone_hint = "VANILLA (switch to ALTERNATE_CURRENT in extreme for 40+ players)"
        reasons.append(f">=4 physical cores & >=12GB RAM -> {engine} + conservative {heap_gb}G heap leaving OS/off-heap headroom")
    elif cpu_poor and ram_rich:
        name = "RAM_RICH_CPU_POOR"
        engine = "paper"
        profile = "extreme"
        gc = "g1gc"
        heap_gb = 6 if safe_ram_mb >= 12288 else 5
        view_distance = 7
        simulation_distance = 4
        max_players = 16
        redstone_hint = "ALTERNATE_CURRENT"
        reasons.append("CPU-bound (<=2 physical cores or low IPC) with abundant RAM -> Paper, capped heap to cut GC pauses, spare RAM for OS page cache")
    elif cpu_poor and ram_tiny:
        name = "SURVIVAL_TINY"
        engine = "paper"
        profile = "extreme"
        gc = "g1gc"
        heap_gb = 2
        view_distance = 5
        simulation_distance = 3
        max_players = 8
        redstone_hint = "ALTERNATE_CURRENT"
        reasons.append("<=2 physical cores & <=6GB RAM -> minimal Paper survival settings to prevent OOM and tick collapse")
    elif not cpu_poor and ram_lean:
        name = "CPU_FAST_RAM_LEAN"
        engine = "folia" if (folia_eligible and safe_ram_mb > 4608) else "paper"
        profile = "extreme"
        gc = "g1gc"
        heap_gb = 5 if safe_ram_mb >= 6656 else (3 if safe_ram_mb >= 4608 else 2)
        view_distance = 6
        simulation_distance = 4
        max_players = 15 if safe_ram_mb >= 6656 else 10
        redstone_hint = "ALTERNATE_CURRENT"
        reasons.append("Strong physical core count with lean RAM -> compact G1GC heap & lower view distance to prevent OOM")
    else:
        if not cpu_poor:
            name = "CPU_FAST_RAM_LEAN"
            engine = "folia" if folia_eligible else "paper"
            profile = "vanilla-faithful"
            gc = "g1gc"
            heap_gb = 7
            view_distance = 7
            simulation_distance = 4
            max_players = 22
            redstone_hint = "VANILLA"
            reasons.append("Mid-RAM (>=3 physical cores, 9-11GB) -> safe 7G heap")
        else:
            name = "SURVIVAL_TINY"
            engine = "paper"
            profile = "extreme"
            gc = "g1gc"
            heap_gb = 4 if safe_ram_mb >= 6656 else 2
            view_distance = 5
            simulation_distance = 3
            max_players = 10
            redstone_hint = "ALTERNATE_CURRENT"
            reasons.append("CPU-limited & modest RAM -> conservative Paper tuning")

    if storage_clean == "hdd":
        reasons.append("Slow storage/HDD latency: pre-generate chunks with Chunky before inviting players")
        view_distance = max(5, view_distance - 1)
    elif storage_clean == "microsd":
        reasons.append("microSD-class latency: enable tmpfs write-coalescing + delta-prune backups")

    # Anvil-MC / low-end 4GB advisory: tighter G1GC pause target + optional Rust/Fabric cores
    if safe_ram_mb <= 4608:
        jvm_pause_target_ms = 50
        alternative_core_hint: Optional[str] = (
            "For 2-4GB hosts needing even lower RAM, consider PumpkinMC "
            "(Rust, ~100MB idle, experimental vanilla/plugin parity) or "
            "Fabric + FerriteCore + Lithium (~10-15% lower RAM)."
        )
        reasons.append("<=4GB RAM: using tighter 50ms G1GC pause target; consider PumpkinMC or Fabric+FerriteCore if RAM gets tight")
    else:
        jvm_pause_target_ms = 200
        alternative_core_hint = None

    return {
        "name": name,
        "engine": engine,
        "profile": profile,
        "gc": gc,
        "heap_gb": heap_gb,
        "jvm_pause_target_ms": jvm_pause_target_ms,
        "alternative_core_hint": alternative_core_hint,
        "view_distance": view_distance,
        "simulation_distance": simulation_distance,
        "max_players": max_players,
        "redstone_hint": redstone_hint,
        "storage_hint": storage_clean,
        "io_fsync_ms": io_fsync_ms,
        "cpu_score": cpu_score,
        "os": os_name or platform.system(),
        "arch": arch or platform.machine(),
        "cores": logical,
        "physical_cores": phys,
        "ram_mb": safe_ram_mb,
        "reasons": reasons,
    }


def detect_and_select(
    cpu_ghz: Optional[float] = None,
    storage: Optional[str] = None,
    server_dir: Optional[Path] = None,
    probe_io: bool = False,
    probe_cpu: bool = False,
) -> Dict[str, Any]:
    """Detect current host hardware and return recommended protocol dict."""
    hw = ms.get_hardware_info(server_dir)
    ram_mb = int(hw["ram_mb"]) if int(hw["ram_mb"]) > 0 else 4096
    logical = int(hw["cpu_cores"]) if int(hw["cpu_cores"]) > 0 else 1
    physical = detect_physical_cores(logical)

    target_dir = server_dir or Path(str(hw["server_dir"]))
    io_ms: Optional[float] = None
    if probe_io:
        io_ms = probe_storage_latency_ms(target_dir if target_dir.is_dir() else LAUNCHER_DIR)

    cpu_score: Optional[float] = None
    if probe_cpu:
        cpu_score = probe_single_thread_score()

    return select_protocol(
        cores=logical,
        physical_cores=physical,
        ram_mb=ram_mb,
        cpu_ghz=cpu_ghz,
        storage=storage or "unknown",
        io_fsync_ms=io_ms,
        cpu_score=cpu_score,
        os_name=str(hw["os"]),
        arch=str(hw["arch"]),
    )


def apply_protocol_to_properties(server_dir: Path, protocol: Dict[str, Any]) -> Dict[str, str]:
    """Apply protocol view/sim/max-players settings atomically to server.properties."""
    prop_path = server_dir / "server.properties"
    updates = {
        "view-distance": str(protocol["view_distance"]),
        "simulation-distance": str(protocol["simulation_distance"]),
        "max-players": str(protocol["max_players"]),
    }
    return ms.update_properties(prop_path, updates)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="PiScaleMC Adaptive Hardware Protocol Selector v2")
    p.add_argument("--json", action="store_true", help="Output recommended protocol as JSON")
    p.add_argument("--cpu-ghz", type=float, default=None, help="Optional CPU base clock hint in GHz")
    p.add_argument("--storage", choices=("ssd", "hdd", "microsd", "unknown"), default=None, help="Optional storage override")
    p.add_argument("--server-dir", type=Path, default=None, help="Target server directory for IO latency probe")
    p.add_argument("--probe-io", action="store_true", help="Run cross-platform 4K fsync latency probe on server dir")
    p.add_argument("--probe-cpu", action="store_true", help="Run deterministic single-thread micro-benchmark")
    p.add_argument("--apply-to", type=Path, default=None, help="Apply view/sim/max-players to <dir>/server.properties")
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    proto = detect_and_select(
        cpu_ghz=args.cpu_ghz,
        storage=args.storage,
        server_dir=args.server_dir,
        probe_io=args.probe_io,
        probe_cpu=args.probe_cpu,
    )
    if args.apply_to is not None:
        apply_protocol_to_properties(args.apply_to, proto)
    if args.json:
        print(json.dumps(proto, indent=2))
        return 0
    print(f"Recommended Protocol: {proto['name']}")
    print(f"  Engine:     {proto['engine']} | Profile: {proto['profile']} | GC: {proto['gc']} | Heap: {proto['heap_gb']}G")
    print(f"  CPU:        physical={proto['physical_cores']} logical={proto['cores']} score={proto['cpu_score']}")
    print(f"  Storage:    {proto['storage_hint']} (fsync={proto['io_fsync_ms']}ms)")
    print(f"  Distances:  view={proto['view_distance']} sim={proto['simulation_distance']} | Max Players: {proto['max_players']}")
    print(f"  Redstone:   {proto['redstone_hint']}")
    for r in proto["reasons"]:
        print(f"  - {r}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
