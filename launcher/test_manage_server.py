#!/usr/bin/env python3
"""Unit tests for PiScaleMC all-in-one launcher control panel."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

LAUNCHER_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(LAUNCHER_DIR))

import manage_server as ms  # noqa: E402


class TestManageServer(unittest.TestCase):
    def test_validate_username(self) -> None:
        self.assertEqual(ms.validate_username("  Steve_123 "), "Steve_123")
        for bad in ("", "ab", "a" * 17, "bad name", "bad;name", "../evil"):
            with self.assertRaises(ValueError):
                ms.validate_username(bad)

    def test_properties_update_preserves_comments(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "server.properties"
            p.write_text("# comment\npvp=true\ndifficulty=normal\n", encoding="utf-8")
            updated = ms.update_properties(p, {"pvp": "false", "max-players": "20"})
            self.assertEqual(updated["pvp"], "false")
            self.assertEqual(updated["max-players"], "20")
            text = p.read_text(encoding="utf-8")
            self.assertIn("# comment", text)
            self.assertIn("pvp=false", text)
            self.assertIn("difficulty=normal", text)
            self.assertIn("max-players=20", text)

    def test_ops_owner_admin_add_remove(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ops = Path(tmp) / "ops.json"
            ms.set_op_entry(ops, "OwnerUser", level=4)
            ms.set_op_entry(ops, "ModUser", level=3)
            data = json.loads(ops.read_text(encoding="utf-8"))
            self.assertEqual(len(data), 2)
            self.assertEqual(data[0]["level"], 4)
            self.assertEqual(data[1]["level"], 3)

            # Update existing role case-insensitively
            ms.set_op_entry(ops, "moduser", level=4)
            data = json.loads(ops.read_text(encoding="utf-8"))
            self.assertEqual(len(data), 2)
            self.assertEqual(data[1]["level"], 4)

            kept, removed = ms.remove_op_entry(ops, "OwnerUser")
            self.assertTrue(removed)
            self.assertEqual(len(kept), 1)
            _, removed2 = ms.remove_op_entry(ops, "Nobody")
            self.assertFalse(removed2)

    def test_whitelist_add_remove(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wl = Path(tmp) / "whitelist.json"
            ms.add_whitelist_entry(wl, "Alice")
            ms.add_whitelist_entry(wl, "alice")  # dedupe case-insensitively
            data = json.loads(wl.read_text(encoding="utf-8"))
            self.assertEqual(len(data), 1)
            kept, removed = ms.remove_whitelist_entry(wl, "ALICE")
            self.assertTrue(removed)
            self.assertEqual(len(kept), 0)

    def test_tutorials_and_heap_ladder(self) -> None:
        self.assertGreaterEqual(len(ms.list_tutorials()), 5)
        title, body = ms.get_tutorial("admins")  # type: ignore[misc]
        self.assertIn("Owner", title)
        self.assertIn("UUID", body)
        self.assertEqual(ms.recommended_heap(4096), "2G")
        self.assertEqual(ms.recommended_heap(8192), "5G")
        self.assertEqual(ms.recommended_heap(16384), "11G")
        self.assertEqual(ms.recommended_heap(32768), "12G")

    def test_verify_sha256_and_local_jar_priority(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            jar = root / "PiScaleMC-1.0.0.jar"
            jar.write_bytes(b"PK\x03\x04fakejarbytes")
            import hashlib
            digest = hashlib.sha256(jar.read_bytes()).hexdigest()
            self.assertTrue(ms.verify_sha256_file(jar, f"{digest}  PiScaleMC-1.0.0.jar\n"))
            self.assertFalse(ms.verify_sha256_file(jar, f"{'0' * 64}  PiScaleMC-1.0.0.jar\n"))

            res = ms.download_latest_release_jar(root / "out", search_roots=[root])
            self.assertEqual(res["status"], "local")
            self.assertEqual(res["jar_path"], str(jar))

    def test_download_offline_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            empty = Path(tmp) / "empty"
            empty.mkdir()
            res = ms.download_latest_release_jar(
                Path(tmp) / "out",
                search_roots=[empty],
                api_url="http://127.0.0.1:1/unreachable",
                timeout=1,
            )
            self.assertEqual(res["status"], "offline_fallback")
            self.assertIsNone(res["jar_path"])

    def test_cli_hardware_check_json(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(LAUNCHER_DIR / "manage_server.py"), "--hardware-check"],
            capture_output=True,
            text=True,
            check=True,
        )
        info = json.loads(proc.stdout)
        self.assertIn("os", info)
        self.assertIn("cpu_cores", info)
        self.assertIn("recommended_heap", info)
        self.assertIn("java_21_ok", info)

    def test_playit_tunnel_detection_and_instructions(self) -> None:
        # Linux without playit installed -> APT keyring instructions + 2-tunnel setup
        linux_info = ms.get_playit_tunnel_info(system="Linux", which_fn=lambda _: None)
        self.assertFalse(linux_info["installed"])
        self.assertIsNone(linux_info["playit_bin"])
        self.assertIn("apt", linux_info["install_cmd"].lower())
        self.assertIn("playit.gpg", linux_info["install_cmd"])
        linux_guide = ms.format_playit_guide(linux_info)
        self.assertIn("Java TCP 25565", linux_guide)
        self.assertIn("Bedrock UDP 19132", linux_guide)
        self.assertIn("NOT FOUND", linux_guide)

        # macOS with playit installed -> Homebrew/download method + FOUND binary
        mac_info = ms.get_playit_tunnel_info(system="Darwin", which_fn=lambda _: "/opt/homebrew/bin/playit")
        self.assertTrue(mac_info["installed"])
        self.assertEqual(mac_info["playit_bin"], "/opt/homebrew/bin/playit")
        self.assertIn("brew install playit", mac_info["install_cmd"])
        mac_guide = ms.format_playit_guide(mac_info)
        self.assertIn("FOUND (/opt/homebrew/bin/playit)", mac_guide)
        self.assertIn("Java TCP 25565", mac_guide)
        self.assertIn("Bedrock UDP 19132", mac_guide)

        # Windows without playit installed -> winget/download instructions
        win_info = ms.get_playit_tunnel_info(system="Windows", which_fn=lambda _: None)
        self.assertFalse(win_info["installed"])
        self.assertIn("winget install playit.gg", win_info["install_cmd"])
        self.assertIn("playit.gg/download", win_info["alt_hint"])
        self.assertEqual(len(win_info["tunnels"]), 2)
        self.assertEqual(win_info["tunnels"][0]["port"], 25565)
        self.assertEqual(win_info["tunnels"][1]["port"], 19132)

    def test_find_java_binary_prefers_portable_jre21(self) -> None:
        import platform as _platform
        from unittest import mock

        exe_name = "java.exe" if _platform.system() == "Windows" else "java"
        with tempfile.TemporaryDirectory() as tmp:
            sdir = Path(tmp)
            jre_bin = sdir / ".jre21" / "bin" / exe_name
            jre_bin.parent.mkdir(parents=True, exist_ok=True)
            jre_bin.write_bytes(b"fake-java")
            with mock.patch.object(ms.shutil, "which", return_value="/usr/bin/java-path"):
                found = ms.find_java_binary(sdir)
            self.assertEqual(found, str(jre_bin))

    def test_audit_server_security(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sdir = Path(tmp)
            prop_path = sdir / "server.properties"
            prop_path.write_text(
                "online-mode=true\nwhite-list=false\nenforce-whitelist=false\n"
                "enable-rcon=true\nenable-query=true\nhide-online-players=false\n",
                encoding="utf-8",
            )
            bad = ms.audit_server_security(sdir)
            self.assertFalse(bad["safe"])
            self.assertEqual(bad["score"], 1)
            self.assertEqual(bad["max_score"], 6)
            self.assertEqual(len(bad["checks"]), 6)

            ms.update_properties(prop_path, {
                "online-mode": "true",
                "white-list": "true",
                "enforce-whitelist": "true",
                "enable-rcon": "false",
                "enable-query": "false",
                "hide-online-players": "true",
            })
            good = ms.audit_server_security(sdir)
            self.assertTrue(good["safe"])
            self.assertEqual(good["score"], 6)
            self.assertEqual(good["max_score"], 6)


if __name__ == "__main__":
    unittest.main()
