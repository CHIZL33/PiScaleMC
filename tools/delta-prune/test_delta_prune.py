#!/usr/bin/env python3
"""Unit tests for PiScaleMC delta_prune.py CLI and binary PSDM codec."""

from __future__ import annotations

import io
import json
import os
import sys
import tarfile
import tempfile
import unittest
import zlib
from pathlib import Path
from typing import Dict, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
import delta_prune as dp  # noqa: E402


def build_synthetic_mca(chunks: Dict[Tuple[int, int], bytes]) -> bytes:
    """Builds a real Anvil .mca binary with 4KB location table + 4KB timestamp table."""
    locations = bytearray(dp.SECTOR_SIZE)
    timestamps = bytearray(dp.SECTOR_SIZE)
    body = bytearray()
    next_sector = 2

    for (local_x, local_z), payload in sorted(chunks.items()):
        assert 0 <= local_x < 32 and 0 <= local_z < 32
        # Prepend 4-byte length + 1-byte compression type (2 = zlib) like real Anvil chunks.
        compressed = zlib.compress(payload)
        chunk_blob = (len(compressed) + 1).to_bytes(4, "big") + b"\x02" + compressed
        pad = (-len(chunk_blob)) % dp.SECTOR_SIZE
        chunk_blob += b"\x00" * pad
        sector_count = len(chunk_blob) // dp.SECTOR_SIZE
        idx = local_x + (local_z * 32)
        loc_val = ((next_sector & 0x00FF_FFFF) << 8) | (sector_count & 0xFF)
        locations[idx * 4 : idx * 4 + 4] = loc_val.to_bytes(4, "big")
        timestamps[idx * 4 : idx * 4 + 4] = (1700000000 + idx).to_bytes(4, "big")
        body.extend(chunk_blob)
        next_sector += sector_count

    return bytes(locations + timestamps + body)


def make_sample_manifest(mc_data_version: int = 4082) -> dp.DeltaManifest:
    return dp.DeltaManifest(
        version=dp.FORMAT_VERSION,
        flags=0,
        world_name="world",
        world_seed=-1234567890123456789,
        mc_data_version=mc_data_version,
        snapshot_epoch_ms=1735000000000,
        entries=(
            dp.DirtyChunkEntry(chunk_x=0, chunk_z=0, reason_mask=0x0001, edit_count=4, last_modified_epoch_ms=1735000000100),
            dp.DirtyChunkEntry(chunk_x=5, chunk_z=3, reason_mask=0x0023, edit_count=19, last_modified_epoch_ms=1735000000200),
            dp.DirtyChunkEntry(chunk_x=-3, chunk_z=2, reason_mask=0x0004, edit_count=2, last_modified_epoch_ms=1735000000300),
        ),
    )


class TestPsdmCodec(unittest.TestCase):
    def test_roundtrip_and_sorting(self) -> None:
        manifest = make_sample_manifest()
        encoded = dp.encode_manifest(manifest)
        self.assertTrue(encoded.startswith(b"PSDM"))
        self.assertEqual(len(encoded), 32 + 2 + len(b"world") + (3 * 24) + 4)

        decoded = dp.decode_manifest(encoded)
        self.assertEqual(decoded.version, 1)
        self.assertEqual(decoded.world_name, "world")
        self.assertEqual(decoded.world_seed, -1234567890123456789)
        self.assertEqual(decoded.mc_data_version, 4082)
        self.assertEqual(len(decoded.entries), 3)
        # Sorted by (chunk_x, chunk_z): (-3,2), (0,0), (5,3)
        self.assertEqual([(e.chunk_x, e.chunk_z) for e in decoded.entries], [(-3, 2), (0, 0), (5, 3)])
        self.assertEqual(decoded.entries[2].reason_names(), ["BLOCK_PLACE", "BLOCK_BREAK", "BLOCK_ENTITY"])

    def test_crc_corruption_detected(self) -> None:
        encoded = bytearray(dp.encode_manifest(make_sample_manifest()))
        encoded[12] ^= 0xFF  # Flip a byte inside world_seed
        with self.assertRaises(dp.CorruptManifestError):
            dp.decode_manifest(bytes(encoded))

    def test_truncated_manifest_rejected(self) -> None:
        with self.assertRaises(dp.CorruptManifestError):
            dp.decode_manifest(b"PSDM\x00\x01")

    def test_bad_magic_rejected(self) -> None:
        raw = bytearray(dp.encode_manifest(make_sample_manifest()))
        raw[0:4] = b"NOPE"
        payload = bytes(raw[:-4])
        repaired = payload + dp.CRC_STRUCT.pack(zlib.crc32(payload) & dp.MAX_UINT32)
        with self.assertRaises(dp.CorruptManifestError):
            dp.decode_manifest(repaired)


