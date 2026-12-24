#!/usr/bin/env python3
"""Unit tests for PiScaleMC benchmark runner and report analyzer."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

BENCH_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BENCH_DIR))

import analyze_results  # noqa: E402
import run_bench  # noqa: E402
import serve_dashboard  # noqa: E402


class TestRunBench(unittest.TestCase):
    def test_simulate_deterministic(self) -> None:
        a = run_bench.simulate_samples("vanilla-faithful", "30_players_explore", sample_count=25, seed=123)
        b = run_bench.simulate_samples("vanilla-faithful", "30_players_explore", sample_count=25, seed=123)
        self.assertEqual(a, b)
        self.assertEqual(len(a), 25)

    def test_profile_ordering_at_peak(self) -> None:
        stock = run_bench.run_benchmark("stock", "50_players_peak", simulate=True, samples_count=80, seed=7)
        vf = run_bench.run_benchmark("vanilla-faithful", "50_players_peak", simulate=True, samples_count=80, seed=7)
        ex = run_bench.run_benchmark("extreme", "50_players_peak", simulate=True, samples_count=80, seed=7)

        # Tuned profiles should achieve better or equal TPS p5 and much lower microSD IOPS
        self.assertGreater(vf["summary"]["tps_p5"], stock["summary"]["tps_p5"])
        self.assertGreaterEqual(ex["summary"]["tps_p5"], vf["summary"]["tps_p5"])
        self.assertLess(vf["summary"]["disk_write_iops_avg"], stock["summary"]["disk_write_iops_avg"])
        self.assertLess(ex["summary"]["disk_write_iops_avg"], vf["summary"]["disk_write_iops_avg"])

    def test_live_telemetry_ingest_flexible_formats(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t_path = Path(tmp) / "telemetry.jsonl"
            lines = [
                json.dumps({"tps": 19.8, "mspt": 24.5, "ram_used_mb": 6400, "cpu_temp_c": 58.2, "disk_write_mb_s": 0.4, "disk_write_iops": 18, "online_players": 30}),
                json.dumps({"performance": {"tps": 19.4, "mspt": 29.1}, "memory": {"usedMb": 6700, "totalMb": 16384}, "thermal": {"cpuTempC": 61.0}, "disk": {"writeMbS": 0.5, "writeIops": 22}, "onlinePlayers": 30}),
            ]
            t_path.write_text("\n".join(lines), encoding="utf-8")

            res = run_bench.run_benchmark("vanilla-faithful", "30_players_explore", telemetry_path=t_path)
            self.assertEqual(res["mode"], "live_ingest")
            self.assertEqual(res["summary"]["sample_count"], 2)
            self.assertGreaterEqual(res["summary"]["tps_p5"], 19.0)
            self.assertIn("PASS", res["summary"]["verdict"])

    def test_parse_server_log(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "latest.log"
            log_path.write_text(
                "\n".join([
                    "[12:00:01 WARN]: Can't keep up! Is the server overloaded? Running 2450ms or 49 ticks behind",
                    "[12:00:10 INFO]: TPS from last 1m, 5m, 15m: *19.85, 19.90, 19.95",
                    "[12:00:12 INFO]: Server tick times (avg/min/max): 28.4/14.1/62.0",
                ]),
                encoding="utf-8",
            )
            stats = run_bench.parse_server_log(log_path)
            self.assertEqual(stats["overload_events"], 1)
            self.assertEqual(stats["max_behind_ms"], 2450.0)
            self.assertAlmostEqual(stats["log_tps_avg"], 19.85, places=2)
            self.assertAlmostEqual(stats["log_mspt_avg"], 28.4, places=1)


class TestAnalyzeResultsAndCLI(unittest.TestCase):
    def test_cli_simulate_and_analyze(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            res_dir = Path(tmp) / "results"
            report_path = Path(tmp) / "report.md"

            proc1 = subprocess.run(
                [
                    sys.executable,
                    str(BENCH_DIR / "run_bench.py"),
                    "--simulate",
                    "--all-profiles",
                    "--scenario",
                    "all",
                    "--samples",
                    "30",
                    "--seed",
                    "99",
                    "--out-dir",
                    str(res_dir),
                ],
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertIn("Wrote 12 result file(s)", proc1.stdout)

            proc2 = subprocess.run(
                [
                    sys.executable,
                    str(BENCH_DIR / "analyze_results.py"),
                    str(res_dir),
                    "--output",
                    str(report_path),
                ],
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertIn("Wrote Markdown report", proc2.stdout)
            content = report_path.read_text(encoding="utf-8")
            self.assertIn("## Player-Capacity Verdict", content)
            self.assertIn("`stock`", content)
            self.assertIn("`vanilla-faithful`", content)
            self.assertIn("`extreme`", content)
            self.assertIn("50_players_peak", content)
            self.assertIn("microSD MB/s", content)
            self.assertIn("Write IOPS", content)

    def test_empty_results_message(self) -> None:
        report = analyze_results.generate_markdown_report([])
        self.assertIn("No benchmark result files found", report)


class TestDashboardServer(unittest.TestCase):
    def test_dashboard_html_is_offline_no_cdn(self) -> None:
        html_path = BENCH_DIR / "dashboard.html"
        self.assertTrue(html_path.is_file())
        content = html_path.read_text(encoding="utf-8")
        self.assertNotIn("https://", content)
        self.assertNotIn("http://", content)
        self.assertIn("/api/telemetry", content)
        self.assertIn("/api/benchmarks", content)
        self.assertIn("Pause Polling", content)
        self.assertIn("Resume Polling", content)
        self.assertIn("run_bench.py --simulate", content)

    def test_serve_dashboard_endpoints(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            tel_file = tmp_path / "telemetry.jsonl"
            tel_file.write_text(
                "\n".join([
                    json.dumps({"tps": 18.2, "mspt": 42.0, "online_players": 20}),
                    json.dumps({"tps": 19.9, "mspt": 22.5, "online_players": 30, "cpu_temp_c": 57.4}),
                ]),
                encoding="utf-8",
            )
            res_dir = tmp_path / "results"
            res_dir.mkdir()
            sample_res = run_bench.run_benchmark("extreme", "50_players_peak", simulate=True, samples_count=10, seed=5)
            (res_dir / "extreme__50_players_peak.json").write_text(json.dumps(sample_res), encoding="utf-8")

            server = serve_dashboard.create_server(
                host="127.0.0.1",
                port=0,
                telemetry_path=tel_file,
                results_dir=res_dir,
            )
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                base = f"http://127.0.0.1:{port}"
                with urllib.request.urlopen(f"{base}/api/health", timeout=5) as r:
                    self.assertEqual(json.loads(r.read().decode("utf-8"))["status"], "ok")
                with urllib.request.urlopen(f"{base}/api/telemetry", timeout=5) as r:
                    etag = r.headers.get("ETag")
                    self.assertTrue(etag)
                    self.assertEqual(r.headers.get("Cache-Control"), "no-store")
                    raw_body = r.read().decode("utf-8")
                    self.assertNotIn(", ", raw_body)  # compact JSON serialization
                    tel = json.loads(raw_body)
                    self.assertEqual(tel["online_players"], 30)
                    self.assertAlmostEqual(tel["tps"], 19.9, places=1)
                # Verify ETag 304 Not Modified
                req = urllib.request.Request(f"{base}/api/telemetry", headers={"If-None-Match": etag})
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(req, timeout=5)
                self.assertEqual(ctx.exception.code, 304)
                with urllib.request.urlopen(f"{base}/api/benchmarks", timeout=5) as r:
                    items = json.loads(r.read().decode("utf-8"))
                    self.assertEqual(len(items), 1)
                    self.assertEqual(items[0]["profile"], "extreme")
                    self.assertNotIn("samples", items[0])
                with urllib.request.urlopen(f"{base}/", timeout=5) as r:
                    body = r.read().decode("utf-8")
                    self.assertIn("PiScaleMC Dashboard", body)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
