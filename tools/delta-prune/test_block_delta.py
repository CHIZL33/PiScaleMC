#!/usr/bin/env python3
"""Unit tests for PiScaleMC Beta PSBD v1 block-level seed-delta codec."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import block_delta as bd  # noqa: E402


class TestBlockDeltaCodec(unittest.TestCase):
    def test_pack_unpack_negative_and_high_y(self) -> None:
        packed = bd.pack_block_record(15, -64, 7, 4095)
        self.assertEqual(bd.unpack_block_record(packed), (15, -64, 7, 4095))

        packed_high = bd.pack_block_record(0, 320, 15, 0)
        self.assertEqual(bd.unpack_block_record(packed_high), (0, 320, 15, 0))

    def test_roundtrip_matches_java_fixture_layout(self) -> None:
        # Exact same logical fixture as BlockDeltaCodecTest.java
        snap = bd.BlockDeltaSnapshot(
            version=1,
            flags=0,
            world_seed=6465179236303867750,
            mc_data_version=4189,
            chunks={
                (0, -1): (
                    bd.BlockEdit(3, 64, 9, "minecraft:oak_planks"),
                    bd.BlockEdit(4, -58, 12, "minecraft:air"),
                ),
                (-2, 5): (
                    bd.BlockEdit(0, 120, 15, "minecraft:oak_planks"),
                ),
            },
        )
        encoded = bd.encode_block_delta(snap)
        self.assertTrue(encoded.startswith(b"PSBD"))
        # 26B header + palette(2+20 + 2+13) + 2*10B chunk headers + 3*4B blocks + 4B CRC32 = 99 bytes
        self.assertEqual(len(encoded), 26 + (2 + 20) + (2 + 13) + (2 * 10) + (3 * 4) + 4)

        decoded = bd.decode_block_delta(encoded)
        self.assertEqual(decoded.world_seed, 6465179236303867750)
        self.assertEqual(decoded.mc_data_version, 4189)
        self.assertEqual(decoded.total_blocks(), 3)
        self.assertEqual(decoded.chunks[(0, -1)][0].block_state, "minecraft:air")
        self.assertEqual(decoded.chunks[(0, -1)][1].block_state, "minecraft:oak_planks")
        self.assertEqual(decoded.chunks[(-2, 5)][0].block_state, "minecraft:oak_planks")

    def test_crc_corruption_rejected(self) -> None:
        snap = bd.BlockDeltaSnapshot(
            1, 0, 1234, 4189, {(0, 0): (bd.BlockEdit(1, 64, 1, "minecraft:stone"),)}
        )
        raw = bytearray(bd.encode_block_delta(snap))
        raw[10] ^= 0xFF
        with self.assertRaises(bd.CorruptBlockDeltaError):
            bd.decode_block_delta(bytes(raw))

    def test_bench_runs_and_beats_mca_for_sparse_edits(self) -> None:
        report = bd.benchmark_block_delta(chunk_count=100, blocks_per_chunk_levels=(1, 5, 20, 100))
        self.assertEqual(len(report["results"]), 4)
        for row in report["results"]:  # type: ignore[index]
            self.assertLess(row["pct_of_real_mca"], 10.0)


if __name__ == "__main__":
    unittest.main()
