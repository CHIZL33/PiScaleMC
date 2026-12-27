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


if __name__ == "__main__":
    unittest.main()
