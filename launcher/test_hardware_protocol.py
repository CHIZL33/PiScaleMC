#!/usr/bin/env python3
"""Unit tests for PiScaleMC adaptive hardware protocol selector v2."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

LAUNCHER_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(LAUNCHER_DIR))

import hardware_protocol as hp  # noqa: E402
import manage_server as ms  # noqa: E402


class TestHardwareProtocol(unittest.TestCase):
    def test_balanced_power_conservative_heap(self) -> None:
        p = hp.select_protocol(cores=8, physical_cores=4, ram_mb=16384, storage="microsd")
        self.assertEqual(p["name"], "BALANCED_POWER")
        self.assertEqual(p["engine"], "folia")
        # Conservative heap on 16GB leaving generous OS/off-heap headroom
        self.assertLessEqual(p["heap_gb"], 10)
        self.assertEqual(p["heap_gb"], 9)

    def test_two_physical_four_logical_gets_paper_not_folia(self) -> None:
        # 2c/4t laptop (e.g. 2014 i5-4200U) MUST NOT trigger Folia!
        p = hp.select_protocol(cores=4, physical_cores=2, ram_mb=16384)
        self.assertEqual(p["name"], "RAM_RICH_CPU_POOR")
        self.assertEqual(p["engine"], "paper")
        self.assertEqual(p["redstone_hint"], "ALTERNATE_CURRENT")
        self.assertLessEqual(p["heap_gb"], 6)

    def test_cpu_fast_ram_lean(self) -> None:
        p = hp.select_protocol(cores=8, physical_cores=4, ram_mb=4096)
        self.assertEqual(p["name"], "CPU_FAST_RAM_LEAN")
        self.assertEqual(p["engine"], "paper")
        self.assertEqual(p["heap_gb"], 2)
        self.assertLessEqual(p["view_distance"], 6)

    def test_2014_macbook_air_4gb_and_8gb(self) -> None:
        mba_4g = hp.select_protocol(cores=4, physical_cores=2, ram_mb=4096)
        self.assertEqual(mba_4g["name"], "SURVIVAL_TINY")
        self.assertEqual(mba_4g["engine"], "paper")
        self.assertEqual(mba_4g["heap_gb"], 2)
        self.assertEqual(mba_4g["jvm_pause_target_ms"], 50)
        self.assertIsNotNone(mba_4g["alternative_core_hint"])
        self.assertIn("PumpkinMC", mba_4g["alternative_core_hint"])
        self.assertIn("FerriteCore", mba_4g["alternative_core_hint"])

        mba_8g = hp.select_protocol(cores=4, physical_cores=2, ram_mb=8192)
        self.assertEqual(mba_8g["name"], "SURVIVAL_TINY")
        self.assertEqual(mba_8g["engine"], "paper")
        self.assertEqual(mba_8g["heap_gb"], 4)
        self.assertEqual(mba_8g["jvm_pause_target_ms"], 200)
        self.assertIsNone(mba_8g["alternative_core_hint"])

    def test_survival_tiny(self) -> None:
        p = hp.select_protocol(cores=2, physical_cores=2, ram_mb=4096)
        self.assertEqual(p["name"], "SURVIVAL_TINY")
        self.assertEqual(p["engine"], "paper")
        self.assertEqual(p["heap_gb"], 2)
        self.assertEqual(p["view_distance"], 5)
        self.assertEqual(p["simulation_distance"], 3)
        self.assertEqual(p["max_players"], 8)

    def test_io_latency_probe_and_classification(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ms_val = hp.probe_storage_latency_ms(Path(tmp), samples=3)
            self.assertIsNotNone(ms_val)
            self.assertGreaterEqual(ms_val, 0.0)  # type: ignore[arg-type]
        self.assertEqual(hp.classify_storage_latency(0.8), "ssd")
        self.assertEqual(hp.classify_storage_latency(5.0), "microsd")
        self.assertEqual(hp.classify_storage_latency(25.0), "hdd")

    def test_single_thread_score_positive(self) -> None:
        score = hp.probe_single_thread_score(iterations=20000)
        self.assertGreater(score, 0.0)

    def test_hdd_lowers_view_distance(self) -> None:
        ssd = hp.select_protocol(cores=4, physical_cores=4, ram_mb=16384, storage="ssd")
        hdd = hp.select_protocol(cores=4, physical_cores=4, ram_mb=16384, storage="hdd")
        self.assertLess(hdd["view_distance"], ssd["view_distance"])

    def test_apply_protocol_to_properties(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            srv = Path(tmp)
            (srv / "server.properties").write_text("# keep\npvp=true\nview-distance=10\n", encoding="utf-8")
            proto = hp.select_protocol(cores=2, physical_cores=2, ram_mb=4096)
            hp.apply_protocol_to_properties(srv, proto)
            _, props = ms.read_properties(srv / "server.properties")
            self.assertEqual(props["view-distance"], "5")
            self.assertEqual(props["simulation-distance"], "3")
            self.assertEqual(props["max-players"], "8")
            self.assertEqual(props["pvp"], "true")

    def test_cli_json_with_probes(self) -> None:
        proc = subprocess.run(
            [
                sys.executable,
                str(LAUNCHER_DIR / "hardware_protocol.py"),
                "--json",
                "--probe-cpu",
                "--probe-io",
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        data = json.loads(proc.stdout)
        self.assertIn(data["name"], hp.PROTOCOLS)
        self.assertIn("physical_cores", data)
        self.assertIsNotNone(data["cpu_score"])
        self.assertGreater(data["cpu_score"], 0.0)
        self.assertIsNotNone(data["io_fsync_ms"])


if __name__ == "__main__":
    unittest.main()
