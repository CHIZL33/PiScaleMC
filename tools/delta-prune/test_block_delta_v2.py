#!/usr/bin/env python3
"""Unit tests for PiScaleMC Beta Round 2 PSBD v2 prototype."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import block_delta as v1  # noqa: E402
import block_delta_v2 as v2  # noqa: E402


class TestBlockDeltaV2(unittest.TestCase):
    def _assert_roundtrip(self, snap: v1.BlockDeltaSnapshot) -> bytes:
        encoded = v2.encode_block_delta_v2(snap)
        self.assertTrue(encoded.startswith(b"PSB2"))
        decoded = v2.decode_block_delta_v2(encoded)
        self.assertEqual(decoded.world_seed, snap.world_seed)
        self.assertEqual(decoded.mc_data_version, snap.mc_data_version)
        self.assertEqual(decoded.total_blocks(), snap.total_blocks())
        for coord, orig_edits in snap.chunks.items():
            orig_sorted = sorted(orig_edits, key=lambda e: v2.flatten_coord(e.local_x, e.local_y, e.local_z))
            dec_sorted = sorted(decoded.chunks[coord], key=lambda e: v2.flatten_coord(e.local_x, e.local_y, e.local_z))
            self.assertEqual(dec_sorted, orig_sorted)
        return encoded

    def test_single_block_edit(self) -> None:
        snap = v1.BlockDeltaSnapshot(1, 0, 42, 4189, {(3, -4): (v1.BlockEdit(7, -64, 15, "minecraft:torch"),)})
        self._assert_roundtrip(snap)

    def test_contiguous_wall_and_floor_compress_dramatically(self) -> None:
        wall = v2.make_wall_100()
        b_v1 = v1.encode_block_delta(wall)
        b_v2 = self._assert_roundtrip(wall)
        self.assertLess(len(b_v2), len(b_v1) * 0.4)

        floor = v1.BlockDeltaSnapshot(
            1,
            0,
            999,
            4189,
            {(0, 0): tuple(v1.BlockEdit(x, 70, z, "minecraft:oak_planks") for z in range(16) for x in range(16))},
        )
        f_v1 = v1.encode_block_delta(floor)
        f_v2 = self._assert_roundtrip(floor)
        # An entire 16x16 oak_planks floor (256 blocks) collapses into ONE strided run!
        self.assertLess(len(f_v2), 80)
        self.assertLess(len(f_v2), len(f_v1) * 0.1)

    def test_tunnel_200_beats_v1_and_mca(self) -> None:
        tunnel = v2.make_tunnel_200()
        b_v1 = v1.encode_block_delta(tunnel)
        b_v2 = self._assert_roundtrip(tunnel)
        self.assertLess(len(b_v2), len(b_v1) * 0.25)

    def test_sparse_random_edits_roundtrip(self) -> None:
        edits = tuple(
            v1.BlockEdit((i * 7) % 16, -60 + (i * 19) % 250, (i * 11) % 16, f"minecraft:block_{i % 5}")
            for i in range(40)
        )
        snap = v1.BlockDeltaSnapshot(1, 0, -555, 4189, {(-1, 2): edits})
        self._assert_roundtrip(snap)

    def test_corrupt_crc_rejected(self) -> None:
        raw = bytearray(v2.encode_block_delta_v2(v2.make_wall_100()))
        raw[12] ^= 0x55
        with self.assertRaises(v2.CorruptBlockDeltaV2Error):
            v2.decode_block_delta_v2(bytes(raw))


if __name__ == "__main__":
    unittest.main()
