#!/usr/bin/env python3
"""Deterministic bedrock-floor filter for PiScaleMC block-level seed-delta scans.

In Minecraft 1.21+:
- Overworld (`minecraft:overworld`): `y == -64` is always bedrock in vanilla generation.
- Nether (`minecraft:the_nether`): `y == 0` (floor) and `y == 127` (ceiling) are always bedrock.
- End (`minecraft:the_end`): no full bedrock floor layer.

Because these planes are 100% deterministic from the world seed, block-level delta
trackers (`PSBD` v1 / v2) do not need to waste bytes recording unchanged bedrock at
those layers. Any edit that *replaces* bedrock (creative mode or bedrock-breaking
exploits, i.e., `block_state != "minecraft:bedrock"`) is KEPT so player-made Nether
roof holes and anomalies are never lost.

Honest tradeoff:
- Skipping unchanged bedrock saves bytes **only** in block-level delta formats
  (`PSBD` v1 / v2) and off-hours backups/syncs.
- Chunk-level Anvil (`.mca`) storage stays faster for live server reads unless
  paired with Paper/Purpur's `flat-bedrock` world config or whole-region Zstd.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Dict, FrozenSet, List, Sequence, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
import block_delta as bd  # noqa: E402

BEDROCK_STATE = "minecraft:bedrock"

# Immutable bedrock plane Y-levels guaranteed by vanilla 1.21+ worldgen.
GUARANTEED_BEDROCK_Y: Dict[str, FrozenSet[int]] = {
    "minecraft:overworld": frozenset({-64}),
    "world": frozenset({-64}),
    "minecraft:the_nether": frozenset({0, 127}),
    "world_nether": frozenset({0, 127}),
    "minecraft:the_end": frozenset(),
    "world_the_end": frozenset(),
}


def is_redundant_bedrock_edit(dimension: str, edit: bd.BlockEdit) -> bool:
    """Returns True when an edit merely re-records guaranteed vanilla bedrock."""
    if edit.block_state != BEDROCK_STATE:
        # Never drop bedrock-breaking changes (e.g., Nether roof holes -> air).
        return False
    planes = GUARANTEED_BEDROCK_Y.get(dimension.strip().lower(), frozenset())
    return edit.local_y in planes


def filter_redundant_bedrock(
    dimension: str,
    edits: Sequence[bd.BlockEdit],
) -> Tuple[List[bd.BlockEdit], int]:
    """Filters out unchanged guaranteed bedrock edits; returns (kept, dropped_count)."""
    kept: List[bd.BlockEdit] = []
    dropped = 0
    for edit in edits:
        if is_redundant_bedrock_edit(dimension, edit):
            dropped += 1
        else:
            kept.append(edit)
    return (kept, dropped)
