#!/usr/bin/env python3
"""PiScaleMC Beta Round 2: PSBD v2 Block-Level Seed-Delta Prototype.

Encodes contiguous player builds (walls, floors, tunnels) using:
  1. Monotonic flattened local index: ((y + 64) << 8) | (z << 4) | x
  2. Unsigned LEB128 VarInt delta encoding between consecutive runs
  3. Strided Run-Length Encoding (RLE) for identical paletteId + constant stride
     (when run_len == 1, step varint is omitted)
  4. Trailing IEEE CRC-32 checksum over all preceding bytes

Standalone prototype — leaves PSDM v1 and PSBD v1 untouched.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import struct
import sys
import time
import zlib
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
import block_delta as v1  # noqa: E402

MAGIC_V2 = b"PSB2"
FORMAT_VERSION_V2 = 2
HEADER_STRUCT = struct.Struct(">4sHHqiHI")  # 26 bytes
PALETTE_LEN_STRUCT = struct.Struct(">H")    # 2 bytes
CHUNK_COORD_STRUCT = struct.Struct(">ii")   # 8 bytes
CRC_STRUCT = struct.Struct(">I")            # 4 bytes
MAX_UINT32 = 0xFFFF_FFFF
MIN_Y = v1.MIN_Y
MAX_Y = v1.MAX_Y
REAL_PAPER_1214_AVG_CHUNK_BYTES = v1.REAL_PAPER_1214_AVG_CHUNK_BYTES


class CorruptBlockDeltaV2Error(ValueError):
    """Raised when a PSBD v2 payload fails structural or CRC32 validation."""


def encode_varint(value: int, out: bytearray) -> None:
    if value < 0:
        raise ValueError(f"VarInt requires non-negative integer, got {value}")
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return


def decode_varint(buf: memoryview, pos: int, limit: int) -> Tuple[int, int]:
    shift = 0
    result = 0
    while True:
        if pos >= limit:
            raise CorruptBlockDeltaV2Error("Truncated VarInt")
        byte = buf[pos]
        pos += 1
        result |= (byte & 0x7F) << shift
        if (byte & 0x80) == 0:
            return (result, pos)
        shift += 7
        if shift > 63:
            raise CorruptBlockDeltaV2Error("VarInt overflow (>64 bits)")


def flatten_coord(local_x: int, local_y: int, local_z: int) -> int:
    return ((local_y - MIN_Y) << 8) | (local_z << 4) | local_x


def unflatten_coord(idx: int) -> Tuple[int, int, int]:
    local_x = idx & 0xF
    local_z = (idx >> 4) & 0xF
    local_y = (idx >> 8) + MIN_Y
    return (local_x, local_y, local_z)


def _group_into_strided_runs(
    items: List[Tuple[int, int]],
) -> List[Tuple[int, int, int, int]]:
    """Groups sorted (flat_idx, palette_id) into (start_idx, palette_id, run_len, step)."""
    if not items:
        return []
    runs: List[Tuple[int, int, int, int]] = []
    i = 0
    n = len(items)
    while i < n:
        start_idx, pid = items[i]
        if i + 1 < n and items[i + 1][1] == pid:
            step = items[i + 1][0] - start_idx
            run_len = 2
            last_idx = items[i + 1][0]
            j = i + 2
            while j < n and items[j][1] == pid and (items[j][0] - last_idx) == step:
                last_idx = items[j][0]
                run_len += 1
                j += 1
            runs.append((start_idx, pid, run_len, step))
            i = j
        else:
            runs.append((start_idx, pid, 1, 0))
            i += 1
    return runs


def encode_block_delta_v2(snapshot: v1.BlockDeltaSnapshot) -> bytes:
    """Encodes a BlockDeltaSnapshot into PSBD v2 (VarInt delta + strided RLE)."""
    sorted_chunks = sorted(snapshot.chunks.items(), key=lambda item: (item[0][0], item[0][1]))
    palette_index: Dict[str, int] = {}
    palette_bytes: List[bytes] = []
    chunk_payloads: List[bytearray] = []

    for (cx, cz), edits_seq in sorted_chunks:
        indexed: List[Tuple[int, int]] = []
        for edit in edits_seq:
            pid = palette_index.get(edit.block_state)
            if pid is None:
                raw_state = edit.block_state.encode("utf-8")
                pid = len(palette_bytes)
                palette_index[edit.block_state] = pid
                palette_bytes.append(raw_state)
            indexed.append((flatten_coord(edit.local_x, edit.local_y, edit.local_z), pid))
        indexed.sort(key=lambda pair: pair[0])

        runs = _group_into_strided_runs(indexed)
        c_buf = bytearray(CHUNK_COORD_STRUCT.pack(cx, cz))
        encode_varint(len(runs), c_buf)

        prev_idx = 0
        for start_idx, pid, run_len, step in runs:
            delta = start_idx - prev_idx
            encode_varint(delta, c_buf)
            encode_varint(pid, c_buf)
            encode_varint(run_len, c_buf)
            if run_len > 1:
                encode_varint(step, c_buf)
                prev_idx = start_idx + (run_len - 1) * step
            else:
                prev_idx = start_idx
        chunk_payloads.append(c_buf)

    buf = bytearray()
    buf.extend(
        HEADER_STRUCT.pack(
            MAGIC_V2,
            FORMAT_VERSION_V2,
            snapshot.flags & 0xFFFF,
            snapshot.world_seed,
            snapshot.mc_data_version,
            len(palette_bytes),
            len(chunk_payloads),
        )
    )
    for raw_state in palette_bytes:
        buf.extend(PALETTE_LEN_STRUCT.pack(len(raw_state)))
        buf.extend(raw_state)
    for c_buf in chunk_payloads:
        buf.extend(c_buf)

    crc = zlib.crc32(buf) & MAX_UINT32
    buf.extend(CRC_STRUCT.pack(crc))
    return bytes(buf)


def decode_block_delta_v2(data: bytes) -> v1.BlockDeltaSnapshot:
    """Decodes and CRC32-verifies a PSBD v2 binary payload."""
    min_len = HEADER_STRUCT.size + CRC_STRUCT.size
    if len(data) < min_len:
        raise CorruptBlockDeltaV2Error(f"PSB2 truncated: length={len(data)} < {min_len}")

    payload_end = len(data) - CRC_STRUCT.size
    (stored_crc,) = CRC_STRUCT.unpack_from(data, payload_end)
    view = memoryview(data)
    try:
        computed_crc = zlib.crc32(view[:payload_end]) & MAX_UINT32
        if stored_crc != computed_crc:
            raise CorruptBlockDeltaV2Error(
                f"PSB2 CRC32 mismatch: expected 0x{computed_crc:08X}, got 0x{stored_crc:08X}"
            )

        magic, version, flags, world_seed, mc_data_version, palette_count, chunk_count = (
            HEADER_STRUCT.unpack_from(view, 0)
        )
        if magic != MAGIC_V2:
            raise CorruptBlockDeltaV2Error(f"Invalid magic header: {magic!r} (expected {MAGIC_V2!r})")
        if version != FORMAT_VERSION_V2:
            raise CorruptBlockDeltaV2Error(f"Unsupported PSB2 version: {version}")

        pos = HEADER_STRUCT.size
        palette: List[str] = []
        for _ in range(palette_count):
            if pos + 2 > payload_end:
                raise CorruptBlockDeltaV2Error("Truncated palette length")
            (state_len,) = PALETTE_LEN_STRUCT.unpack_from(view, pos)
            pos += 2
            if pos + state_len > payload_end:
                raise CorruptBlockDeltaV2Error("Truncated palette entry")
            palette.append(view[pos : pos + state_len].tobytes().decode("utf-8"))
            pos += state_len

        chunks: Dict[Tuple[int, int], Tuple[v1.BlockEdit, ...]] = {}
        for _ in range(chunk_count):
            if pos + CHUNK_COORD_STRUCT.size > payload_end:
                raise CorruptBlockDeltaV2Error("Truncated chunk header")
            cx, cz = CHUNK_COORD_STRUCT.unpack_from(view, pos)
            pos += CHUNK_COORD_STRUCT.size
            run_count, pos = decode_varint(view, pos, payload_end)
            edits: List[v1.BlockEdit] = []
            prev_idx = 0
            for _ in range(run_count):
                delta, pos = decode_varint(view, pos, payload_end)
                pid, pos = decode_varint(view, pos, payload_end)
                run_len, pos = decode_varint(view, pos, payload_end)
                if pid >= palette_count:
                    raise CorruptBlockDeltaV2Error(f"Invalid palette_id: {pid}")
                if run_len == 0:
                    raise CorruptBlockDeltaV2Error("Invalid zero run_len")
                start_idx = prev_idx + delta
                step = 0
                if run_len > 1:
                    step, pos = decode_varint(view, pos, payload_end)
                state = palette[pid]
                for k in range(run_len):
                    idx = start_idx + (k * step)
                    lx, ly, lz = unflatten_coord(idx)
                    edits.append(v1.BlockEdit(lx, ly, lz, state))
                prev_idx = start_idx + ((run_len - 1) * step if run_len > 1 else 0)
            chunks[(cx, cz)] = tuple(edits)

        if pos != payload_end:
            raise CorruptBlockDeltaV2Error(f"Unexpected trailing bytes before CRC32: {payload_end - pos}")
    finally:
        view.release()

    return v1.BlockDeltaSnapshot(
        version=v1.FORMAT_VERSION,
        flags=flags,
        world_seed=world_seed,
        mc_data_version=mc_data_version,
        chunks=chunks,
    )


def make_wall_100() -> v1.BlockDeltaSnapshot:
    """100-block cobblestone wall (spanning 10x10 inside one chunk)."""
    edits = tuple(
        v1.BlockEdit(local_x=x, local_y=64 + y, local_z=3, block_state="minecraft:cobblestone")
        for y in range(10)
        for x in range(10)
    )
    return v1.BlockDeltaSnapshot(v1.FORMAT_VERSION, 0, 6465179236303867750, 4189, {(0, 0): edits})


def make_tunnel_200() -> v1.BlockDeltaSnapshot:
    """200-block air tunnel (2 wide x 2 tall x 50 long across 4 chunks)."""
    chunks: Dict[Tuple[int, int], List[v1.BlockEdit]] = {}
    for step in range(50):
        world_x = step
        cx = world_x >> 4
        lx = world_x & 15
        for z in (5, 6):
            for y in (64, 65):
                chunks.setdefault((cx, 0), []).append(v1.BlockEdit(lx, y, z, "minecraft:air"))
    return v1.BlockDeltaSnapshot(
        v1.FORMAT_VERSION,
        0,
        6465179236303867750,
        4189,
        {k: tuple(v) for k, v in chunks.items()},
    )


def _compare_case(name: str, snap: v1.BlockDeltaSnapshot) -> Dict[str, object]:
    t0 = time.perf_counter()
    b_v1 = v1.encode_block_delta(snap)
    v1_enc_ms = (time.perf_counter() - t0) * 1000.0
    t1 = time.perf_counter()
    b_v2 = encode_block_delta_v2(snap)
    v2_enc_ms = (time.perf_counter() - t1) * 1000.0

    # Sanity verify round-trip.
    dec = decode_block_delta_v2(b_v2)
    assert dec.total_blocks() == snap.total_blocks()

    mca_baseline = len(snap.chunks) * REAL_PAPER_1214_AVG_CHUNK_BYTES
    return {
        "scenario": name,
        "chunks": len(snap.chunks),
        "total_blocks": snap.total_blocks(),
        "mca_baseline_bytes": mca_baseline,
        "psbd_v1_bytes": len(b_v1),
        "psbd_v2_bytes": len(b_v2),
        "v2_bytes_per_block": round(len(b_v2) / max(1, snap.total_blocks()), 3),
        "v2_vs_v1_ratio": round(len(b_v2) / len(b_v1), 3),
        "v2_smaller_than_v1_pct": round((1.0 - len(b_v2) / len(b_v1)) * 100.0, 1),
        "v2_savings_vs_mca_pct": round((1.0 - len(b_v2) / mca_baseline) * 100.0, 2),
        "v1_encode_ms": round(v1_enc_ms, 3),
        "v2_encode_ms": round(v2_enc_ms, 3),
    }


def run_benchmark() -> Dict[str, object]:
    return {
        "avg_mca_chunk_bytes": REAL_PAPER_1214_AVG_CHUNK_BYTES,
        "scenarios": [
            _compare_case("cobblestone_wall_100", make_wall_100()),
            _compare_case("air_tunnel_200", make_tunnel_200()),
        ],
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="PiScaleMC PSBD v2 prototype benchmark")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("bench", help="Benchmark PSBD v2 vs PSBD v1 and real Paper 1.21.4 .mca")
    args = parser.parse_args(argv)
    if args.command == "bench":
        print(json.dumps(run_benchmark(), indent=2))
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
