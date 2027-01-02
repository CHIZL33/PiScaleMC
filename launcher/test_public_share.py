#!/usr/bin/env python3
"""Unit tests for PiScaleMC 1-Click Zero-Install Public Setup helpers."""

from __future__ import annotations

import hashlib
import io
import json
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

LAUNCHER_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(LAUNCHER_DIR))

import public_share as ps  # noqa: E402


SAMPLE_GEYSER_CONFIG = """\
# Sample Geyser config
bedrock:
  address: 0.0.0.0
  port: 19132
  webrtc-port: 0
  transport: nethernet
  enable-proxy-protocol: true
  signaling:
    mode: builtin
    advertise-addresses: []
    stun-discovery: true
    nxs:
      token: ''
      endpoint: https://agent.warden.cloud
java:
  auth-type: floodgate
"""


class TestPublicShare(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.server_dir = Path(self._tmp.name)
        (self.server_dir / "server.properties").write_text(
            "online-mode=false\nwhite-list=false\nenable-rcon=true\n",
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_select_playit_asset_prefers_signed_and_cli(self) -> None:
        assets = [
            {"name": "playit-windows-x86_64.exe", "browser_download_url": "https://example.com/win.exe"},
            {"name": "playit-windows-x86_64-signed.exe", "browser_download_url": "https://example.com/win-s.exe"},
            {"name": "playit-linux-aarch64", "browser_download_url": "https://example.com/la64"},
            {"name": "playit-cli-linux-aarch64", "browser_download_url": "https://example.com/cli-la64"},
            {"name": "playit-macos-universal.tar.gz", "browser_download_url": "https://example.com/mac.tgz"},
        ]
        self.assertEqual(
            ps.select_playit_asset(assets, "win32", "AMD64")["name"],
            "playit-windows-x86_64-signed.exe",
        )
        self.assertEqual(
            ps.select_playit_asset(assets, "linux", "aarch64")["name"],
            "playit-cli-linux-aarch64",
        )
        self.assertEqual(
            ps.select_playit_asset(assets, "darwin", "arm64")["name"],
            "playit-macos-universal.tar.gz",
        )

    def test_install_playit_agent_mocked_and_tar_traversal_blocked(self) -> None:
        fake_release = {
            "tag_name": "v2.1.1",
            "assets": [
                {
                    "name": "playit-windows-x86_64-signed.exe",
                    "browser_download_url": "https://example.com/playit.exe",
                }
            ],
        }
        with (
            mock.patch.object(ps, "_http_get_json", return_value=fake_release),
            mock.patch.object(ps, "_http_download_bytes", return_value=b"MZfakeplayit"),
        ):
            res = ps.install_playit_agent(self.server_dir, platform_name="win32", machine="AMD64")
        self.assertTrue(res["ok"])
        self.assertEqual(res["version"], "v2.1.1")
        self.assertTrue(Path(res["path"]).is_file())

        # Unsafe tar.gz with '..' must be rejected
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tf:
            info = tarfile.TarInfo(name="../evil/playit")
            payload = b"bad"
            info.size = len(payload)
            tf.addfile(info, io.BytesIO(payload))
        with self.assertRaises(ValueError):
            ps._extract_playit_from_tar_gz(buf.getvalue(), self.server_dir / "playit")

    def test_install_mcxbox_broadcast_sha512_verification(self) -> None:
        jar_bytes = b"PK\x03\x04fake-mcxbox-jar"
        good_hash = hashlib.sha512(jar_bytes).hexdigest()
        versions = [
            {
                "version_number": "168",
                "loaders": ["geyser"],
                "files": [
                    {
                        "filename": "MCXboxBroadcastExtension.jar",
                        "url": "https://example.com/MCXboxBroadcastExtension.jar",
                        "primary": True,
                        "hashes": {"sha512": good_hash},
                    }
                ],
            }
        ]
        with (
            mock.patch.object(ps, "_http_get_json", return_value=versions),
            mock.patch.object(ps, "_http_download_bytes", return_value=jar_bytes),
        ):
            res = ps.install_mcxbox_broadcast(self.server_dir)
        self.assertTrue(res["ok"])
        self.assertEqual(res["filename"], "MCXboxBroadcastExtension.jar")
        self.assertTrue(Path(res["path"]).is_file())

        # Mismatched SHA-512 must raise ValueError and not leave a corrupt jar behind
        other_dir = self.server_dir / "bad_test"
        with (
            mock.patch.object(ps, "_http_get_json", return_value=versions),
            mock.patch.object(ps, "_http_download_bytes", return_value=b"TAMPERED"),
        ):
            with self.assertRaises(ValueError):
                ps.install_mcxbox_broadcast(other_dir)
        dest_bad = other_dir / "plugins" / "Geyser-Spigot" / "extensions" / "MCXboxBroadcastExtension.jar"
        self.assertFalse(dest_bad.exists())

    def test_configure_geyser_hidden_ip_creates_bak_and_preserves_floodgate(self) -> None:
        cfg_path = self.server_dir / "plugins" / "Geyser-Spigot" / "config.yml"
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        cfg_path.write_text(SAMPLE_GEYSER_CONFIG, encoding="utf-8")

        res = ps.configure_geyser_hidden_ip(self.server_dir, "203.0.113.10:37178", webrtc_port=19133)
        self.assertTrue(res["ok"])
        self.assertTrue(Path(res["backup"]).is_file())

        status = ps.read_geyser_nxs_status(self.server_dir)
        self.assertEqual(status["transport"], "both")
        self.assertEqual(status["webrtc_port"], 19133)
        self.assertEqual(status["signaling_mode"], "nxs")
        self.assertFalse(status["stun_discovery"])
        self.assertFalse(status["ip_leak_risk"])
        self.assertEqual(status["advertise_addresses"], ["203.0.113.10:37178"])
        self.assertEqual(status["auth_type"], "floodgate")
        self.assertIn("enable-proxy-protocol: false", cfg_path.read_text(encoding="utf-8"))

        with self.assertRaises(ValueError):
            ps.configure_geyser_hidden_ip(self.server_dir, "bad endpoint with spaces")
        with self.assertRaises(ValueError):
            ps.configure_geyser_hidden_ip(self.server_dir, "203.0.113.10:99999")

    def test_read_warden_operator_link_and_mcxbox_device_code(self) -> None:
        op_file = self.server_dir / "plugins" / "Geyser-Spigot" / "nethernet" / "operator-link.txt"
        op_file.parent.mkdir(parents=True, exist_ok=True)
        op_file.write_text("Claim here: https://panel.warden.cloud/claim/abc-123\n", encoding="utf-8")
        g_status = ps.read_geyser_nxs_status(self.server_dir)
        self.assertEqual(g_status["operator_link"], "https://panel.warden.cloud/claim/abc-123")

        log_file = self.server_dir / "logs" / "latest.log"
        log_file.parent.mkdir(parents=True, exist_ok=True)
        log_file.write_text(
            "[17:20:01 INFO]: [MCXboxBroadcast] Go to https://www.microsoft.com/link and enter the code AB12CD34\n",
            encoding="utf-8",
        )
        m_status = ps.read_mcxbox_status(self.server_dir)
        self.assertEqual(m_status["device_url"], "https://www.microsoft.com/link")
        self.assertEqual(m_status["device_code"], "AB12CD34")
        self.assertFalse(m_status["authenticated"])

    def test_enforce_public_hardening_reaches_six_of_six(self) -> None:
        audit = ps.enforce_public_hardening(self.server_dir)
        self.assertTrue(audit["safe"])
        self.assertEqual(audit["score"], 6)
        self.assertEqual(audit["max_score"], 6)

    def test_build_friend_invite_uri_and_html_escaping(self) -> None:
        inv = ps.build_friend_invite(
            server_name="Friends <SMP>",
            java_address="play.example.com",
            bedrock_address="play.example.com",
            bedrock_port=19132,
            xbox_gamertag="MyAltBot",
        )
        self.assertTrue(inv["ok"])
        self.assertEqual(
            inv["bedrock_uri"],
            "minecraft://?addExternalServer=Friends%20%3CSMP%3E|play.example.com:19132",
        )
        self.assertIn("Friends &lt;SMP&gt;", inv["invite_html"])
        self.assertNotIn("<SMP>", inv["invite_html"])
        self.assertIn("MyAltBot", inv["copy_text"])

    def test_parse_playit_line_extracts_claim_and_tunnels(self) -> None:
        st = {"claim_url": None, "tunnels": []}
        ps._parse_playit_line("Visit https://playit.gg/claim/deadbeef99 to claim agent", st)
        ps._parse_playit_line("tunnel ready: cool-server.gl.joinmc.link -> 127.0.0.1:25565", st)
        ps._parse_playit_line("udp tunnel: cool-bed.gl.at.ply.gg:37178 -> 127.0.0.1:19133", st)
        self.assertEqual(st["claim_url"], "https://playit.gg/claim/deadbeef99")
        self.assertIn("cool-server.gl.joinmc.link", st["tunnels"])
        self.assertIn("cool-bed.gl.at.ply.gg:37178", st["tunnels"])

    def test_install_minekube_connect_sha256_and_disables_geyser(self) -> None:
        jar_bytes = b"PK\x03\x04fake-connect-spigot"
        good_sha256 = hashlib.sha256(jar_bytes).hexdigest()
        release = {
            "tag_name": "0.16.4",
            "assets": [
                {
                    "name": "connect-spigot.jar",
                    "browser_download_url": "https://example.com/connect-spigot.jar",
                    "digest": f"sha256:{good_sha256}",
                }
            ],
        }
        plugins_dir = self.server_dir / "plugins"
        plugins_dir.mkdir(parents=True, exist_ok=True)
        (plugins_dir / "Geyser-Spigot.jar").write_bytes(b"geyser")
        (plugins_dir / "floodgate-spigot.jar").write_bytes(b"floodgate")
        (self.server_dir / "server.properties").write_text(
            "online-mode=true\nenforce-secure-profile=true\n",
            encoding="utf-8",
        )

        with (
            mock.patch.object(ps, "_http_get_json", return_value=release),
            mock.patch.object(ps, "_http_download_bytes", return_value=jar_bytes),
        ):
            res = ps.install_minekube_connect(
                self.server_dir,
                disable_local_geyser=True,
                endpoint_name="my-cool-smp",
            )
        self.assertTrue(res["ok"])
        self.assertEqual(res["version"], "0.16.4")
        self.assertEqual(sorted(res["disabled_plugins"]), ["Geyser-Spigot.jar", "floodgate-spigot.jar"])
        self.assertTrue((plugins_dir / "connect-spigot.jar").is_file())
        self.assertTrue((plugins_dir / "Geyser-Spigot.jar.disabled").is_file())
        self.assertTrue((plugins_dir / "floodgate-spigot.jar.disabled").is_file())
        self.assertIn("enforce-secure-profile=false", (self.server_dir / "server.properties").read_text(encoding="utf-8"))
        self.assertIn('name: "my-cool-smp"', (plugins_dir / "connect" / "config.yml").read_text(encoding="utf-8"))

        # SHA-256 mismatch must fail closed
        bad_dir = self.server_dir / "mk_bad"
        with (
            mock.patch.object(ps, "_http_get_json", return_value=release),
            mock.patch.object(ps, "_http_download_bytes", return_value=b"TAMPERED"),
        ):
            with self.assertRaises(ValueError):
                ps.install_minekube_connect(bad_dir)
        self.assertFalse((bad_dir / "plugins" / "connect-spigot.jar").exists())

    def test_read_minekube_status_parses_address_and_claim(self) -> None:
        plugins_dir = self.server_dir / "plugins"
        plugins_dir.mkdir(parents=True, exist_ok=True)
        (plugins_dir / "connect-spigot.jar").write_bytes(b"jar")
        (self.server_dir / "server.properties").write_text("enforce-secure-profile=false\n", encoding="utf-8")
        log_path = self.server_dir / "logs" / "latest.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_path.write_text(
            "[17:35:00 INFO]: [connect] Your public address: brave-wolf.play.minekube.net\n"
            "[17:35:01 INFO]: [connect] Manage endpoint: https://connect.minekube.com/endpoints/brave-wolf\n",
            encoding="utf-8",
        )
        st = ps.read_minekube_status(self.server_dir)
        self.assertTrue(st["installed"])
        self.assertTrue(st["connected"])
        self.assertTrue(st["secure_profile_ok"])
        self.assertFalse(st["geyser_conflict"])
        self.assertEqual(st["public_address"], "brave-wolf.play.minekube.net")
        self.assertEqual(st["claim_url"], "https://connect.minekube.com/endpoints/brave-wolf")

    def test_configure_piscale_connect_separates_secrets_and_disables_geyser(self) -> None:
        plugins_dir = self.server_dir / "plugins"
        plugins_dir.mkdir(parents=True, exist_ok=True)
        (plugins_dir / "Geyser-Spigot.jar").write_bytes(b"g")
        (self.server_dir / "server.properties").write_text("enforce-secure-profile=true\n", encoding="utf-8")

        with self.assertRaises(ValueError):
            ps.configure_piscale_connect(self.server_dir, "bad", relay_url="http://evil.example.com")

        res = ps.configure_piscale_connect(
            self.server_dir,
            "My-SMP",
            relay_url="https://relay.example.com",
            bearer_token="psc_tok_test_secret",
            enforcement="require",
            disable_local_geyser=True,
        )
        self.assertTrue(res["ok"])
        self.assertTrue(res["token_saved"])
        self.assertNotIn("psc_tok_test_secret", json.dumps(res))
        self.assertIn("Geyser-Spigot.jar", res["disabled_plugins"])
        self.assertTrue((plugins_dir / "Geyser-Spigot.jar.disabled").is_file())

        cfg_text = (plugins_dir / "PiScaleConnect" / "config.yml").read_text(encoding="utf-8")
        self.assertIn('endpoint: "my-smp"', cfg_text)
        self.assertIn('relay-url: "https://relay.example.com"', cfg_text)
        self.assertIn('enforcement: "require"', cfg_text)
        self.assertNotIn("psc_tok_test_secret", cfg_text)
        self.assertIn(
            "enforce-secure-profile=false",
            (self.server_dir / "server.properties").read_text(encoding="utf-8"),
        )

    def test_read_piscale_connect_status_distinguishes_auth_error(self) -> None:
        data_dir = self.server_dir / "plugins" / "PiScaleConnect"
        data_dir.mkdir(parents=True, exist_ok=True)
        (self.server_dir / "plugins" / "PiScaleConnect.jar").write_bytes(b"jar")
        (data_dir / "config.yml").write_text('endpoint: "my-smp"\n', encoding="utf-8")
        (data_dir / "token.json").write_text('{"token":"secret-value"}', encoding="utf-8")
        (data_dir / "status.json").write_text(
            json.dumps({
                "state": "AUTH_ERROR",
                "endpoint": "my-smp",
                "public_address": "my-smp.play.example.com",
                "custom_domains": ["play.example.com"],
                "last_error": "HTTP 401 token mismatch",
                "active_sessions": 0,
            }),
            encoding="utf-8",
        )
        st = ps.read_piscale_connect_status(self.server_dir)
        self.assertTrue(st["installed"])
        self.assertTrue(st["token_present"])
        self.assertFalse(st["connected"])
        self.assertTrue(st["auth_error"])
        self.assertEqual(st["state"], "AUTH_ERROR")
        self.assertEqual(st["last_error"], "HTTP 401 token mismatch")
        self.assertNotIn("secret-value", json.dumps(st))

        (data_dir / "status.json").write_text(
            json.dumps({"state": "CONNECTED", "endpoint": "my-smp", "active_sessions": 2}),
            encoding="utf-8",
        )
        st2 = ps.read_piscale_connect_status(self.server_dir)
        self.assertTrue(st2["connected"])
        self.assertFalse(st2["auth_error"])
        self.assertEqual(st2["active_sessions"], 2)


if __name__ == "__main__":
    unittest.main()