class TestDeltaPruneCli(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.regions = self.root / "region"
        self.regions.mkdir()
        self.manifest = make_sample_manifest(mc_data_version=4082)
        self.manifest_path = self.root / "world.psdm"
        self.manifest_path.write_bytes(dp.encode_manifest(self.manifest))

        # r.0.0.mca has 2 dirty chunks (0,0) and (5,3) + 2 untouched chunks (1,0) and (10,10).
        (self.regions / "r.0.0.mca").write_bytes(
            build_synthetic_mca({
                (0, 0): b"dirty-spawn" * 50,
                (5, 3): b"dirty-base" * 50,
                (1, 0): b"untouched-a" * 50,
                (10, 10): b"untouched-b" * 50,
            })
        )
        # r.-1.0.mca has 1 dirty chunk (-3,2 => local 29,2) + 1 untouched chunk (0,0 => local -32,0).
        (self.regions / "r.-1.0.mca").write_bytes(
            build_synthetic_mca({
                (29, 2): b"dirty-west" * 50,
                (0, 0): b"untouched-west" * 50,
            })
        )
        # r.2.2.mca has ZERO dirty chunks (entire region reclaimable).
        (self.regions / "r.2.2.mca").write_bytes(
            build_synthetic_mca({
                (0, 0): b"explore-only-1" * 50,
                (1, 1): b"explore-only-2" * 50,
            })
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_inspect_counts_and_reclaimable(self) -> None:
        summary = dp.inspect_world(self.regions, self.manifest)
        self.assertEqual(summary["region_count"], 3)
        self.assertEqual(summary["total_populated_chunks"], 8)
        self.assertEqual(summary["total_dirty_chunks"], 3)
        self.assertEqual(summary["total_untouched_chunks"], 5)
        self.assertGreater(summary["total_reclaimable_bytes"], 0)

    def test_version_mismatch_guard_blocks_prune(self) -> None:
        with self.assertRaises(dp.VersionMismatchError):
            dp.prune_world(self.regions, self.manifest, expected_mc_version=3955, apply_changes=True)
        # All 3 region files must remain untouched on disk.
        self.assertEqual(len(list(self.regions.glob("*.mca"))), 3)

    def test_prune_dry_run_does_not_modify_files(self) -> None:
        sizes_before = {p.name: p.stat().st_size for p in self.regions.glob("*.mca")}
        result = dp.prune_world(self.regions, self.manifest, expected_mc_version=4082, apply_changes=False)
        self.assertEqual(result["mode"], "dry-run")
        self.assertEqual(result["files_deleted"], 1)
        self.assertEqual(result["files_rewritten"], 2)
        self.assertEqual(result["chunks_kept"], 3)
        self.assertEqual(result["chunks_pruned"], 5)
        sizes_after = {p.name: p.stat().st_size for p in self.regions.glob("*.mca")}
        self.assertEqual(sizes_before, sizes_after)

    def test_prune_apply_rewrites_and_deletes_empty_regions(self) -> None:
        result = dp.prune_world(self.regions, self.manifest, expected_mc_version=4082, apply_changes=True)
        self.assertEqual(result["mode"], "apply")
        self.assertFalse((self.regions / "r.2.2.mca").exists())
        self.assertTrue((self.regions / "r.0.0.mca").exists())
        self.assertTrue((self.regions / "r.-1.0.mca").exists())

        # Verify surviving chunks match dirty set exactly.
        r00_slots = dp.parse_mca_header((self.regions / "r.0.0.mca").read_bytes(), 0, 0)
        self.assertEqual({(s.chunk_x, s.chunk_z) for s in r00_slots}, {(0, 0), (5, 3)})
        rm10_slots = dp.parse_mca_header((self.regions / "r.-1.0.mca").read_bytes(), -1, 0)
        self.assertEqual({(s.chunk_x, s.chunk_z) for s in rm10_slots}, {(-3, 2)})

    def test_pack_creates_compact_seed_delta_archive(self) -> None:
        archive_path = self.root / "out" / "world-delta.tar.gz"
        result = dp.pack_delta_archive(self.regions, self.manifest_path, self.manifest, archive_path)
        self.assertTrue(archive_path.is_file())
        self.assertEqual(result["packed_regions"], 2)
        self.assertEqual(result["skipped_regions"], 1)
        self.assertEqual(result["packed_chunks"], 3)
        self.assertLess(result["delta_region_bytes"], result["raw_region_bytes"])

        with tarfile.open(archive_path, "r:gz") as tar:
            names = set(tar.getnames())
            self.assertIn("manifest/world.psdm", names)
            self.assertIn("region/r.0.0.mca", names)
            self.assertIn("region/r.-1.0.mca", names)
            self.assertNotIn("region/r.2.2.mca", names)
            self.assertIn("metadata.json", names)
            meta = json.loads(tar.extractfile("metadata.json").read().decode("utf-8"))
            self.assertEqual(meta["mc_data_version"], 4082)

    def test_report_markdown_output(self) -> None:
        out_md = self.root / "report.md"
        rc = dp.main([
            "report",
            "--manifest", str(self.manifest_path),
            "--regions", str(self.regions),
            "--format", "markdown",
            "--output", str(out_md),
        ])
        self.assertEqual(rc, 0)
        text = out_md.read_text(encoding="utf-8")
        self.assertIn("# PiScaleMC Delta Report", text)
        self.assertIn("r.0.0.mca", text)
        self.assertIn("r.2.2.mca", text)

    def test_restore_roundtrip_verifies_crc_and_regions(self) -> None:
        archive_path = self.root / "out" / "world-delta.tar.gz"
        dp.pack_delta_archive(self.regions, self.manifest_path, self.manifest, archive_path)
        restore_dir = self.root / "restored"
        result = dp.restore_delta_archive(archive_path, restore_dir, expected_mc_version=4082)
        self.assertEqual(result["manifests_verified"], 1)
        self.assertEqual(result["regions_restored"], 2)
        self.assertTrue(result["metadata_present"])
        self.assertTrue((restore_dir / "manifest" / "world.psdm").is_file())
        self.assertTrue((restore_dir / "region" / "r.0.0.mca").is_file())
        self.assertTrue((restore_dir / "region" / "r.-1.0.mca").is_file())
        restored_manifest = dp.read_manifest(restore_dir / "manifest" / "world.psdm")
        self.assertEqual(restored_manifest.mc_data_version, 4082)
        self.assertEqual(len(restored_manifest.entries), 3)

    def test_restore_rejects_path_traversal_and_symlink(self) -> None:
        traversal_archive = self.root / "evil-traversal.tar.gz"
        with tarfile.open(traversal_archive, "w:gz") as tar:
            data = dp.encode_manifest(self.manifest)
            info = tarfile.TarInfo(name="../escape.psdm")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        with self.assertRaises(dp.UnsafeArchiveError):
            dp.restore_delta_archive(traversal_archive, self.root / "restore-evil")

        symlink_archive = self.root / "evil-symlink.tar.gz"
        with tarfile.open(symlink_archive, "w:gz") as tar:
            info = tarfile.TarInfo(name="manifest/link.psdm")
            info.type = tarfile.SYMTYPE
            info.linkname = "/etc/passwd"
            tar.addfile(info)
        with self.assertRaises(dp.UnsafeArchiveError):
            dp.restore_delta_archive(symlink_archive, self.root / "restore-sym")

    def test_restore_rejects_corrupt_manifest_crc(self) -> None:
        corrupt_archive = self.root / "corrupt.tar.gz"
        bad_bytes = bytearray(dp.encode_manifest(self.manifest))
        bad_bytes[12] ^= 0xAA
        with tarfile.open(corrupt_archive, "w:gz") as tar:
            info = tarfile.TarInfo(name="manifest/world.psdm")
            info.size = len(bad_bytes)
            tar.addfile(info, io.BytesIO(bytes(bad_bytes)))
        with self.assertRaises(dp.CorruptManifestError):
            dp.restore_delta_archive(corrupt_archive, self.root / "restore-bad")

    def test_bench_reports_throughput_and_ratio(self) -> None:
        result = dp.benchmark_psdm(chunk_count=500, iterations=3, region_dir=self.regions)
        self.assertEqual(result["chunk_count"], 500)
        self.assertEqual(result["iterations"], 3)
        self.assertGreater(result["manifest_bytes"], 0)
        self.assertGreater(result["encode_chunks_per_sec"], 0)
        self.assertGreater(result["decode_chunks_per_sec"], 0)
        self.assertGreater(result["manifest_vs_raw_ratio"], 0)

        rc = dp.main(["bench", "--chunks", "200", "--iterations", "2"])
        self.assertEqual(rc, 0)

    def test_full_e2e_lifecycle_byte_preserves_dirty_chunks(self) -> None:
        """E2E: inspect -> pack -> prune --apply -> restore -> byte-verify payloads."""
        def extract_chunk_payloads(region_path: Path, rx: int, rz: int) -> Dict[Tuple[int, int], bytes]:
            raw = region_path.read_bytes()
            payloads: Dict[Tuple[int, int], bytes] = {}
            for slot in dp.parse_mca_header(raw, rx, rz):
                start = slot.byte_offset
                chunk_len = int.from_bytes(raw[start : start + 4], "big")
                compression = raw[start + 4]
                self.assertEqual(compression, 2)
                compressed = raw[start + 5 : start + 4 + chunk_len]
                payloads[(slot.chunk_x, slot.chunk_z)] = zlib.decompress(compressed)
            return payloads

        # Snapshot original dirty payloads before lifecycle.
        expected_r00 = extract_chunk_payloads(self.regions / "r.0.0.mca", 0, 0)
        expected_rm10 = extract_chunk_payloads(self.regions / "r.-1.0.mca", -1, 0)
        expected_dirty_bytes = {
            (0, 0): expected_r00[(0, 0)],
            (5, 3): expected_r00[(5, 3)],
            (-3, 2): expected_rm10[(-3, 2)],
        }

        # 1. inspect
        inspected = dp.inspect_world(self.regions, self.manifest)
        self.assertEqual(inspected["region_count"], 3)
        self.assertEqual(inspected["total_dirty_chunks"], 3)
        self.assertEqual(inspected["total_untouched_chunks"], 5)

        # 2. pack
        archive_path = self.root / "e2e" / "world-delta.tar.gz"
        packed = dp.pack_delta_archive(self.regions, self.manifest_path, self.manifest, archive_path)
        self.assertEqual(packed["packed_regions"], 2)
        self.assertEqual(packed["skipped_regions"], 1)
        self.assertEqual(packed["packed_chunks"], 3)

        # 3. prune --apply
        pruned = dp.prune_world(self.regions, self.manifest, expected_mc_version=4082, apply_changes=True)
        self.assertEqual(pruned["files_deleted"], 1)
        self.assertEqual(pruned["files_rewritten"], 2)
        self.assertEqual(pruned["chunks_kept"], 3)
        self.assertEqual(pruned["chunks_pruned"], 5)
        self.assertFalse((self.regions / "r.2.2.mca").exists())

        pruned_r00 = extract_chunk_payloads(self.regions / "r.0.0.mca", 0, 0)
        pruned_rm10 = extract_chunk_payloads(self.regions / "r.-1.0.mca", -1, 0)
        self.assertEqual(set(pruned_r00.keys()), {(0, 0), (5, 3)})
        self.assertEqual(set(pruned_rm10.keys()), {(-3, 2)})
        self.assertEqual(pruned_r00[(0, 0)], expected_dirty_bytes[(0, 0)])
        self.assertEqual(pruned_r00[(5, 3)], expected_dirty_bytes[(5, 3)])
        self.assertEqual(pruned_rm10[(-3, 2)], expected_dirty_bytes[(-3, 2)])

        # 4. restore into clean directory & byte-verify
        restore_dir = self.root / "e2e-restored"
        restored = dp.restore_delta_archive(archive_path, restore_dir, expected_mc_version=4082)
        self.assertEqual(restored["manifests_verified"], 1)
        self.assertEqual(restored["regions_restored"], 2)
        self.assertFalse((restore_dir / "region" / "r.2.2.mca").exists())

        restored_r00 = extract_chunk_payloads(restore_dir / "region" / "r.0.0.mca", 0, 0)
        restored_rm10 = extract_chunk_payloads(restore_dir / "region" / "r.-1.0.mca", -1, 0)
        self.assertEqual(set(restored_r00.keys()), {(0, 0), (5, 3)})
        self.assertEqual(set(restored_rm10.keys()), {(-3, 2)})
        self.assertEqual(restored_r00[(0, 0)], expected_dirty_bytes[(0, 0)])
        self.assertEqual(restored_r00[(5, 3)], expected_dirty_bytes[(5, 3)])
        self.assertEqual(restored_rm10[(-3, 2)], expected_dirty_bytes[(-3, 2)])


if __name__ == "__main__":
    unittest.main()
