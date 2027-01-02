#!/usr/bin/env python3
"""Unit tests for PiScaleMC PIN-Protected Mobile Host Controls."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
import sys

LAUNCHER_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(LAUNCHER_DIR))

import admin_panel as ap  # noqa: E402


def _http_request(
    url: str,
    method: str = "GET",
    headers: Optional[Dict[str, str]] = None,
    body: Optional[Dict[str, Any]] = None,
) -> Tuple[int, Dict[str, str], str]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req_headers = dict(headers or {})
    if data is not None and "Content-Type" not in req_headers:
        req_headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            return resp.status, dict(resp.headers.items()), resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, dict(exc.headers.items()), exc.read().decode("utf-8")
        finally:
            exc.close()


class TestAdminPanel(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.server_dir = Path(self._tmp.name)
        (self.server_dir / "server.properties").write_text(
            "# comment\npvp=true\nwhite-list=false\ndifficulty=normal\nmax-players=20\n",
            encoding="utf-8",
        )
        telemetry_dir = self.server_dir / "plugins" / "PiScaleMC"
        telemetry_dir.mkdir(parents=True, exist_ok=True)
        (telemetry_dir / "telemetry.json").write_text(
            json.dumps({
                "tps": 20.0,
                "temp_c": 54.2,
                "memory_used_mb": 4096,
                "memory_max_mb": 8192,
                "profile": "vanilla-faithful",
                "governor": "NOMINAL",
                "culprits": [{"chunk": "14,-8"}],
            }),
            encoding="utf-8",
        )
        self.backup_calls = 0

        def _fake_backup(server_dir: Path) -> Tuple[bool, str]:
            self.backup_calls += 1
            return True, f"Fake backup OK for {server_dir.name}"

        self.pin = "secret-123"
        self.httpd, self.resolved_pin, self.state = ap.create_server(
            host="127.0.0.1",
            port=0,
            server_dir=self.server_dir,
            pin=self.pin,
            backup_runner=_fake_backup,
        )
        self.port = self.httpd.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self._thread.start()

    def tearDown(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self._thread.join(timeout=3.0)
        self._tmp.cleanup()

    def test_missing_pin_get_does_not_lock_out_host(self) -> None:
        # Simulate 8 drive-by <img src="http://127.0.0.1:8787/api/status"> requests with no PIN
        for _ in range(8):
            status, _, _ = _http_request(f"{self.base_url}/api/status")
            self.assertEqual(status, 401)
        # Owner with valid PIN must still get 200 (not locked out with 429!)
        status, _, _ = _http_request(
            f"{self.base_url}/api/status",
            headers={"X-PiScale-PIN": self.pin},
        )
        self.assertEqual(status, 200)

    def test_unauth_401_and_lockout_429(self) -> None:
        # 4 wrong PIN attempts -> 401, 5th wrong PIN -> 429 lockout
        for _ in range(4):
            s, _, _ = _http_request(
                f"{self.base_url}/api/status",
                headers={"X-PiScale-PIN": "000000"},
            )
            self.assertEqual(s, 401)

        s_lock, hdrs, _ = _http_request(
            f"{self.base_url}/api/status",
            headers={"X-PiScale-PIN": "000000"},
        )
        self.assertEqual(s_lock, 429)
        self.assertIn("Retry-After", hdrs)

        # Even valid PIN is blocked during lockout window
        s_valid_locked, _, _ = _http_request(
            f"{self.base_url}/api/status",
            headers={"X-PiScale-PIN": self.pin},
        )
        self.assertEqual(s_valid_locked, 429)

    def test_backup_conflict_lock_and_manifest_path(self) -> None:
        expected_manifest = ap.resolve_delta_manifest_path(self.server_dir)
        self.assertEqual(
            expected_manifest,
            self.server_dir / "plugins" / "PiScaleMC" / "delta-manifests" / "world.psdm",
        )
        acquired = self.state.backup_lock.acquire(blocking=False)
        self.assertTrue(acquired)
        try:
            s_busy, _, body_busy = _http_request(
                f"{self.base_url}/api/backup",
                method="POST",
                headers={"X-PiScale-PIN": self.pin},
                body={},
            )
            self.assertEqual(s_busy, 409)
            self.assertIn("already in progress", json.loads(body_busy)["error"].lower())
        finally:
            self.state.backup_lock.release()

    def test_valid_pin_status_and_property_toggles(self) -> None:
        status, hdrs, body = _http_request(
            f"{self.base_url}/api/status",
            headers={"X-PiScale-PIN": self.pin},
        )
        self.assertEqual(status, 200)
        self.assertEqual(hdrs.get("X-Content-Type-Options"), "nosniff")
        data = json.loads(body)
        self.assertEqual(data["telemetry"]["tps"], 20.0)
        self.assertEqual(data["telemetry"]["temp_c"], 54.2)
        self.assertEqual(data["telemetry"]["ram_pct"], 50.0)
        self.assertEqual(data["telemetry"]["profile"], "vanilla-faithful")
        self.assertEqual(data["telemetry"]["governor"], "NOMINAL")
        self.assertEqual(data["telemetry"]["culprit_count"], 1)
        self.assertEqual(data["properties"]["pvp"], "true")

        # Toggle via Bearer auth as well
        s_post, _, b_post = _http_request(
            f"{self.base_url}/api/properties",
            method="POST",
            headers={"Authorization": f"Bearer {self.pin}"},
            body={"key": "pvp", "value": "false"},
        )
        self.assertEqual(s_post, 200)
        self.assertEqual(json.loads(b_post)["updated"], {"key": "pvp", "value": "false"})

        s_diff, _, _ = _http_request(
            f"{self.base_url}/api/properties",
            method="POST",
            headers={"X-PiScale-PIN": self.pin},
            body={"key": "difficulty", "value": "hard"},
        )
        self.assertEqual(s_diff, 200)
        props_text = (self.server_dir / "server.properties").read_text(encoding="utf-8")
        self.assertIn("# comment", props_text)
        self.assertIn("pvp=false", props_text)
        self.assertIn("difficulty=hard", props_text)
        self.assertIn("max-players=20", props_text)

        # Disallowed key & invalid value rejected
        s_bad_key, _, _ = _http_request(
            f"{self.base_url}/api/properties",
            method="POST",
            headers={"X-PiScale-PIN": self.pin},
            body={"key": "online-mode", "value": "false"},
        )
        self.assertEqual(s_bad_key, 400)
        s_bad_val, _, _ = _http_request(
            f"{self.base_url}/api/properties",
            method="POST",
            headers={"X-PiScale-PIN": self.pin},
            body={"key": "difficulty", "value": "nightmare"},
        )
        self.assertEqual(s_bad_val, 400)

    def test_cross_origin_post_rejected(self) -> None:
        s_origin, _, _ = _http_request(
            f"{self.base_url}/api/properties",
            method="POST",
            headers={"X-PiScale-PIN": self.pin, "Origin": "https://evil.example"},
            body={"key": "pvp", "value": "false"},
        )
        self.assertEqual(s_origin, 403)

        s_fetch, _, _ = _http_request(
            f"{self.base_url}/api/properties",
            method="POST",
            headers={"X-PiScale-PIN": self.pin, "Sec-Fetch-Site": "cross-site"},
            body={"key": "pvp", "value": "false"},
        )
        self.assertEqual(s_fetch, 403)

    def test_backup_endpoint(self) -> None:
        s, _, body = _http_request(
            f"{self.base_url}/api/backup",
            method="POST",
            headers={"X-PiScale-PIN": self.pin},
            body={},
        )
        self.assertEqual(s, 200)
        self.assertTrue(json.loads(body)["ok"])
        self.assertEqual(self.backup_calls, 1)

    def test_index_html_zero_external_cdns_and_no_innerhtml(self) -> None:
        status, hdrs, html = _http_request(f"{self.base_url}/")
        self.assertEqual(status, 200)
        self.assertIn("Content-Security-Policy", hdrs)
        self.assertNotIn("http://", html.lower())
        self.assertNotIn("https://", html.lower())
        self.assertNotIn("innerhtml", html.lower())
        self.assertNotIn("outerhtml", html.lower())
        self.assertNotIn("document.write", html.lower())
        self.assertIn("textContent", html)

    def test_non_loopback_requires_allow_lan_and_pin(self) -> None:
        with self.assertRaises(ValueError):
            ap.validate_bind_config("0.0.0.0", allow_lan=False, pin="longenough1")
        with self.assertRaises(ValueError):
            ap.validate_bind_config("0.0.0.0", allow_lan=True, pin=None)
        with self.assertRaises(ValueError):
            ap.validate_bind_config("0.0.0.0", allow_lan=True, pin="12345")
        self.assertEqual(
            ap.validate_bind_config("0.0.0.0", allow_lan=True, pin="123456"),
            "123456",
        )
        # Loopback auto-generates strong PIN when omitted
        generated = ap.validate_bind_config("127.0.0.1", allow_lan=False, pin=None)
        self.assertGreaterEqual(len(generated), 6)

    def test_rate_limiter_is_bounded(self) -> None:
        rl = ap.RateLimiter(max_attempts=5, lockout_seconds=60.0, max_tracked_ips=10)
        for i in range(50):
            rl.record_failure(f"192.0.2.{i}", now=float(i))
        self.assertLessEqual(len(rl), 10)

    def test_no_shell_true_in_admin_panel_source(self) -> None:
        import ast

        src = (LAUNCHER_DIR / "admin_panel.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                for kw in node.keywords:
                    if kw.arg == "shell" and isinstance(kw.value, ast.Constant):
                        self.assertFalse(kw.value.value, "Found shell=True call in admin_panel.py")


    def test_no_shell_true_in_admin_panel_source(self) -> None:
        import ast

        for py_name in ("admin_panel.py", "process_runner.py", "addon_manager.py"):
            src = (LAUNCHER_DIR / py_name).read_text(encoding="utf-8")
            tree = ast.parse(src)
            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    for kw in node.keywords:
                        if kw.arg == "shell" and isinstance(kw.value, ast.Constant):
                            self.assertFalse(kw.value.value, f"Found shell=True call in {py_name}")

    def test_power_endpoint_and_pin_file_and_lan_ip(self) -> None:
        import unittest.mock as mock

        lan_ip = ap.detect_lan_ip()
        self.assertTrue(lan_ip)

        pin_file = self.server_dir / "plugins" / "PiScaleMC" / ".remote-pin"
        p1 = ap.load_or_create_pin_file(pin_file)
        self.assertGreaterEqual(len(p1), ap.MIN_PIN_LENGTH)
        self.assertEqual(ap.load_or_create_pin_file(pin_file), p1)
        p2 = ap.load_or_create_pin_file(pin_file, force_rotate=True)
        self.assertNotEqual(p1, p2)

        # Unauthorized power call rejected
        s_unauth, _, _ = _http_request(
            f"{self.base_url}/api/power",
            method="POST",
            body={"action": "stop"},
        )
        self.assertEqual(s_unauth, 401)

        headers = {"X-PiScale-PIN": self.pin}
        with (
            mock.patch.object(self.state.procs, "start_server", return_value={"running": True, "mode": "server", "eco_mode": False}) as m_start,
            mock.patch.object(self.state.procs, "stop", return_value={"running": False, "mode": "idle"}) as m_stop,
            mock.patch.object(self.state.procs, "start_sleep_proxy", return_value={"running": True, "mode": "sleep-proxy"}) as m_sleep,
        ):
            s1, _, _ = _http_request(f"{self.base_url}/api/power", method="POST", headers=headers, body={"action": "start"})
            self.assertEqual(s1, 200)
            m_start.assert_called_with(eco_mode=False)

            s2, _, _ = _http_request(f"{self.base_url}/api/power", method="POST", headers=headers, body={"action": "start_eco"})
            self.assertEqual(s2, 200)
            m_start.assert_called_with(eco_mode=True)

            s3, _, _ = _http_request(f"{self.base_url}/api/power", method="POST", headers=headers, body={"action": "sleep"})
            self.assertEqual(s3, 200)
            self.assertEqual(m_sleep.call_count, 1)

            s4, _, _ = _http_request(f"{self.base_url}/api/power", method="POST", headers=headers, body={"action": "stop"})
            self.assertEqual(s4, 200)
            self.assertGreaterEqual(m_stop.call_count, 1)

            s5, _, b5 = _http_request(
                f"{self.base_url}/api/power",
                method="POST",
                headers=headers,
                body={"action": "set_idle_hibernate", "minutes": 15},
            )
            self.assertEqual(s5, 200)
            self.assertEqual(json.loads(b5)["process"]["idle_hibernate_minutes"], 15)
            self.state.procs.set_idle_hibernate(0)

            s_bad, _, _ = _http_request(
                f"{self.base_url}/api/power",
                method="POST",
                headers=headers,
                body={"action": "nuke"},
            )
            self.assertEqual(s_bad, 400)

    def test_idle_hibernate_watchdog_transitions_to_sleep_proxy(self) -> None:
        import time
        import unittest.mock as mock
        import process_runner as pr

        telemetry_path = self.server_dir / "plugins" / "PiScaleMC" / "telemetry.json"
        telemetry_path.write_text(json.dumps({"tps": 20.0, "players_online": 0}), encoding="utf-8")

        pm = pr.ProcessManager(
            self.server_dir,
            idle_hibernate_minutes=1,
            idle_poll_interval_sec=0.05,
            telemetry_path=telemetry_path,
        )
        try:
            fake_proc = mock.MagicMock()
            fake_proc.pid = 4242
            fake_proc.poll.return_value = None
            with pm._lock:
                pm._proc = fake_proc
                pm._mode = "server"
                pm._started_at = time.monotonic() - 120.0
                pm._empty_for_sec = 59.95
                pm._last_idle_check = time.monotonic() - 1.0

            with (
                mock.patch.object(pm, "stop") as m_stop,
                mock.patch.object(pm, "start_sleep_proxy") as m_sleep,
            ):
                deadline = time.monotonic() + 2.0
                while time.monotonic() < deadline and not m_sleep.called:
                    time.sleep(0.05)
                self.assertTrue(m_stop.called)
                self.assertTrue(m_sleep.called)
        finally:
            pm.shutdown(timeout=1.0)

    def test_read_players_online_supports_plugin_alias(self) -> None:
        import process_runner as pr

        telemetry_path = self.server_dir / "plugins" / "PiScaleMC" / "telemetry.json"
        telemetry_path.parent.mkdir(parents=True, exist_ok=True)
        telemetry_path.write_text(json.dumps({"tps": 20.0, "online_players": 0}), encoding="utf-8")
        self.assertEqual(pr._read_players_online(telemetry_path), 0)

        telemetry_path.write_text(json.dumps({"tps": 20.0, "online_players": 4}), encoding="utf-8")
        self.assertEqual(pr._read_players_online(telemetry_path), 4)

    def test_normalize_telemetry_supports_jvm_mb_and_active_profile(self) -> None:
        out = ap.normalize_telemetry({
            "tps": 20.0,
            "active_profile": "vanilla-faithful",
            "governor_state": "OPTIMAL",
            "jvm_mb": {"used": 1674, "total": 11264, "max": 11264},
        })
        self.assertEqual(out["profile"], "vanilla-faithful")
        self.assertEqual(out["governor"], "OPTIMAL")
        self.assertAlmostEqual(out["ram_pct"], 14.9, places=1)

        out_kb = ap.normalize_telemetry({
            "tps": 19.8,
            "memory_kb": {"used_percent": 22.34},
        })
        self.assertAlmostEqual(out_kb["ram_pct"], 22.3, places=1)

    def test_api_command_auth_and_idle_rejection(self) -> None:
        import unittest.mock as mock

        s_unauth, _, _ = _http_request(
            f"{self.base_url}/api/command",
            method="POST",
            body={"command": "list"},
        )
        self.assertEqual(s_unauth, 401)

        headers = {"X-PiScale-PIN": self.pin}
        s_idle, _, b_idle = _http_request(
            f"{self.base_url}/api/command",
            method="POST",
            headers=headers,
            body={"command": "list"},
        )
        self.assertEqual(s_idle, 400)
        self.assertIn("error", json.loads(b_idle))

        with mock.patch.object(self.state.procs, "send_command", return_value="whitelist on") as m_cmd:
            s_ok, _, b_ok = _http_request(
                f"{self.base_url}/api/command",
                method="POST",
                headers=headers,
                body={"command": "whitelist on"},
            )
        self.assertEqual(s_ok, 200)
        self.assertEqual(json.loads(b_ok), {"ok": True, "sent": "whitelist on"})
        m_cmd.assert_called_once_with("whitelist on")


if __name__ == "__main__":
    unittest.main()
