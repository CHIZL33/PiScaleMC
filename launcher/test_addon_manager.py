#!/usr/bin/env python3
"""Unit tests for launcher/addon_manager.py."""

from __future__ import annotations

import hashlib
import io
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

LAUNCHER_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(LAUNCHER_DIR))

import addon_manager as am  # noqa: E402


def _make_zip_bytes(files: dict[str, bytes | str], symlinks: list[str] | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in files.items():
            raw = data.encode("utf-8") if isinstance(data, str) else data
            zf.writestr(name, raw)
        for link_name in symlinks or []:
            info = zipfile.ZipInfo(link_name)
            info.external_attr = (0o120777 << 16)
            zf.writestr(info, "/etc/passwd")
    return buf.getvalue()


class TestAddonManager(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.server_dir = Path(self._tmp.name)
        (self.server_dir / "server.properties").write_text("level-name=myworld\n", encoding="utf-8")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_import_paper_plugin_and_fabric_mod_auto_routing(self) -> None:
        plugin_jar = _make_zip_bytes({
            "plugin.yml": "name: CoolHelper\nversion: 1.4.0\ndescription: Helps players\n",
        })
        res_p = am.import_addon_bytes(self.server_dir, "CoolHelper.jar", plugin_jar)
        self.assertTrue(res_p["ok"])
        self.assertEqual(res_p["kind"], "plugins")
        self.assertEqual(res_p["loader"], "paper")
        self.assertTrue((self.server_dir / "plugins" / "CoolHelper.jar").is_file())

        fabric_jar = _make_zip_bytes({
            "fabric.mod.json": json.dumps({"id": "lithium", "name": "Lithium", "version": "0.14.2"}),
        })
        res_m = am.import_addon_bytes(self.server_dir, "lithium.jar", fabric_jar)
        self.assertTrue(res_m["ok"])
        self.assertEqual(res_m["kind"], "mods")
        self.assertEqual(res_m["loader"], "fabric")
        self.assertTrue((self.server_dir / "mods" / "lithium.jar").is_file())

        neoforge_jar = _make_zip_bytes({
            "META-INF/neoforge.mods.toml": 'modId = "ferritecore"\ndisplayName = "FerriteCore"\nversion = "7.0.0"\n',
        })
        res_nf = am.import_addon_bytes(self.server_dir, "ferritecore.jar", neoforge_jar)
        self.assertEqual(res_nf["kind"], "mods")
        self.assertEqual(res_nf["loader"], "neoforge")

        listing = am.list_addons(self.server_dir)
        self.assertEqual(len(listing["plugins"]), 1)
        self.assertEqual(len(listing["mods"]), 2)
        self.assertEqual(listing["world_name"], "myworld")

    def test_datapack_zip_routes_to_world_datapacks(self) -> None:
        dp_zip = _make_zip_bytes({
            "pack.mcmeta": json.dumps({"pack": {"pack_format": 61, "description": "Fast leaf decay"}}),
        })
        res = am.import_addon_bytes(self.server_dir, "fast-leaves.zip", dp_zip)
        self.assertEqual(res["kind"], "datapacks")
        self.assertTrue((self.server_dir / "myworld" / "datapacks" / "fast-leaves.zip").is_file())

    def test_toggle_and_remove_addon(self) -> None:
        plugin_jar = _make_zip_bytes({"paper-plugin.yml": "name: Spark\nversion: 1.10\n"})
        am.import_addon_bytes(self.server_dir, "spark.jar", plugin_jar)

        t1 = am.toggle_addon(self.server_dir, "plugins", "spark.jar", enabled=False)
        self.assertEqual(t1["filename"], "spark.jar.disabled")
        self.assertTrue((self.server_dir / "plugins" / "spark.jar.disabled").is_file())

        t2 = am.toggle_addon(self.server_dir, "plugins", "spark.jar.disabled", enabled=True)
        self.assertEqual(t2["filename"], "spark.jar")
        self.assertTrue((self.server_dir / "plugins" / "spark.jar").is_file())

        rm = am.remove_addon(self.server_dir, "plugins", "spark.jar")
        self.assertTrue(rm["ok"])
        self.assertFalse((self.server_dir / "plugins" / "spark.jar").exists())

    def test_rejects_bad_magic_and_path_traversal(self) -> None:
        with self.assertRaises(ValueError):
            am.import_addon_bytes(self.server_dir, "fake.jar", b"not a zip file")
        with self.assertRaises(ValueError):
            am.sanitize_filename("../evil.jar")
        with self.assertRaises(ValueError):
            am.sanitize_filename("dir/sub.jar")

    def test_mrpack_verified_download_and_skip_client_only(self) -> None:
        server_mod_bytes = _make_zip_bytes({
            "fabric.mod.json": json.dumps({"id": "lithium", "name": "Lithium", "version": "1.0"}),
        })
        sha512_ok = hashlib.sha512(server_mod_bytes).hexdigest()
        mrpack = _make_zip_bytes({
            "modrinth.index.json": json.dumps({
                "name": "Pi Friendly Pack",
                "versionId": "1.0.0",
                "dependencies": {"minecraft": "1.21.4", "fabric-loader": "0.16.9"},
                "files": [
                    {
                        "path": "mods/lithium.jar",
                        "env": {"client": "required", "server": "required"},
                        "hashes": {"sha512": sha512_ok},
                        "downloads": ["https://cdn.modrinth.com/data/lithium/lithium.jar"],
                    },
                    {
                        "path": "mods/sodium-client-only.jar",
                        "env": {"client": "required", "server": "unsupported"},
                        "hashes": {"sha512": "0" * 128},
                        "downloads": ["https://cdn.modrinth.com/data/sodium/sodium.jar"],
                    },
                ],
            }),
            "server-overrides/config/pack.txt": "hello=1\n",
        })

        def _fake_dl(url: str) -> bytes:
            self.assertIn("cdn.modrinth.com", url)
            return server_mod_bytes

        res = am.import_addon_bytes(self.server_dir, "pi-pack.mrpack", mrpack, download_fn=_fake_dl)
        self.assertTrue(res["ok"])
        self.assertEqual(res["imported_count"], 1)
        self.assertEqual(res["skipped_client_only"], 1)
        self.assertEqual(res["overrides_extracted"], 1)
        self.assertTrue((self.server_dir / "mods" / "lithium.jar").is_file())
        self.assertTrue((self.server_dir / "config" / "pack.txt").is_file())
        self.assertFalse((self.server_dir / "mods" / "sodium-client-only.jar").exists())

    def test_mrpack_rejects_traversal_and_symlinks(self) -> None:
        bad_traversal = _make_zip_bytes({
            "modrinth.index.json": json.dumps({"name": "Evil", "dependencies": {}, "files": []}),
            "overrides/../../pwned.txt": "nope",
        })
        with self.assertRaises(ValueError):
            am.import_addon_bytes(self.server_dir, "evil.mrpack", bad_traversal)

        bad_symlink = _make_zip_bytes(
            {"modrinth.index.json": json.dumps({"name": "Evil", "dependencies": {}, "files": []})},
            symlinks=["overrides/evil-link"],
        )
        with self.assertRaises(ValueError):
            am.import_addon_bytes(self.server_dir, "symlink.mrpack", bad_symlink)

    def test_curseforge_zip_extracts_overrides_with_note(self) -> None:
        cf_zip = _make_zip_bytes({
            "manifest.json": json.dumps({
                "name": "Test CF Pack",
                "version": "2.0",
                "minecraft": {"version": "1.21.4", "modLoaders": [{"id": "neoforge-21.4"}]},
                "files": [{"projectID": 123, "fileID": 456}],
            }),
            "overrides/config/cf.cfg": "enabled=true\n",
        })
        res = am.import_addon_bytes(self.server_dir, "cf-pack.zip", cf_zip)
        self.assertEqual(res["kind"], "curseforge_modpack")
        self.assertEqual(res["overrides_extracted"], 1)
        self.assertEqual(res["mod_count"], 1)
        self.assertTrue((self.server_dir / "config" / "cf.cfg").is_file())
        self.assertTrue(res["warnings"])

    def test_modrinth_search_and_install_sha512_verification(self) -> None:
        jar_bytes = _make_zip_bytes({"plugin.yml": "name: Chunky\nversion: 1.4.28\n"})
        good_sha = hashlib.sha512(jar_bytes).hexdigest()

        def _fake_fetch(url: str):
            if "/search?" in url:
                return {
                    "hits": [{
                        "project_id": "fALzjamp",
                        "slug": "chunky",
                        "title": "Chunky",
                        "description": "Pre-generates chunks",
                        "author": "pop4959",
                        "downloads": 5000000,
                        "project_type": "plugin",
                        "categories": ["paper", "folia"],
                    }]
                }
            return [{
                "files": [{
                    "primary": True,
                    "filename": "Chunky-1.4.28.jar",
                    "url": "https://cdn.modrinth.com/data/fALzjamp/Chunky-1.4.28.jar",
                    "hashes": {"sha512": good_sha},
                }]
            }]

        search = am.search_modrinth("chunky", loader="paper", mc_version="1.21.4", fetch_fn=_fake_fetch)
        self.assertEqual(len(search["hits"]), 1)
        self.assertEqual(search["hits"][0]["slug"], "chunky")

        inst = am.install_from_modrinth(
            self.server_dir,
            "chunky",
            loader="paper",
            mc_version="1.21.4",
            fetch_fn=_fake_fetch,
            download_fn=lambda _u: jar_bytes,
        )
        self.assertTrue(inst["sha512_verified"])
        self.assertTrue((self.server_dir / "plugins" / "Chunky-1.4.28.jar").is_file())

        # Tampered bytes MUST fail SHA-512 verification
        with self.assertRaises(ValueError):
            am.install_from_modrinth(
                self.server_dir,
                "chunky",
                loader="paper",
                mc_version="1.21.4",
                fetch_fn=_fake_fetch,
                download_fn=lambda _u: b"PK\x03\x04tampered",
            )

    def test_mod_browser_facets_project_detail_and_version_install(self) -> None:
        seen_urls: list[str] = []
        mod_bytes = _make_zip_bytes({"fabric.mod.json": json.dumps({"id": "lithium", "name": "Lithium", "version": "0.14.2"})})
        mod_sha = hashlib.sha512(mod_bytes).hexdigest()
        mrpack_bytes = _make_zip_bytes({
            "modrinth.index.json": json.dumps({
                "name": "Fast Server Pack",
                "versionId": "1.0",
                "dependencies": {"minecraft": "1.21.4", "fabric-loader": "0.16.9"},
                "files": [{
                    "path": "mods/lithium.jar",
                    "env": {"client": "required", "server": "required"},
                    "hashes": {"sha512": mod_sha},
                    "downloads": ["https://cdn.modrinth.com/data/lithium/lithium.jar"],
                }],
            }),
        })
        pack_sha = hashlib.sha512(mrpack_bytes).hexdigest()

        def _fake_fetch(url: str):
            seen_urls.append(url)
            if "/search?" in url:
                return {
                    "total_hits": 42,
                    "offset": 10,
                    "limit": 10,
                    "hits": [{
                        "project_id": "pack123",
                        "slug": "fast-pack",
                        "title": "Fast Pack",
                        "description": "Low-RAM Fabric pack",
                        "author": "tester",
                        "downloads": 12345,
                        "project_type": "modpack",
                        "categories": ["optimization"],
                        "server_side": "required",
                        "client_side": "optional",
                        "latest_version": "ver1",
                        "date_modified": "2027-01-01T00:00:00Z",
                    }],
                }
            if url.endswith("/version/ver99"):
                return {
                    "id": "ver99",
                    "files": [{
                        "primary": True,
                        "filename": "fast-pack-1.0.mrpack",
                        "url": "https://cdn.modrinth.com/data/pack123/fast-pack-1.0.mrpack",
                        "hashes": {"sha512": pack_sha},
                    }],
                }
            if url.endswith("/project/fast-pack"):
                return {
                    "id": "pack123",
                    "slug": "fast-pack",
                    "title": "Fast Pack",
                    "description": "Low-RAM Fabric pack",
                    "project_type": "modpack",
                    "server_side": "required",
                    "client_side": "optional",
                    "downloads": 12345,
                    "license": {"id": "MIT"},
                    "categories": ["optimization"],
                }
            if "/project/fast-pack/version" in url:
                if "game_versions=" in url:
                    return []  # trigger fallback to all versions
                return [{
                    "id": "ver99",
                    "version_number": "1.0.0",
                    "name": "Fast Pack 1.0",
                    "version_type": "release",
                    "game_versions": ["1.21.1"],
                    "loaders": ["fabric"],
                    "date_published": "2026-12-01T00:00:00Z",
                    "files": [{"primary": True, "filename": "fast-pack-1.0.mrpack", "size": 1024}],
                }]
            return {}

        res = am.search_modrinth(
            query="",
            loader="fabric",
            mc_version="1.21.4",
            limit=10,
            project_type="modpack",
            sort="updated",
            category="optimization",
            offset=10,
            server_only=True,
            fetch_fn=_fake_fetch,
        )
        self.assertEqual(res["total_hits"], 42)
        self.assertEqual(res["project_type"], "modpack")
        self.assertEqual(res["sort"], "updated")
        self.assertEqual(res["offset"], 10)
        self.assertIn("index=updated", seen_urls[0])
        self.assertIn("offset=10", seen_urls[0])
        self.assertIn("optimization", seen_urls[0])

        detail = am.get_modrinth_project("fast-pack", loader="fabric", mc_version="1.21.4", project_type="modpack", fetch_fn=_fake_fetch)
        self.assertEqual(detail["project"]["license"], "MIT")
        self.assertFalse(detail["exact_version_match"])
        self.assertEqual(detail["versions"][0]["version_id"], "ver99")

        def _fake_dl(url: str) -> bytes:
            return mrpack_bytes if url.endswith(".mrpack") else mod_bytes

        inst = am.install_from_modrinth(
            self.server_dir,
            "fast-pack",
            loader="fabric",
            mc_version="1.21.4",
            version_id="ver99",
            project_type="modpack",
            fetch_fn=_fake_fetch,
            download_fn=_fake_dl,
        )
        self.assertTrue(inst["sha512_verified"])
        self.assertEqual(inst["kind"], "modpack")
        self.assertEqual(inst["imported_count"], 1)
        self.assertTrue((self.server_dir / "mods" / "lithium.jar").is_file())


if __name__ == "__main__":
    unittest.main()
