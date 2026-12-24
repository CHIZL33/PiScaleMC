#!/usr/bin/env python3
"""PiScaleMC Beta: Block-Level Seed-Delta Codec (PSBD v1, zero dependencies).

Matches ``plugin/src/main/java/dev/piscalemc/beta/BlockDeltaCodec.java`` byte-for-byte.
Stores only exact changed blocks as compact 4-byte packed records relative to a world seed.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import struct
import time
import zlib
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

MAGIC = b"PSBD"
FORMAT_VERSION = 1
HEADER_STRUCT = struct.Struct(">4sHHqiHI")      # 26 bytes
PALETTE_LEN_STRUCT = struct.Struct(">H")        # 2 bytes
CHUNK_HEADER_STRUCT = struct.Struct(">iiH")     # 10 bytes
BLOCK_RECORD_STRUCT = struct.Struct(">I")       # 4 bytes
CRC_STRUCT = struct.Struct(">I")                # 4 bytes

MAX_PALETTE_SIZE = 4096
MIN_Y = -64
MAX_Y = 4031
MAX_BLOCK_STATE_BYTES = 512
MAX_UINT32 = 0xFFFF_FFFF
REAL_PAPER_1214_AVG_CHUNK_BYTES = 4515


class CorruptBlockDeltaError(ValueError):
    """Raised when a PSBD v1 payload fails structure or CRC32 verification."""


@dataclasses.dataclass(frozen=True)
class BlockEdit:
    local_x: int
    local_y: int
    local_z: int
    block_state: str

    def __post_init__(self) -> None:
        if not (0 <= self.local_x <= 15 and 0 <= self.local_z <= 15):
            raise ValueError(f"local_x/local_z must be 0..15, got ({self.local_x}, {self.local_z})")
        if not (MIN_Y <= self.local_y <= MAX_Y):
            raise ValueError(f"local_y out of range {MIN_Y}..{MAX_Y}: {self.local_y}")
        if not self.block_state:
            raise ValueError("block_state must not be empty")


@dataclasses.dataclass(frozen=True)
class BlockDeltaSnapshot:
    version: int
    flags: int
    world_seed: int
    mc_data_version: int
    chunks: Dict[Tuple[int, int], Tuple[BlockEdit, ...]]

    def total_blocks(self) -> int:
        return sum(len(edits) for edits in self.chunks.values())


def pack_block_record(local_x: int, local_y: int, local_z: int, palette_id: int) -> int:
    if not (0 <= local_x <= 15 and 0 <= local_z <= 15):
        raise ValueError("local_x/local_z must be 0..15")
    if not (MIN_Y <= local_y <= MAX_Y):
        raise ValueError(f"local_y out of range: {local_y}")
    if not (0 <= palette_id < MAX_PALETTE_SIZE):
        raise ValueError(f"palette_id out of range 0..4095: {palette_id}")
    return (
        ((local_x & 0xF) << 28)
        | ((local_z & 0xF) << 24)
        | (((local_y - MIN_Y) & 0xFFF) << 12)
        | (palette_id & 0xFFF)
    )


def unpack_block_record(packed: int) -> Tuple[int, int, int, int]:
    local_x = (packed >> 28) & 0xF
    local_z = (packed >> 24) & 0xF
    local_y = ((packed >> 12) & 0xFFF) + MIN_Y
    palette_id = packed & 0xFFF
    return (local_x, local_y, local_z, palette_id)


def encode_block_delta(snapshot: BlockDeltaSnapshot) -> bytes:
    """Encodes a BlockDeltaSnapshot into PSBD v1 binary format (big-endian)."""
    if snapshot.version != FORMAT_VERSION:
        raise ValueError(f"Unsupported PSBD version: {snapshot.version}")

    sorted_chunks = sorted(snapshot.chunks.items(), key=lambda item: (item[0][0], item[0][1]))
    palette_index: Dict[str, int] = {}
    palette_bytes: List[bytes] = []
    prepared_chunks: List[Tuple[int, int, List[BlockEdit]]] = []

    payload_size = HEADER_STRUCT.size
    for (cx, cz), edits_seq in sorted_chunks:
        edits = sorted(edits_seq, key=lambda e: (e.local_y, e.local_z, e.local_x))
        if len(edits) > 0xFFFF:
            raise ValueError(f"Chunk ({cx},{cz}) exceeds uint16 blockCount (65535)")
        for edit in edits:
            if edit.block_state not in palette_index:
                if len(palette_bytes) >= MAX_PALETTE_SIZE:
                    raise ValueError(f"Palette exceeds {MAX_PALETTE_SIZE} states")
                raw_state = edit.block_state.encode("utf-8")
                if len(raw_state) > MAX_BLOCK_STATE_BYTES:
                    raise ValueError(f"Block state exceeds {MAX_BLOCK_STATE_BYTES} bytes")
                palette_index[edit.block_state] = len(palette_bytes)
                palette_bytes.append(raw_state)
                payload_size += PALETTE_LEN_STRUCT.size + len(raw_state)
        payload_size += CHUNK_HEADER_STRUCT.size + (len(edits) * BLOCK_RECORD_STRUCT.size)
        prepared_chunks.append((cx, cz, edits))

    buf = bytearray(payload_size + CRC_STRUCT.size)
    HEADER_STRUCT.pack_into(
        buf,
        0,
        MAGIC,
        snapshot.version & 0xFFFF,
        snapshot.flags & 0xFFFF,
        snapshot.world_seed,
        snapshot.mc_data_version,
        len(palette_bytes),
        len(prepared_chunks),
    )
    pos = HEADER_STRUCT.size
    for raw_state in palette_bytes:
        state_len = len(raw_state)
        PALETTE_LEN_STRUCT.pack_into(buf, pos, state_len)
        pos += PALETTE_LEN_STRUCT.size
        buf[pos : pos + state_len] = raw_state
        pos += state_len

    pack_block = BLOCK_RECORD_STRUCT.pack_into
    for cx, cz, edits in prepared_chunks:
        CHUNK_HEADER_STRUCT.pack_into(buf, pos, cx, cz, len(edits))
        pos += CHUNK_HEADER_STRUCT.size
        for edit in edits:
            pid = palette_index[edit.block_state]
            packed = pack_block_record(edit.local_x, edit.local_y, edit.local_z, pid)
            pack_block(buf, pos, packed)
            pos += 4

    with memoryview(buf) as view:
        crc = zlib.crc32(view[:payload_size]) & MAX_UINT32
    CRC_STRUCT.pack_into(buf, payload_size, crc)
    return bytes(buf)


def decode_block_delta(data: bytes) -> BlockDeltaSnapshot:
    """Decodes and CRC32-verifies a PSBD v1 binary payload."""
    min_len = HEADER_STRUCT.size + CRC_STRUCT.size
    if len(data) < min_len:
        raise CorruptBlockDeltaError(f"PSBD truncated: length={len(data)} < {min_len}")

    payload_end = len(data) - CRC_STRUCT.size
    (stored_crc,) = CRC_STRUCT.unpack_from(data, payload_end)
    view = memoryview(data)
    try:
        computed_crc = zlib.crc32(view[:payload_end]) & MAX_UINT32
        if stored_crc != computed_crc:
            raise CorruptBlockDeltaError(
                f"PSBD CRC32 mismatch: expected 0x{computed_crc:08X}, got 0x{stored_crc:08X}"
            )

        magic, version, flags, world_seed, mc_data_version, palette_count, chunk_count = (
            HEADER_STRUCT.unpack_from(view, 0)
        )
        if magic != MAGIC:
            raise CorruptBlockDeltaError(f"Invalid magic header: {magic!r} (expected {MAGIC!r})")
        if version != FORMAT_VERSION:
            raise CorruptBlockDeltaError(f"Unsupported PSBD version: {version}")
        if palette_count > MAX_PALETTE_SIZE:
            raise CorruptBlockDeltaError(f"Palette exceeds max {MAX_PALETTE_SIZE}: {palette_count}")

        pos = HEADER_STRUCT.size
        palette: List[str] = []
        for _ in range(palette_count):
            if pos + 2 > payload_end:
                raise CorruptBlockDeltaError("Truncated palette entry length")
            (state_len,) = PALETTE_LEN_STRUCT.unpack_from(view, pos)
            pos += 2
            if state_len > MAX_BLOCK_STATE_BYTES or pos + state_len > payload_end:
                raise CorruptBlockDeltaError(f"Invalid palette byte length: {state_len}")
            palette.append(view[pos : pos + state_len].tobytes().decode("utf-8"))
            pos += state_len

        chunks: Dict[Tuple[int, int], Tuple[BlockEdit, ...]] = {}
        for _ in range(chunk_count):
            if pos + CHUNK_HEADER_STRUCT.size > payload_end:
                raise CorruptBlockDeltaError("Truncated chunk header")
            cx, cz, block_count = CHUNK_HEADER_STRUCT.unpack_from(view, pos)
            pos += CHUNK_HEADER_STRUCT.size
            records_end = pos + (block_count * 4)
            if records_end > payload_end:
                raise CorruptBlockDeltaError(f"Truncated block records for chunk ({cx},{cz})")
            edits: List[BlockEdit] = []
            for (packed,) in BLOCK_RECORD_STRUCT.iter_unpack(view[pos:records_end]):
                lx, ly, lz, pid = unpack_block_record(packed)
                if pid >= palette_count:
                    raise CorruptBlockDeltaError(f"Block references invalid palette_id: {pid}")
                edits.append(BlockEdit(lx, ly, lz, palette[pid]))
            pos = records_end
            chunks[(cx, cz)] = tuple(edits)

        if pos != payload_end:
            raise CorruptBlockDeltaError(f"Unexpected trailing bytes before CRC32: {payload_end - pos}")
    finally:
        view.release()

    return BlockDeltaSnapshot(
        version=version,
        flags=flags,
        world_seed=world_seed,
        mc_data_version=mc_data_version,
        chunks=chunks,
    )


def benchmark_block_delta(
    chunk_count: int = 500,
    blocks_per_chunk_levels: Sequence[int] = (1, 5, 20, 100),
    avg_mca_chunk_bytes: int = REAL_PAPER_1214_AVG_CHUNK_BYTES,
) -> Dict[str, object]:
    """Compares PSBD v1 size vs real Paper 1.21.4 average .mca chunk size."""
    palette_pool = [
        "minecraft:oak_planks",
        "minecraft:cobblestone",
        "minecraft:glass",
        "minecraft:torch",
        "minecraft:stone_bricks",
        "minecraft:chest",
        "minecraft:air",
        "minecraft:spruce_log",
    ]
    raw_total = chunk_count * avg_mca_chunk_bytes
    rows: List[Dict[str, object]] = []
    for bpc in blocks_per_chunk_levels:
        chunks: Dict[Tuple[int, int], Tuple[BlockEdit, ...]] = {}
        for c in range(chunk_count):
            cx = (c % 32) - 16
            cz = (c // 32) - 16
            edits = tuple(
                BlockEdit(
                    local_x=(b * 3 + c) % 16,
                    local_y=-60 + ((b * 7 + c) % 180),
                    local_z=(b * 5 + c) % 16,
                    block_state=palette_pool[(b + c) % len(palette_pool)],
                )
                for b in range(bpc)
            )
            chunks[(cx, cz)] = edits

        snap = BlockDeltaSnapshot(FORMAT_VERSION, 0, 6465179236303867750, 4189, chunks)
        t0 = time.perf_counter()
        encoded = encode_block_delta(snap)
        enc_ms = (time.perf_counter() - t0) * 1000.0
        t1 = time.perf_counter()
        decoded = decode_block_delta(encoded)
        dec_ms = (time.perf_counter() - t1) * 1000.0
        assert decoded.total_blocks() == chunk_count * bpc

        psbd_bytes = len(encoded)
        gzip_bytes = len(zlib.compress(encoded, level=6))
        rows.append(
            {
                "blocks_per_chunk": bpc,
                "total_blocks": chunk_count * bpc,
                "psbd_bytes": psbd_bytes,
                "psbd_gzip_bytes": gzip_bytes,
                "bytes_per_chunk_psbd": round(psbd_bytes / chunk_count, 2),
                "bytes_per_block_psbd": round(psbd_bytes / (chunk_count * bpc), 2),
                "pct_of_real_mca": round((psbd_bytes / raw_total) * 100.0, 3),
                "gzip_pct_of_real_mca": round((gzip_bytes / raw_total) * 100.0, 3),
                "savings_vs_mca_pct": round((1.0 - psbd_bytes / raw_total) * 100.0, 2),
                "encode_ms": round(enc_ms, 2),
                "decode_ms": round(dec_ms, 2),
            }
        )

    return {
        "chunk_count": chunk_count,
        "avg_mca_chunk_bytes": avg_mca_chunk_bytes,
        "baseline_mca_bytes": raw_total,
        "results": rows,
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="PiScaleMC Beta PSBD v1 block-delta CLI")
    sub = parser.add_subparsers(dest="command", required=True)
    p_bench = sub.add_parser("bench", help="Benchmark PSBD v1 size vs real Paper 1.21.4 .mca chunks")
    p_bench.add_argument("--chunks", type=int, default=500)
    p_bench.add_argument("--avg-mca-bytes", type=int, default=REAL_PAPER_1214_AVG_CHUNK_BYTES)
    args = parser.parse_args(argv)
    if args.command == "bench":
        print(json.dumps(benchmark_block_delta(args.chunks, avg_mca_chunk_bytes=args.avg_mca_bytes), indent=2))
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
