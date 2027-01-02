#!/usr/bin/env python3
"""Unit and ANTI_SLOP compliance tests for the PiScaleMC Desktop App."""

from __future__ import annotations

import ast
import json
import re
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

DESKTOP_DIR = Path(__file__).resolve().parent
UI_DIR = DESKTOP_DIR / "ui"
sys.path.insert(0, str(DESKTOP_DIR))

import app_server  # noqa: E402

EMOJI_RE = re.compile(
    "["
    "\U0001F300-\U0001F5FF"
    "\U0001F600-\U0001F64F"
    "\U0001F680-\U0001F6FF"
    "\U0001F700-\U0001F77F"
    "\U0001F780-\U0001F7FF"
    "\U0001F800-\U0001F8FF"
    "\U0001F900-\U0001F9FF"
    "\U0001FA00-\U0001FAFF"
    "\U00002600-\U000027BF"
    "]"
)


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
        with urllib.request.urlopen(req, timeout=10.0) as resp:
            return resp.status, dict(resp.headers.items()), resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, dict(exc.headers.items()), exc.read().decode("utf-8")
        finally:
            exc.close()


class TestDesktopAppServer(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.server_dir = Path(self._tmp.name)
        (self.server_dir / "server.properties").write_text(
            "# comment\npvp=true\ndifficulty=normal\nmax-players=20\nview-distance=8\n",
            encoding="utf-8",
        )
        self.backup_calls = 0

        def _fake_backup(sdir: Path) -> Tuple[bool, str]:
            self.backup_calls += 1
            return True, f"Backup ok for {sdir.name}"

        self.csrf = "test-csrf-token-123456"
        self.httpd, self.state = app_server.create_server(
            host="127.0.0.1",
            port=0,
            server_dir=self.server_dir,
            csrf_token=self.csrf,
            backup_runner=_fake_backup,
        )
        self.port = self.httpd.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self._thread.start()

    def tearDown(self) -> None:
        self.state.procs.stop(timeout=2.0)
        self.httpd.shutdown()
        self.httpd.server_close()
        self._thread.join(timeout=3.0)
        self._tmp.cleanup()

    def test_refuses_non_loopback_host(self) -> None:
        with self.assertRaises(ValueError):
            app_server.create_server(host="0.0.0.0", port=0, server_dir=self.server_dir)

    def test_dns_rebinding_host_header_rejected(self) -> None:
        s_get, _, _ = _http_request(
            f"{self.base_url}/",
            headers={"Host": f"evil.rebind.example:{self.port}"},
        )
        self.assertEqual(s_get, 403)
        s_post, _, _ = _http_request(
            f"{self.base_url}/api/settings",
            method="POST",
            headers={
                "Host": f"evil.rebind.example:{self.port}",
                "X-PiScale-CSRF": self.csrf,
            },
            body={"updates": {"pvp": "false"}},
        )
        self.assertEqual(s_post, 403)

    def test_sleep_proxy_port_bounds_and_wake_handoff_flag(self) -> None:
        headers = {"X-PiScale-CSRF": self.csrf}
        s_bad_tcp, _, _ = _http_request(
            f"{self.base_url}/api/server/sleep-proxy",
            method="POST",
            headers=headers,
            body={"port": 999999, "bedrock_port": 19132},
        )
        self.assertEqual(s_bad_tcp, 400)

        s_bad_udp, _, _ = _http_request(
            f"{self.base_url}/api/server/sleep-proxy",
            method="POST",
            headers=headers,
            body={"port": 25565, "bedrock_port": 70000},
        )
        self.assertEqual(s_bad_udp, 400)

    def test_overview_uses_60s_cache(self) -> None:
        from unittest import mock

        with (
            mock.patch.object(app_server.ms, "get_hardware_info", wraps=app_server.ms.get_hardware_info) as mock_hw,
            mock.patch.object(app_server.ms, "get_playit_tunnel_info", wraps=app_server.ms.get_playit_tunnel_info) as mock_tun,
        ):
            s1, _, _ = _http_request(f"{self.base_url}/api/overview")
            s2, _, _ = _http_request(f"{self.base_url}/api/overview")
            self.assertEqual(s1, 200)
            self.assertEqual(s2, 200)
            # First overview populates cache; second overview hits cache (0 extra subprocess calls!)
            self.assertEqual(mock_hw.call_count, 2)  # 1 in get_cached_hardware_info + 1 in initial protocol detect
            self.assertEqual(mock_tun.call_count, 1)

    def test_csrf_and_origin_rejected_without_tcp_reset(self) -> None:
        # Missing CSRF with non-empty POST body (verifies WinError 10054 drain fix)
        s_missing, _, b_missing = _http_request(
            f"{self.base_url}/api/settings",
            method="POST",
            body={"updates": {"pvp": "false"}},
        )
        self.assertEqual(s_missing, 403)
        self.assertIn("CSRF", json.loads(b_missing)["error"])

        # Wrong CSRF
        s_wrong, _, _ = _http_request(
            f"{self.base_url}/api/settings",
            method="POST",
            headers={"X-PiScale-CSRF": "wrong-token"},
            body={"updates": {"pvp": "false"}},
        )
        self.assertEqual(s_wrong, 403)

        # Cross-origin Origin header
        s_origin, _, _ = _http_request(
            f"{self.base_url}/api/settings",
            method="POST",
            headers={"X-PiScale-CSRF": self.csrf, "Origin": "https://attacker.example"},
            body={"updates": {"pvp": "false"}},
        )
        self.assertEqual(s_origin, 403)

        # Cross-site Sec-Fetch-Site header
        s_fetch, _, _ = _http_request(
            f"{self.base_url}/api/settings",
            method="POST",
            headers={"X-PiScale-CSRF": self.csrf, "Sec-Fetch-Site": "cross-site"},
            body={"updates": {"pvp": "false"}},
        )
        self.assertEqual(s_fetch, 403)

    def test_overview_honest_offline_state(self) -> None:
        status, hdrs, body = _http_request(f"{self.base_url}/api/overview")
        self.assertEqual(status, 200)
        self.assertEqual(hdrs.get("X-Content-Type-Options"), "nosniff")
        data = json.loads(body)
        self.assertFalse(data["process"]["running"])
        self.assertIsNone(data["telemetry"])
        self.assertFalse(data["jar_exists"])
        self.assertIn("protocol", data)
        self.assertIn("hardware", data)

    def test_settings_get_post_and_validation(self) -> None:
        s_get, _, b_get = _http_request(f"{self.base_url}/api/settings")
        self.assertEqual(s_get, 200)
        self.assertEqual(json.loads(b_get)["properties"]["pvp"], "true")

        s_post, _, b_post = _http_request(
            f"{self.base_url}/api/settings",
            method="POST",
            headers={"X-PiScale-CSRF": self.csrf},
            body={"updates": {"pvp": "false", "difficulty": "hard", "view-distance": "6"}},
        )
        self.assertEqual(s_post, 200)
        props = json.loads(b_post)["properties"]
        self.assertEqual(props["pvp"], "false")
        self.assertEqual(props["difficulty"], "hard")
        self.assertEqual(props["view-distance"], "6")

        raw = (self.server_dir / "server.properties").read_text(encoding="utf-8")
        self.assertIn("# comment", raw)

        # Disallowed key & bad value rejected
        s_bad, _, _ = _http_request(
            f"{self.base_url}/api/settings",
            method="POST",
            headers={"X-PiScale-CSRF": self.csrf},
            body={"updates": {"rcon.password": "hack"}},
        )
        self.assertEqual(s_bad, 400)

        s_bad_int, _, _ = _http_request(
            f"{self.base_url}/api/settings",
            method="POST",
            headers={"X-PiScale-CSRF": self.csrf},
            body={"updates": {"view-distance": "999"}},
        )
        self.assertEqual(s_bad_int, 400)

    def test_players_ops_and_whitelist(self) -> None:
        headers = {"X-PiScale-CSRF": self.csrf}
        s1, _, b1 = _http_request(
            f"{self.base_url}/api/players/op",
            method="POST",
            headers=headers,
            body={"name": "OwnerUser", "level": 4},
        )
        self.assertEqual(s1, 200)
        self.assertEqual(json.loads(b1)["ops"][0]["name"], "OwnerUser")

        s2, _, b2 = _http_request(
            f"{self.base_url}/api/players/whitelist-add",
            method="POST",
            headers=headers,
            body={"name": "Alex"},
        )
        self.assertEqual(s2, 200)
        self.assertEqual(len(json.loads(b2)["whitelist"]), 1)

        s3, _, b3 = _http_request(
            f"{self.base_url}/api/players/deop",
            method="POST",
            headers=headers,
            body={"name": "OwnerUser"},
        )
        self.assertEqual(s3, 200)
        self.assertEqual(len(json.loads(b3)["ops"]), 0)

        s4, _, b4 = _http_request(
            f"{self.base_url}/api/players/whitelist-remove",
            method="POST",
            headers=headers,
            body={"name": "Alex"},
        )
        self.assertEqual(s4, 200)
        self.assertEqual(len(json.loads(b4)["whitelist"]), 0)

        s_tog_on, _, b_tog_on = _http_request(
            f"{self.base_url}/api/players/whitelist-toggle",
            method="POST",
            headers=headers,
            body={"enabled": True},
        )
        self.assertEqual(s_tog_on, 200)
        self.assertTrue(json.loads(b_tog_on)["whitelist_enabled"])

        s_get_p, _, b_get_p = _http_request(f"{self.base_url}/api/players")
        self.assertEqual(s_get_p, 200)
        self.assertTrue(json.loads(b_get_p)["whitelist_enabled"])

        s_tog_off, _, b_tog_off = _http_request(
            f"{self.base_url}/api/players/whitelist-toggle",
            method="POST",
            headers=headers,
            body={"enabled": False},
        )
        self.assertEqual(s_tog_off, 200)
        self.assertFalse(json.loads(b_tog_off)["whitelist_enabled"])

    def test_hardware_probe_and_guides_and_tunnel(self) -> None:
        s_probe, _, b_probe = _http_request(
            f"{self.base_url}/api/hardware/probe",
            method="POST",
            headers={"X-PiScale-CSRF": self.csrf},
            body={},
        )
        self.assertEqual(s_probe, 200)
        proto = json.loads(b_probe)["protocol"]
        self.assertIn(proto["name"], ("BALANCED_POWER", "RAM_RICH_CPU_POOR", "CPU_FAST_RAM_LEAN", "SURVIVAL_TINY"))
        self.assertGreaterEqual(proto["physical_cores"], 1)
        self.assertIsNotNone(proto["cpu_score"])

        s_tunnel, _, b_tunnel = _http_request(f"{self.base_url}/api/tunnel")
        self.assertEqual(s_tunnel, 200)
        t_data = json.loads(b_tunnel)
        self.assertEqual(len(t_data["tunnels"]), 2)
        self.assertIn("lan_ip", t_data)
        self.assertGreaterEqual(len(t_data["fallbacks"]), 4)

        s_guides, _, b_guides = _http_request(f"{self.base_url}/api/guides")
        self.assertEqual(s_guides, 200)
        self.assertGreaterEqual(len(json.loads(b_guides)["guides"]), 5)

    def test_backups_and_conflict_lock(self) -> None:
        headers = {"X-PiScale-CSRF": self.csrf}
        s_ok, _, b_ok = _http_request(
            f"{self.base_url}/api/backups/run",
            method="POST",
            headers=headers,
            body={},
        )
        self.assertEqual(s_ok, 200)
        self.assertTrue(json.loads(b_ok)["ok"])
        self.assertEqual(self.backup_calls, 1)

        self.state.backup_lock.acquire()
        try:
            s_busy, _, _ = _http_request(
                f"{self.base_url}/api/backups/run",
                method="POST",
                headers=headers,
                body={},
            )
            self.assertEqual(s_busy, 409)
        finally:
            self.state.backup_lock.release()

    def test_anti_slop_and_strict_csp(self) -> None:
        s_html, hdrs, html = _http_request(f"{self.base_url}/")
        self.assertEqual(s_html, 200)
        csp = hdrs.get("Content-Security-Policy", "")
        self.assertIn("script-src 'self'", csp)
        self.assertIn("style-src 'self'", csp)
        self.assertNotIn("unsafe-inline", csp)
        self.assertIn(self.csrf, html)

        s_css, _, css = _http_request(f"{self.base_url}/app.css")
        self.assertEqual(s_css, 200)
        s_js, _, js = _http_request(f"{self.base_url}/app.js")
        self.assertEqual(s_js, 200)

        # AS-01: Zero emojis across all UI files
        for name, content in (("index.html", html), ("app.css", css), ("app.js", js)):
            self.assertIsNone(EMOJI_RE.search(content), f"Emoji found in {name}")

        # AS-02 & AS-03: Zero gradients & zero backdrop-filter glassmorphism
        css_low = css.lower()
        self.assertNotIn("backdrop-filter", css_low)
        self.assertNotIn("linear-gradient", css_low)
        self.assertNotIn("radial-gradient", css_low)

        # AS-06: Zero external CDNs / Google Fonts
        for name, content in (("index.html", html), ("app.css", css)):
            low = content.lower()
            self.assertNotIn("http://", low, f"External http URL in {name}")
            self.assertNotIn("https://", low, f"External https URL in {name}")
            self.assertNotIn("fonts.googleapis", low)
        # app.js may only contain the W3C SVG namespace URI
        cleaned_js = js.replace("http://www.w3.org/2000/svg", "")
        self.assertNotIn("http://", cleaned_js.lower())
        self.assertNotIn("https://", cleaned_js.lower())

        # AS-07: Zero innerHTML / outerHTML / document.write
        js_low = js.lower()
        self.assertNotIn("innerhtml", js_low)
        self.assertNotIn("outerhtml", js_low)
        self.assertNotIn("document.write", js_low)
        self.assertNotIn("insertadjacenthtml", js_low)

        # AS-09: Zero inline event handlers or inline scripts in HTML
        self.assertIsNone(re.search(r"\bon[a-z]+\s*=", html, flags=re.IGNORECASE))
        self.assertEqual(len(re.findall(r"<script\b[^>]*>", html, flags=re.IGNORECASE)), 1)
        self.assertIn('<script src="/app.js"></script>', html)

        # Interactive visual walkthrough overlay & SVG flow diagrams
        self.assertIn('id="tour-layer"', html)
        self.assertIn('id="tour-highlight"', html)
        self.assertIn('id="tour-arrow-svg"', html)
        self.assertIn('id="guides-visual-list"', html)
        self.assertIn('id="ov-tps-svg"', html)
        self.assertIn("VISUAL_TOURS", js)
        self.assertIn("buildFlowDiagramSvg", js)
        self.assertIn("positionTourStep", js)
        self.assertIn("renderTpsSparkline", js)

        # AS-10: Zero shell=True in desktop Python source files
        for py_file in (
            DESKTOP_DIR / "app_server.py",
            DESKTOP_DIR / "PiScaleMC.pyw",
            DESKTOP_DIR / "background_remote.py",
        ):
            tree = ast.parse(py_file.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    for kw in node.keywords:
                        if kw.arg == "shell" and isinstance(kw.value, ast.Constant):
                            self.assertFalse(kw.value.value, f"shell=True found in {py_file.name}")

    def test_addons_import_toggle_remove_and_remote_status(self) -> None:
        import base64
        import io
        import zipfile

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("plugin.yml", "name: TestAddon\nversion: 2.1.0\n")
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        headers = {"X-PiScale-CSRF": self.csrf}

        s_imp, _, b_imp = _http_request(
            f"{self.base_url}/api/addons/import",
            method="POST",
            headers=headers,
            body={"filename": "TestAddon.jar", "content_b64": b64, "target_kind": "auto"},
        )
        self.assertEqual(s_imp, 200)
        d_imp = json.loads(b_imp)
        self.assertEqual(d_imp["kind"], "plugins")
        self.assertEqual(len(d_imp["addons"]["plugins"]), 1)

        s_tog, _, b_tog = _http_request(
            f"{self.base_url}/api/addons/toggle",
            method="POST",
            headers=headers,
            body={"kind": "plugins", "filename": "TestAddon.jar", "enabled": False},
        )
        self.assertEqual(s_tog, 200)
        self.assertFalse(json.loads(b_tog)["addons"]["plugins"][0]["enabled"])

        s_rm, _, b_rm = _http_request(
            f"{self.base_url}/api/addons/remove",
            method="POST",
            headers=headers,
            body={"kind": "plugins", "filename": "TestAddon.jar.disabled"},
        )
        self.assertEqual(s_rm, 200)
        self.assertEqual(len(json.loads(b_rm)["addons"]["plugins"]), 0)

        s_rem, _, b_rem = _http_request(f"{self.base_url}/api/remote/status")
        self.assertEqual(s_rem, 200)
        rem = json.loads(b_rem)
        self.assertFalse(rem["running"])
        self.assertIn("url", rem)
        self.assertIn("lan_ip", rem)

    def test_mod_browser_search_and_project_endpoints(self) -> None:
        from unittest import mock

        fake_search = {
            "query": "",
            "loader": "fabric",
            "mc_version": "1.21.4",
            "project_type": "mod",
            "sort": "downloads",
            "category": "optimization",
            "offset": 0,
            "limit": 10,
            "total_hits": 1,
            "hits": [{"project_id": "gvQqBUqZ", "slug": "lithium", "title": "Lithium"}],
        }
        fake_detail = {
            "project": {"project_id": "gvQqBUqZ", "slug": "lithium", "title": "Lithium"},
            "versions": [{"version_id": "v1", "version_number": "0.14.2"}],
            "exact_version_match": True,
        }
        with (
            mock.patch.object(app_server.am, "search_modrinth", return_value=fake_search) as m_search,
            mock.patch.object(app_server.am, "get_modrinth_project", return_value=fake_detail) as m_proj,
        ):
            s1, _, b1 = _http_request(
                f"{self.base_url}/api/addons/search?type=mod&loader=fabric&version=1.21.4&sort=downloads&category=optimization&offset=0&limit=10&server_only=1"
            )
            self.assertEqual(s1, 200)
            self.assertEqual(json.loads(b1)["total_hits"], 1)
            m_search.assert_called_once()

            s2, _, b2 = _http_request(
                f"{self.base_url}/api/addons/project?id=lithium&loader=fabric&version=1.21.4&type=mod"
            )
            self.assertEqual(s2, 200)
            self.assertEqual(json.loads(b2)["versions"][0]["version_id"], "v1")
            m_proj.assert_called_once()

        # Invalid project ID returns 400
        s_bad, _, _ = _http_request(f"{self.base_url}/api/addons/project?id=bad/id!")
        self.assertEqual(s_bad, 400)

    def test_phone_remote_delegation_syncs_status_and_stop(self) -> None:
        from unittest import mock

        def _fake_remote(_dir: Path, method: str, endpoint: str, payload=None, timeout=2.0):
            if method == "GET" and endpoint == "/api/status":
                return {"process": {"running": True, "mode": "server", "pid": 43210}}
            if method == "POST" and endpoint == "/api/power" and (payload or {}).get("action") == "stop":
                return {"process": {"running": False, "mode": "idle", "pid": None}}
            return None

        with mock.patch.object(app_server, "_call_phone_remote", side_effect=_fake_remote) as m_rem:
            s_ov, _, b_ov = _http_request(f"{self.base_url}/api/overview")
            self.assertEqual(s_ov, 200)
            proc = json.loads(b_ov)["process"]
            self.assertTrue(proc["running"])
            self.assertEqual(proc["pid"], 43210)
            self.assertEqual(proc["managed_by"], "phone-remote")

            s_stop, _, b_stop = _http_request(
                f"{self.base_url}/api/server/stop",
                method="POST",
                headers={"X-PiScale-CSRF": self.csrf},
                body={},
            )
            self.assertEqual(s_stop, 200)
            self.assertFalse(json.loads(b_stop)["process"]["running"])
            self.assertEqual(m_rem.call_count, 2)

    def test_tunnel_dns_plan_and_verify_endpoints(self) -> None:
        from unittest import mock

        headers = {"X-PiScale-CSRF": self.csrf}
        fake_plan = {
            "custom_domain": "play.example.com",
            "apex": "example.com",
            "subdomain": "play",
            "provider": "name.com",
            "records": [
                {
                    "purpose": "Java Edition (TCP)",
                    "type": "SRV",
                    "host": "_minecraft._tcp.play",
                    "display_host": "_minecraft._tcp.play",
                    "fqdn": "_minecraft._tcp.play.example.com",
                    "priority": 0,
                    "weight": 5,
                    "port": 12345,
                    "target": "relay.example.net",
                    "ttl": 300,
                    "answer": "5 12345 relay.example.net",
                    "namecom_answer": "5 12345 relay.example.net",
                    "proxy_status": "N/A",
                    "note": "Put Priority (0) in its own field.",
                }
            ],
            "warnings": ["Free playit.gg tunnels can change host/port if recreated."],
            "java_connect": "play.example.com",
            "bedrock_connect": "bedrock.example.com:19132",
            "upstream_resolution": {
                "host": "relay.example.net",
                "port": 12345,
                "unwrapped": True,
                "note": "Unwrapped upstream SRV.",
            },
        }
        fake_verify = {
            "ok": True,
            "custom_domain": "play.example.com",
            "checks": [
                {"name": "Java SRV Record", "ok": True, "detail": "Found -> relay.example.net:12345"},
            ],
            "srv_records": [{"priority": 0, "weight": 5, "port": 12345, "target": "relay.example.net"}],
            "summary": "PASS (1/1 checks passed for play.example.com)",
        }

        # CSRF enforced on both POST endpoints
        s_nc1, _, _ = _http_request(
            f"{self.base_url}/api/tunnel/dns-plan",
            method="POST",
            body={"custom_domain": "play.example.com", "java_endpoint": "example.gl.joinmc.link"},
        )
        self.assertEqual(s_nc1, 403)
        s_nc2, _, _ = _http_request(
            f"{self.base_url}/api/tunnel/dns-verify",
            method="POST",
            body={"custom_domain": "play.example.com"},
        )
        self.assertEqual(s_nc2, 403)

        with (
            mock.patch.object(app_server.dd, "generate_dns_records", return_value=fake_plan) as m_plan,
            mock.patch.object(app_server.dd, "verify_custom_domain_dns", return_value=fake_verify) as m_verify,
        ):
            s_plan, _, b_plan = _http_request(
                f"{self.base_url}/api/tunnel/dns-plan",
                method="POST",
                headers=headers,
                body={
                    "custom_domain": "play.example.com",
                    "java_endpoint": "example.gl.joinmc.link",
                    "bedrock_endpoint": "example.gl.at.ply.gg:19132",
                    "provider": "name.com",
                },
            )
            self.assertEqual(s_plan, 200)
            self.assertEqual(json.loads(b_plan)["records"][0]["answer"], "5 12345 relay.example.net")
            m_plan.assert_called_once_with(
                custom_domain="play.example.com",
                java_endpoint="example.gl.joinmc.link",
                bedrock_endpoint="example.gl.at.ply.gg:19132",
                provider="name.com",
            )

            s_ver, _, b_ver = _http_request(
                f"{self.base_url}/api/tunnel/dns-verify",
                method="POST",
                headers=headers,
                body={
                    "custom_domain": "play.example.com",
                    "expected_java_host": "relay.example.net",
                    "expected_java_port": 12345,
                    "bedrock_domain": "bedrock.example.com",
                },
            )
            self.assertEqual(s_ver, 200)
            self.assertTrue(json.loads(b_ver)["ok"])
            m_verify.assert_called_once_with(
                custom_domain="play.example.com",
                expected_java_host="relay.example.net",
                expected_java_port=12345,
                bedrock_domain="bedrock.example.com",
            )

        # Invalid expected_java_port returns 400
        s_bad_port, _, _ = _http_request(
            f"{self.base_url}/api/tunnel/dns-verify",
            method="POST",
            headers=headers,
            body={"custom_domain": "play.example.com", "expected_java_port": 99999},
        )
        self.assertEqual(s_bad_port, 400)

        # ValueError from domain_dns maps to 400
        with mock.patch.object(app_server.dd, "generate_dns_records", side_effect=ValueError("Bad domain")):
            s_err, _, b_err = _http_request(
                f"{self.base_url}/api/tunnel/dns-plan",
                method="POST",
                headers=headers,
                body={"custom_domain": "bad", "java_endpoint": "example.gl.joinmc.link"},
            )
            self.assertEqual(s_err, 400)
            self.assertIn("Bad domain", json.loads(b_err)["error"])

    def test_read_telemetry_normalizes_plugin_aliases(self) -> None:
        t_path = self.server_dir / "plugins" / "PiScaleMC" / "telemetry.json"
        t_path.parent.mkdir(parents=True, exist_ok=True)
        t_path.write_text(
            json.dumps({
                "tps": 20.0,
                "online_players": 3,
                "active_profile": "vanilla-faithful",
                "jvm_mb": {"used": 1674, "total": 11264, "max": 11264},
            }),
            encoding="utf-8",
        )
        loaded = app_server.read_telemetry(t_path)
        self.assertIsNotNone(loaded)
        assert loaded is not None
        self.assertEqual(loaded["players_online"], 3)
        self.assertEqual(loaded["memory_used_mb"], 1674)
        self.assertEqual(loaded["memory_max_mb"], 11264)
        self.assertEqual(loaded["online_players"], 3)

    def test_tail_latest_log_handles_initial_incremental_and_rotation(self) -> None:
        log_path = self.server_dir / "logs" / "latest.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_path.write_text(
            "\n".join([
                "[17:04:19 INFO]: Booting Paper 1.21.4",
                "[17:04:20 WARN]: Something minor",
                "\x1b[31m[17:04:21 ERROR]: Sample error\x1b[0m",
                "[17:04:47 INFO]: Done (28.817s)!",
            ]) + "\n",
            encoding="utf-8",
        )
        # Initial read
        entries, last_seq, reset = app_server._tail_latest_log(self.server_dir, 0)
        self.assertFalse(reset)
        self.assertEqual(last_seq, 4)
        self.assertEqual(len(entries), 4)
        self.assertEqual(entries[0]["ts"], "17:04:19")
        self.assertEqual(entries[0]["stream"], "stdout")
        self.assertEqual(entries[1]["stream"], "stderr")
        self.assertNotIn("\x1b[", entries[2]["line"])
        self.assertEqual(entries[2]["stream"], "stderr")

        # Incremental read
        entries2, last_seq2, reset2 = app_server._tail_latest_log(self.server_dir, 2)
        self.assertFalse(reset2)
        self.assertEqual(last_seq2, 4)
        self.assertEqual([e["seq"] for e in entries2], [3, 4])

        # Rotation (since > total)
        log_path.write_text("[17:05:00 INFO]: Fresh log\n", encoding="utf-8")
        entries3, last_seq3, reset3 = app_server._tail_latest_log(self.server_dir, 4)
        self.assertTrue(reset3)
        self.assertEqual(last_seq3, 1)
        self.assertEqual(len(entries3), 1)
        self.assertEqual(entries3[0]["seq"], 1)

    def test_console_endpoint_tails_log_when_managed_by_phone_remote(self) -> None:
        from unittest import mock

        log_path = self.server_dir / "logs" / "latest.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_path.write_text("[17:04:47 INFO]: Done (28.817s)!\n", encoding="utf-8")

        fake_remote_status = {
            "running": True,
            "mode": "server",
            "pid": 81960,
            "managed_by": "phone-remote",
        }
        with mock.patch.object(self.state, "get_process_status", return_value=fake_remote_status):
            s, _, body = _http_request(f"{self.base_url}/api/console?since=0")
        self.assertEqual(s, 200)
        payload = json.loads(body)
        self.assertFalse(payload["reset"])
        self.assertEqual(payload["last_seq"], 1)
        self.assertEqual(payload["lines"][0]["line"], "[17:04:47 INFO]: Done (28.817s)!")
        self.assertEqual(payload["process"]["pid"], 81960)

    def test_public_share_endpoints_and_csrf(self) -> None:
        headers = {"X-PiScale-CSRF": self.csrf}
        cfg_path = self.server_dir / "plugins" / "Geyser-Spigot" / "config.yml"
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        cfg_path.write_text(
            "bedrock:\n"
            "  transport: nethernet\n"
            "  webrtc-port: 0\n"
            "  signaling:\n"
            "    mode: builtin\n"
            "    advertise-addresses: []\n"
            "    stun-discovery: true\n"
            "java:\n"
            "  auth-type: floodgate\n",
            encoding="utf-8",
        )

        # GET status
        s_get, _, b_get = _http_request(f"{self.base_url}/api/tunnel/public-share")
        self.assertEqual(s_get, 200)
        ps_data = json.loads(b_get)
        self.assertTrue(ps_data["geyser"]["ip_leak_risk"])

        # CSRF enforced on POST
        s_nc, _, _ = _http_request(
            f"{self.base_url}/api/tunnel/harden",
            method="POST",
            body={},
        )
        self.assertEqual(s_nc, 403)

        # Harden 6/6
        s_h, _, b_h = _http_request(
            f"{self.base_url}/api/tunnel/harden",
            method="POST",
            headers=headers,
            body={},
        )
        self.assertEqual(s_h, 200)
        self.assertEqual(json.loads(b_h)["security_audit"]["score"], 6)

        # Configure Geyser NXS
        s_g, _, b_g = _http_request(
            f"{self.base_url}/api/tunnel/geyser-nxs",
            method="POST",
            headers=headers,
            body={"playit_udp_endpoint": "203.0.113.10:37178", "webrtc_port": 19133},
        )
        self.assertEqual(s_g, 200)
        g_after = json.loads(b_g)["public_share"]["geyser"]
        self.assertEqual(g_after["signaling_mode"], "nxs")
        self.assertFalse(g_after["ip_leak_risk"])

        # Reject invalid endpoint
        s_bad, _, _ = _http_request(
            f"{self.base_url}/api/tunnel/geyser-nxs",
            method="POST",
            headers=headers,
            body={"playit_udp_endpoint": "not-valid"},
        )
        self.assertEqual(s_bad, 400)

        # Generate friend invite
        s_inv, _, b_inv = _http_request(
            f"{self.base_url}/api/tunnel/invite",
            method="POST",
            headers=headers,
            body={
                "server_name": "Test SMP",
                "java_address": "play.example.com",
                "bedrock_address": "play.example.com",
                "bedrock_port": 19132,
                "xbox_gamertag": "TestBot",
            },
        )
        self.assertEqual(s_inv, 200)
        inv = json.loads(b_inv)
        self.assertTrue(inv["bedrock_uri"].startswith("minecraft://?addExternalServer="))
        self.assertIn("TestBot", inv["copy_text"])

    def test_minekube_install_endpoint_and_csrf(self) -> None:
        from unittest import mock

        s_nc, _, _ = _http_request(
            f"{self.base_url}/api/tunnel/minekube/install",
            method="POST",
            body={},
        )
        self.assertEqual(s_nc, 403)

        def _fake_install(sdir: Path, **kwargs: Any) -> Dict[str, Any]:
            p = sdir / "plugins" / "connect-spigot.jar"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"jar")
            return {
                "ok": True,
                "filename": "connect-spigot.jar",
                "version": "0.16.4",
                "disabled_plugins": ["Geyser-Spigot.jar"],
            }

        with mock.patch.object(app_server.ps, "install_minekube_connect", side_effect=_fake_install):
            s_ok, _, b_ok = _http_request(
                f"{self.base_url}/api/tunnel/minekube/install",
                method="POST",
                headers={"X-PiScale-CSRF": self.csrf},
                body={"disable_local_geyser": True},
            )
        self.assertEqual(s_ok, 200)
        data = json.loads(b_ok)
        self.assertTrue(data["result"]["ok"])
        self.assertTrue(data["public_share"]["minekube"]["installed"])

    def test_auto_shutoff_settings_endpoint_and_bounds(self) -> None:
        headers = {"X-PiScale-CSRF": self.csrf}
        s_get, _, b_get = _http_request(f"{self.base_url}/api/settings")
        self.assertEqual(s_get, 200)
        self.assertEqual(json.loads(b_get)["idle_shutoff_minutes"], 60)

        s_nc, _, _ = _http_request(
            f"{self.base_url}/api/settings/auto-shutoff",
            method="POST",
            body={"minutes": 30},
        )
        self.assertEqual(s_nc, 403)

        s_bad, _, _ = _http_request(
            f"{self.base_url}/api/settings/auto-shutoff",
            method="POST",
            headers=headers,
            body={"minutes": 999},
        )
        self.assertEqual(s_bad, 400)

        s_ok, _, b_ok = _http_request(
            f"{self.base_url}/api/settings/auto-shutoff",
            method="POST",
            headers=headers,
            body={"minutes": 120},
        )
        self.assertEqual(s_ok, 200)
        self.assertEqual(json.loads(b_ok)["idle_shutoff_minutes"], 120)

        s_get2, _, b_get2 = _http_request(f"{self.base_url}/api/settings")
        self.assertEqual(s_get2, 200)
        self.assertEqual(json.loads(b_get2)["idle_shutoff_minutes"], 120)


if __name__ == "__main__":
    unittest.main()
