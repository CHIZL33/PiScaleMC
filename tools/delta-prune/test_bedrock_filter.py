#!/usr/bin/env python3
"""Unit tests for deterministic bedrock-floor delta filtering."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bedrock_filter as bf  # noqa: E402
import block_delta as bd  # noqa: E402


class TestBedrockFilter(unittest.TestCase):
    def test_overworld_floor_bedrock_dropped_but_broken_kept(self) -> None:
        edits = [
            bd.BlockEdit(0, -64, 0, "minecraft:bedrock"),  # redundant floor -> drop
            bd.BlockEdit(1, -64, 0, "minecraft:air"),      # broken bedrock -> keep!
            bd.BlockEdit(2, -63, 0, "minecraft:bedrock"),  # randomized -63 -> keep!
            bd.BlockEdit(3, 64, 0, "minecraft:oak_planks"),
        ]
        kept, dropped = bf.filter_redundant_bedrock("world", edits)
        self.assertEqual(dropped, 1)
        self.assertEqual(len(kept), 3)
        self.assertIn(bd.BlockEdit(1, -64, 0, "minecraft:air"), kept)
        self.assertIn(bd.BlockEdit(2, -63, 0, "minecraft:bedrock"), kept)

    def test_nether_floor_and_roof_planes(self) -> None:
        edits = [
            bd.BlockEdit(0, 0, 0, "minecraft:bedrock"),    # drop
            bd.BlockEdit(0, 127, 0, "minecraft:bedrock"),  # drop
            bd.BlockEdit(0, 127, 1, "minecraft:air"),      # roof hole -> keep!
            bd.BlockEdit(0, 126, 0, "minecraft:bedrock"),  # random -> keep!
        ]
        kept, dropped = bf.filter_redundant_bedrock("world_nether", edits)
        self.assertEqual(dropped, 2)
        self.assertEqual(len(kept), 2)

    def test_end_dimension_keeps_all(self) -> None:
        edits = [bd.BlockEdit(0, -64, 0, "minecraft:bedrock")]
        kept, dropped = bf.filter_redundant_bedrock("world_the_end", edits)
        self.assertEqual(dropped, 0)
        self.assertEqual(kept, edits)


if __name__ == "__main__":
    unittest.main()
