#!/usr/bin/env python3
"""PiScaleMC Seed-Delta Pruning & Inspection CLI (zero external dependencies).

Parses binary ``.psdm`` delta manifests produced by ``DeltaManifestCodec.java``
(byte-for-byte compatible) and real Minecraft Anvil ``.mca`` region files to
identify dirty chunks (keep) vs untouched chunks (safe to prune or omit from
compact seed-delta backups).

Safety guard: ``prune`` requires ``--expected-mc-version`` matching the
manifest's Minecraft data version so upgrading Minecraft versions never
accidentally generates cliff seams on untouched chunks.
"""

from __future__ import annotations

import argparse
import dataclasses
import io
import json
import os
import re
import struct
import sys
import tarfile
import tempfile
import time
import zlib
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

# Binary manifest format constants — MUST match DeltaManifestCodec.java byte-for-byte.
MAGIC = b"PSDM"
FORMAT_VERSION = 1
HEADER_STRUCT = struct.Struct(">4sHHqiqI")  # 32 bytes
WORLD_NAME_LEN_STRUCT = struct.Struct(">H")  # 2 bytes
RECORD_STRUCT = struct.Struct(">iiHHIq")     # 24 bytes
CRC_STRUCT = struct.Struct(">I")             # 4 bytes
MAX_WORLD_NAME_BYTES = 1024
MAX_UINT32 = 0xFFFF_FFFF

# Anvil .mca constants.
SECTOR_SIZE = 4096
CHUNKS_PER_REGION_SIDE = 32
CHUNKS_PER_REGION = CHUNKS_PER_REGION_SIDE * CHUNKS_PER_REGION_SIDE  # 1024
REGION_HEADER_BYTES = SECTOR_SIZE * 2  # 4KB locations + 4KB timestamps
REGION_FILE_RE = re.compile(r"^r\.(-?\d+)\.(-?\d+)\.mca$")

# DirtyReason bitmask — MUST match DirtyReason.java.
DIRTY_REASONS: Dict[int, str] = {
    1 << 0: "BLOCK_PLACE",
    1 << 1: "BLOCK_BREAK",
    1 << 2: "EXPLOSION",
    1 << 3: "PISTON",
    1 << 4: "FLUID_FLOW",
    1 << 5: "BLOCK_ENTITY",
    1 << 6: "ENTITY_INTERACT",
    1 << 7: "MANUAL",
}


class CorruptManifestError(ValueError):
    """Raised when a .psdm manifest fails magic, structure, or CRC32 checks."""


class VersionMismatchError(RuntimeError):
    """Raised when --expected-mc-version does not match the manifest data version."""


class UnsafeArchiveError(ValueError):
    """Raised when a seed-delta archive contains unsafe paths or non-regular entries."""


@dataclasses.dataclass(frozen=True)
class DirtyChunkEntry:
    chunk_x: int
    chunk_z: int
    reason_mask: int
    edit_count: int
    last_modified_epoch_ms: int

    @property
    def region_coords(self) -> Tuple[int, int]:
        return (self.chunk_x >> 5, self.chunk_z >> 5)

    @property
    def local_coords(self) -> Tuple[int, int]:
        return (self.chunk_x & 31, self.chunk_z & 31)

    def reason_names(self) -> List[str]:
        return [name for bit, name in DIRTY_REASONS.items() if (self.reason_mask & bit) != 0]


@dataclasses.dataclass(frozen=True)
class DeltaManifest:
    version: int
    flags: int
    world_name: str
    world_seed: int
    mc_data_version: int
    snapshot_epoch_ms: int
    entries: Tuple[DirtyChunkEntry, ...]

    def dirty_coords(self) -> Set[Tuple[int, int]]:
        return {(e.chunk_x, e.chunk_z) for e in self.entries}

    def dirty_by_region(self) -> Dict[Tuple[int, int], List[DirtyChunkEntry]]:
        grouped: Dict[Tuple[int, int], List[DirtyChunkEntry]] = {}
        for entry in self.entries:
            grouped.setdefault(entry.region_coords, []).append(entry)
        return grouped


def decode_reason_mask(mask: int) -> List[str]:
    return [name for bit, name in DIRTY_REASONS.items() if (mask & bit) != 0]


def encode_manifest(manifest: DeltaManifest) -> bytes:
    """Encodes a DeltaManifest to PSDM binary format using a pre-allocated buffer."""
    world_bytes = manifest.world_name.encode("utf-8")
    world_len = len(world_bytes)
    if world_len > MAX_WORLD_NAME_BYTES:
        raise ValueError(f"world_name exceeds {MAX_WORLD_NAME_BYTES} UTF-8 bytes")

    sorted_entries = sorted(manifest.entries, key=lambda e: (e.chunk_x, e.chunk_z))
    record_count = len(sorted_entries)
    rec_size = RECORD_STRUCT.size
    header_size = HEADER_STRUCT.size
    name_len_size = WORLD_NAME_LEN_STRUCT.size
    payload_end = header_size + name_len_size + world_len + (record_count * rec_size)
    buf = bytearray(payload_end + CRC_STRUCT.size)

    HEADER_STRUCT.pack_into(
        buf,
        0,
        MAGIC,
        manifest.version & 0xFFFF,
        manifest.flags & 0xFFFF,
        manifest.world_seed,
        manifest.mc_data_version,
        manifest.snapshot_epoch_ms,
        record_count,
    )
    WORLD_NAME_LEN_STRUCT.pack_into(buf, header_size, world_len)
    name_start = header_size + name_len_size
    buf[name_start : name_start + world_len] = world_bytes

    pos = name_start + world_len
    pack_record = RECORD_STRUCT.pack_into
    for entry in sorted_entries:
        edit_count = entry.edit_count
        if edit_count < 0 or edit_count > MAX_UINT32:
            raise ValueError(f"edit_count out of uint32 range: {edit_count}")
        pack_record(
            buf,
            pos,
            entry.chunk_x,
            entry.chunk_z,
            entry.reason_mask & 0xFFFF,
            0,  # reserved
            edit_count,
            entry.last_modified_epoch_ms,
        )
        pos += rec_size

    with memoryview(buf) as view:
        crc = zlib.crc32(view[:payload_end]) & MAX_UINT32
    CRC_STRUCT.pack_into(buf, payload_end, crc)
    return bytes(buf)


def decode_manifest(data: bytes) -> DeltaManifest:
    """Decodes and CRC32-verifies a PSDM binary manifest with zero-copy slicing."""
    min_len = HEADER_STRUCT.size + WORLD_NAME_LEN_STRUCT.size + CRC_STRUCT.size
    data_len = len(data)
    if data_len < min_len:
        raise CorruptManifestError(f"Manifest truncated: length={data_len} < {min_len}")

    payload_end = data_len - CRC_STRUCT.size
    (stored_crc,) = CRC_STRUCT.unpack_from(data, payload_end)
    view = memoryview(data)
    try:
        computed_crc = zlib.crc32(view[:payload_end]) & MAX_UINT32
        if stored_crc != computed_crc:
            raise CorruptManifestError(
                f"CRC32 mismatch: expected 0x{computed_crc:08X}, got 0x{stored_crc:08X}"
            )

        magic, version, flags, world_seed, mc_data_version, snapshot_ms, record_count = (
            HEADER_STRUCT.unpack_from(view, 0)
        )
        if magic != MAGIC:
            raise CorruptManifestError(f"Invalid magic header: {magic!r} (expected {MAGIC!r})")
        if version != FORMAT_VERSION:
            raise CorruptManifestError(f"Unsupported PSDM format version: {version}")

        pos = HEADER_STRUCT.size
        (world_name_len,) = WORLD_NAME_LEN_STRUCT.unpack_from(view, pos)
        pos += WORLD_NAME_LEN_STRUCT.size
        if world_name_len > MAX_WORLD_NAME_BYTES or pos + world_name_len > payload_end:
            raise CorruptManifestError(f"Invalid world_name length: {world_name_len}")
        world_name = view[pos : pos + world_name_len].tobytes().decode("utf-8")
        pos += world_name_len

        remaining = payload_end - pos
        expected_bytes = record_count * RECORD_STRUCT.size
        if remaining != expected_bytes:
            raise CorruptManifestError(
                f"Record byte length mismatch: expected {expected_bytes}, got {remaining}"
            )

        entry_cls = DirtyChunkEntry
        entries = [
            entry_cls(cx, cz, mask, edits, ts)
            for cx, cz, mask, _reserved, edits, ts in RECORD_STRUCT.iter_unpack(
                view[pos:payload_end]
            )
        ]
    finally:
        view.release()

    return DeltaManifest(
        version=version,
        flags=flags,
        world_name=world_name,
        world_seed=world_seed,
        mc_data_version=mc_data_version,
        snapshot_epoch_ms=snapshot_ms,
        entries=tuple(entries),
    )


def read_manifest(path: Path) -> DeltaManifest:
    return decode_manifest(path.read_bytes())


def enforce_mc_version_guard(manifest: DeltaManifest, expected_mc_version: Optional[int]) -> None:
    if expected_mc_version is None:
        raise VersionMismatchError(
            "Safety guard: --expected-mc-version is required for prune operations "
            "to prevent cliff seams across Minecraft version upgrades."
        )
    if manifest.mc_data_version != expected_mc_version:
        raise VersionMismatchError(
            f"MC data version mismatch: manifest has {manifest.mc_data_version}, "
            f"but --expected-mc-version is {expected_mc_version}. Refusing to prune."
        )


@dataclasses.dataclass(frozen=True)
class ChunkSlot:
    local_x: int
    local_z: int
    chunk_x: int
    chunk_z: int
    sector_offset: int
    sector_count: int
    timestamp: int

    @property
    def index(self) -> int:
        return self.local_x + (self.local_z * CHUNKS_PER_REGION_SIDE)

    @property
    def byte_offset(self) -> int:
        return self.sector_offset * SECTOR_SIZE

    @property
    def byte_capacity(self) -> int:
        return self.sector_count * SECTOR_SIZE


@dataclasses.dataclass
class RegionStats:
    path: str
    region_x: int
    region_z: int
    file_size_bytes: int
    populated_chunks: int
    dirty_chunks: int
    untouched_chunks: int
    dirty_bytes: int
    untouched_bytes: int
    reclaimable_bytes: int


def parse_region_coords(path: Path) -> Optional[Tuple[int, int]]:
    match = REGION_FILE_RE.match(path.name)
    if not match:
        return None
    return (int(match.group(1)), int(match.group(2)))


def parse_mca_header(data: bytes, region_x: int, region_z: int) -> List[ChunkSlot]:
    """Parses the 8KB Anvil .mca header (1024 locations + 1024 timestamps)."""
    if len(data) < REGION_HEADER_BYTES:
        return []

    slots: List[ChunkSlot] = []
    for idx in range(CHUNKS_PER_REGION):
        loc_raw = int.from_bytes(data[idx * 4 : idx * 4 + 4], "big")
        sector_offset = (loc_raw >> 8) & 0x00FF_FFFF
        sector_count = loc_raw & 0xFF
        if sector_offset == 0 or sector_count == 0:
            continue
        ts_offset = SECTOR_SIZE + idx * 4
        timestamp = int.from_bytes(data[ts_offset : ts_offset + 4], "big")
        local_x = idx & 31
        local_z = idx >> 5
        chunk_x = (region_x << 5) + local_x
        chunk_z = (region_z << 5) + local_z
        slots.append(
            ChunkSlot(
                local_x=local_x,
                local_z=local_z,
                chunk_x=chunk_x,
                chunk_z=chunk_z,
                sector_offset=sector_offset,
                sector_count=sector_count,
                timestamp=timestamp,
            )
        )
    return slots


def iter_region_files(region_dir: Path) -> List[Tuple[Path, int, int]]:
    if not region_dir.is_dir():
        return []
    found: List[Tuple[Path, int, int]] = []
    for entry in sorted(region_dir.iterdir()):
        if not entry.is_file():
            continue
        coords = parse_region_coords(entry)
        if coords is not None:
            found.append((entry, coords[0], coords[1]))
    return found


def inspect_world(region_dir: Path, manifest: DeltaManifest) -> Dict[str, object]:
    dirty_set = manifest.dirty_coords()
    regions: List[RegionStats] = []
    total_file_bytes = 0
    total_populated = 0
    total_dirty = 0
    total_untouched = 0
    total_dirty_bytes = 0
    total_untouched_bytes = 0
    total_reclaimable = 0

    for path, rx, rz in iter_region_files(region_dir):
        # Only read the 8KB Anvil header table (locations + timestamps) — never full region files.
        file_size = path.stat().st_size
        with path.open("rb") as handle:
            header = handle.read(REGION_HEADER_BYTES)
        slots = parse_mca_header(header, rx, rz)
        r_dirty = 0
        r_untouched = 0
        r_dirty_bytes = 0
        r_untouched_bytes = 0
        for slot in slots:
            if (slot.chunk_x, slot.chunk_z) in dirty_set:
                r_dirty += 1
                r_dirty_bytes += slot.byte_capacity
            else:
                r_untouched += 1
                r_untouched_bytes += slot.byte_capacity

        # If zero chunks are dirty, the entire .mca file is reclaimable.
        reclaimable = file_size if r_dirty == 0 else r_untouched_bytes
        regions.append(
            RegionStats(
                path=str(path),
                region_x=rx,
                region_z=rz,
                file_size_bytes=file_size,
                populated_chunks=len(slots),
                dirty_chunks=r_dirty,
                untouched_chunks=r_untouched,
                dirty_bytes=r_dirty_bytes,
                untouched_bytes=r_untouched_bytes,
                reclaimable_bytes=reclaimable,
            )
        )
        total_file_bytes += file_size
        total_populated += len(slots)
        total_dirty += r_dirty
        total_untouched += r_untouched
        total_dirty_bytes += r_dirty_bytes
        total_untouched_bytes += r_untouched_bytes
        total_reclaimable += reclaimable

    reclaim_pct = (total_reclaimable / total_file_bytes * 100.0) if total_file_bytes > 0 else 0.0
    return {
        "world_name": manifest.world_name,
        "world_seed": manifest.world_seed,
        "mc_data_version": manifest.mc_data_version,
        "manifest_dirty_entries": len(manifest.entries),
        "region_count": len(regions),
        "total_file_bytes": total_file_bytes,
        "total_populated_chunks": total_populated,
        "total_dirty_chunks": total_dirty,
        "total_untouched_chunks": total_untouched,
        "total_dirty_bytes": total_dirty_bytes,
        "total_untouched_bytes": total_untouched_bytes,
        "total_reclaimable_bytes": total_reclaimable,
        "reclaimable_percent": round(reclaim_pct, 2),
        "regions": [dataclasses.asdict(r) for r in regions],
    }


def rebuild_mca_with_dirty_only(
    data: bytes, region_x: int, region_z: int, dirty_set: Set[Tuple[int, int]]
) -> Tuple[Optional[bytes], int, int]:
    """Rebuilds a region .mca retaining only dirty chunks (returns None if 0 dirty chunks remain)."""
    slots = parse_mca_header(data, region_x, region_z)
    kept_slots = [s for s in slots if (s.chunk_x, s.chunk_z) in dirty_set]
    removed_count = len(slots) - len(kept_slots)
    if not kept_slots:
        return (None, 0, removed_count)

    locations = bytearray(SECTOR_SIZE)
    timestamps = bytearray(SECTOR_SIZE)
    body = bytearray()
    next_sector = 2  # sectors 0 and 1 are header tables

    for slot in sorted(kept_slots, key=lambda s: s.index):
        start = slot.byte_offset
        end = start + slot.byte_capacity
        if end > len(data):
            continue
        chunk_bytes = data[start:end]
        sector_count = len(chunk_bytes) // SECTOR_SIZE
        if len(chunk_bytes) % SECTOR_SIZE != 0:
            pad = SECTOR_SIZE - (len(chunk_bytes) % SECTOR_SIZE)
            chunk_bytes += b"\x00" * pad
            sector_count += 1
        if sector_count > 255:
            raise ValueError(f"Chunk ({slot.chunk_x}, {slot.chunk_z}) exceeds 255 sectors")

        loc_val = ((next_sector & 0x00FF_FFFF) << 8) | (sector_count & 0xFF)
        locations[slot.index * 4 : slot.index * 4 + 4] = loc_val.to_bytes(4, "big")
        timestamps[slot.index * 4 : slot.index * 4 + 4] = slot.timestamp.to_bytes(4, "big")
        body.extend(chunk_bytes)
        next_sector += sector_count

    return (bytes(locations + timestamps + body), len(kept_slots), removed_count)


def _atomic_write_bytes(target: Path, payload: bytes) -> None:
    tmp_fd, tmp_name = tempfile.mkstemp(dir=str(target.parent), prefix=f".{target.name}.", suffix=".tmp")
    try:
        with os.fdopen(tmp_fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, target)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def prune_world(
    region_dir: Path,
    manifest: DeltaManifest,
    expected_mc_version: Optional[int],
    apply_changes: bool,
) -> Dict[str, object]:
    enforce_mc_version_guard(manifest, expected_mc_version)
    dirty_set = manifest.dirty_coords()

    files_deleted = 0
    files_rewritten = 0
    files_unchanged = 0
    chunks_kept = 0
    chunks_pruned = 0
    bytes_before = 0
    bytes_after = 0

    for path, rx, rz in iter_region_files(region_dir):
        raw = path.read_bytes()
        bytes_before += len(raw)
        rebuilt, kept, removed = rebuild_mca_with_dirty_only(raw, rx, rz, dirty_set)
        chunks_kept += kept
        chunks_pruned += removed

        if rebuilt is None:
            files_deleted += 1
            if apply_changes:
                path.unlink()
        elif removed > 0:
            files_rewritten += 1
            bytes_after += len(rebuilt)
            if apply_changes:
                _atomic_write_bytes(path, rebuilt)
        else:
            files_unchanged += 1
            bytes_after += len(raw)

    saved_bytes = bytes_before - bytes_after
    return {
        "mode": "apply" if apply_changes else "dry-run",
        "world_name": manifest.world_name,
        "mc_data_version": manifest.mc_data_version,
        "files_deleted": files_deleted,
        "files_rewritten": files_rewritten,
        "files_unchanged": files_unchanged,
        "chunks_kept": chunks_kept,
        "chunks_pruned": chunks_pruned,
        "bytes_before": bytes_before,
        "bytes_after": bytes_after,
        "bytes_saved": saved_bytes,
    }


def pack_delta_archive(
    region_dir: Path, manifest_path: Path, manifest: DeltaManifest, output_archive: Path
) -> Dict[str, object]:
    """Creates a compact .tar.gz containing the .psdm manifest + dirty-only .mca regions."""
    dirty_set = manifest.dirty_coords()
    output_archive.parent.mkdir(parents=True, exist_ok=True)

    packed_regions = 0
    skipped_regions = 0
    packed_chunks = 0
    raw_bytes_total = 0
    delta_bytes_total = 0

    with tarfile.open(output_archive, mode="w:gz") as tar:
        manifest_bytes = manifest_path.read_bytes()
        info = tarfile.TarInfo(name=f"manifest/{manifest_path.name}")
        info.size = len(manifest_bytes)
        tar.addfile(info, io.BytesIO(manifest_bytes))

        for path, rx, rz in iter_region_files(region_dir):
            raw = path.read_bytes()
            raw_bytes_total += len(raw)
            rebuilt, kept, _removed = rebuild_mca_with_dirty_only(raw, rx, rz, dirty_set)
            if rebuilt is None:
                skipped_regions += 1
                continue
            packed_regions += 1
            packed_chunks += kept
            delta_bytes_total += len(rebuilt)
            entry = tarfile.TarInfo(name=f"region/{path.name}")
            entry.size = len(rebuilt)
            tar.addfile(entry, io.BytesIO(rebuilt))

        meta = json.dumps(
            {
                "world_name": manifest.world_name,
                "world_seed": manifest.world_seed,
                "mc_data_version": manifest.mc_data_version,
                "packed_regions": packed_regions,
                "skipped_regions": skipped_regions,
                "packed_chunks": packed_chunks,
                "raw_region_bytes": raw_bytes_total,
                "delta_region_bytes": delta_bytes_total,
            },
            indent=2,
        ).encode("utf-8")
        meta_info = tarfile.TarInfo(name="metadata.json")
        meta_info.size = len(meta)
        tar.addfile(meta_info, io.BytesIO(meta))

    archive_bytes = output_archive.stat().st_size
    return {
        "archive_path": str(output_archive),
        "archive_bytes": archive_bytes,
        "packed_regions": packed_regions,
        "skipped_regions": skipped_regions,
        "packed_chunks": packed_chunks,
        "raw_region_bytes": raw_bytes_total,
        "delta_region_bytes": delta_bytes_total,
    }


def _validate_archive_member_path(member_name: str, target_root: Path) -> Path:
    """Rejects absolute paths, traversal segments, and anything escaping target_root."""
    if not member_name or member_name.startswith(("/", "\\")):
        raise UnsafeArchiveError(f"Refusing absolute archive path: {member_name!r}")
    normalized = member_name.replace("\\", "/")
    parts = [p for p in normalized.split("/") if p]
    if not parts or any(p == ".." for p in parts):
        raise UnsafeArchiveError(f"Refusing path traversal entry: {member_name!r}")
    resolved_root = target_root.resolve()
    dest = (resolved_root / Path(*parts)).resolve()
    try:
        dest.relative_to(resolved_root)
    except ValueError as exc:
        raise UnsafeArchiveError(f"Archive entry escapes target dir: {member_name!r}") from exc
    return dest


def restore_delta_archive(
    archive_path: Path,
    output_dir: Path,
    expected_mc_version: Optional[int] = None,
) -> Dict[str, object]:
    """Safely unpacks a seed-delta .tar.gz archive after path-traversal & CRC32 checks."""
    output_dir.mkdir(parents=True, exist_ok=True)
    staged_files: List[Tuple[Path, bytes]] = []
    manifests_verified = 0
    regions_restored = 0
    metadata_present = False

    with tarfile.open(archive_path, mode="r:gz") as tar:
        for member in tar.getmembers():
            if not member.isfile():
                raise UnsafeArchiveError(
                    f"Refusing non-regular archive entry (type={member.type!r}): {member.name!r}"
                )
            dest = _validate_archive_member_path(member.name, output_dir)
            extracted = tar.extractfile(member)
            if extracted is None:
                raise UnsafeArchiveError(f"Unable to read archive entry: {member.name!r}")
            payload = extracted.read()

            normalized = member.name.replace("\\", "/")
            if normalized.startswith("manifest/") and normalized.endswith(".psdm"):
                manifest = decode_manifest(payload)
                if expected_mc_version is not None:
                    enforce_mc_version_guard(manifest, expected_mc_version)
                manifests_verified += 1
            elif normalized.startswith("region/") and normalized.endswith(".mca"):
                regions_restored += 1
            elif normalized == "metadata.json":
                metadata_present = True
            staged_files.append((dest, payload))

    if manifests_verified == 0:
        raise CorruptManifestError("Archive does not contain any .psdm manifest under manifest/")

    bytes_written = 0
    for dest, payload in staged_files:
        dest.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write_bytes(dest, payload)
        bytes_written += len(payload)

    return {
        "archive_path": str(archive_path),
        "output_dir": str(output_dir),
        "manifests_verified": manifests_verified,
        "regions_restored": regions_restored,
        "metadata_present": metadata_present,
        "files_restored": len(staged_files),
        "bytes_written": bytes_written,
    }


def benchmark_psdm(
    chunk_count: int = 10000,
    iterations: int = 5,
    raw_mca_bytes_per_chunk: int = SECTOR_SIZE,
    region_dir: Optional[Path] = None,
) -> Dict[str, object]:
    """Benchmarks PSDM v1 encode/decode throughput and size ratio vs raw Anvil .mca."""
    if chunk_count <= 0:
        raise ValueError("chunk_count must be > 0")
    if iterations <= 0:
        raise ValueError("iterations must be > 0")

    entries = tuple(
        DirtyChunkEntry(
            chunk_x=(i % 256) - 128,
            chunk_z=(i // 256) - 128,
            reason_mask=(1 << (i % 8)),
            edit_count=(i % 500) + 1,
            last_modified_epoch_ms=1735000000000 + i,
        )
        for i in range(chunk_count)
    )
    manifest = DeltaManifest(
        version=FORMAT_VERSION,
        flags=0,
        world_name="world",
        world_seed=42424242424242,
        mc_data_version=4082,
        snapshot_epoch_ms=1735000000000,
        entries=entries,
    )

    t0 = time.perf_counter()
    encoded = b""
    for _ in range(iterations):
        encoded = encode_manifest(manifest)
    encode_elapsed = time.perf_counter() - t0

    t1 = time.perf_counter()
    for _ in range(iterations):
        decoded = decode_manifest(encoded)
    decode_elapsed = time.perf_counter() - t1
    if len(decoded.entries) != chunk_count:
        raise RuntimeError("Benchmark decode count mismatch")

    manifest_bytes = len(encoded)
    if region_dir is not None and region_dir.is_dir():
        baseline_bytes = sum(p.stat().st_size for p, _, _ in iter_region_files(region_dir))
        baseline_source = str(region_dir)
    else:
        baseline_bytes = chunk_count * raw_mca_bytes_per_chunk
        baseline_source = f"synthetic ({raw_mca_bytes_per_chunk} B/chunk)"

    size_ratio = (manifest_bytes / baseline_bytes) if baseline_bytes > 0 else 0.0
    encode_chunks_per_sec = (chunk_count * iterations) / max(encode_elapsed, 1e-9)
    decode_chunks_per_sec = (chunk_count * iterations) / max(decode_elapsed, 1e-9)
    encode_mb_per_sec = ((manifest_bytes * iterations) / (1024 * 1024)) / max(encode_elapsed, 1e-9)
    decode_mb_per_sec = ((manifest_bytes * iterations) / (1024 * 1024)) / max(decode_elapsed, 1e-9)

    return {
        "chunk_count": chunk_count,
        "iterations": iterations,
        "manifest_bytes": manifest_bytes,
        "bytes_per_dirty_chunk": round(manifest_bytes / chunk_count, 2),
        "baseline_bytes": baseline_bytes,
        "baseline_source": baseline_source,
        "manifest_vs_raw_ratio": round(size_ratio, 6),
        "space_overhead_percent": round(size_ratio * 100.0, 4),
        "encode_ms_total": round(encode_elapsed * 1000.0, 3),
        "decode_ms_total": round(decode_elapsed * 1000.0, 3),
        "encode_chunks_per_sec": round(encode_chunks_per_sec, 1),
        "decode_chunks_per_sec": round(decode_chunks_per_sec, 1),
        "encode_mb_per_sec": round(encode_mb_per_sec, 2),
        "decode_mb_per_sec": round(decode_mb_per_sec, 2),
    }


def format_bytes(num_bytes: int) -> str:
    value = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024.0 or unit == "GB":
            return f"{value:.2f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024.0
    return f"{num_bytes} B"


def render_markdown_report(summary: Dict[str, object]) -> str:
    lines = [
        f"# PiScaleMC Delta Report — `{summary['world_name']}`",
        "",
        f"- **World seed**: `{summary['world_seed']}`",
        f"- **MC data version**: `{summary['mc_data_version']}`",
        f"- **Regions scanned**: `{summary['region_count']}`",
        f"- **Total region size**: `{format_bytes(int(summary['total_file_bytes']))}`",
        f"- **Populated chunks**: `{summary['total_populated_chunks']}`",
        f"- **Dirty chunks (keep)**: `{summary['total_dirty_chunks']}` ({format_bytes(int(summary['total_dirty_bytes']))})",
        f"- **Untouched chunks (prunable)**: `{summary['total_untouched_chunks']}` ({format_bytes(int(summary['total_untouched_bytes']))})",
        f"- **Estimated reclaimable space**: `{format_bytes(int(summary['total_reclaimable_bytes']))}` ({summary['reclaimable_percent']}%)",
        "",
        "| Region | Size | Populated | Dirty (Keep) | Untouched | Reclaimable |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for r in summary["regions"]:  # type: ignore[index]
        name = Path(r["path"]).name
        lines.append(
            f"| `{name}` | {format_bytes(int(r['file_size_bytes']))} | {r['populated_chunks']} "
            f"| {r['dirty_chunks']} | {r['untouched_chunks']} | {format_bytes(int(r['reclaimable_bytes']))} |"
        )
    return "\n".join(lines) + "\n"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="delta_prune",
        description="PiScaleMC seed-delta manifest inspector, pruner, and compact backup packer.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_inspect = sub.add_parser("inspect", help="Inspect .psdm manifest and .mca region files.")
    p_inspect.add_argument("--manifest", required=True, type=Path)
    p_inspect.add_argument("--regions", required=True, type=Path)
    p_inspect.add_argument("--json", action="store_true", help="Output JSON instead of text.")

    p_prune = sub.add_parser("prune", help="Prune untouched chunks from .mca region files.")
    p_prune.add_argument("--manifest", required=True, type=Path)
    p_prune.add_argument("--regions", required=True, type=Path)
    p_prune.add_argument(
        "--expected-mc-version",
        required=True,
        type=int,
        help="Mandatory safety guard: must match manifest mc_data_version.",
    )
    mode_group = p_prune.add_mutually_exclusive_group()
    mode_group.add_argument("--dry-run", action="store_true", default=True, help="Preview only (default).")
    mode_group.add_argument("--apply", action="store_true", help="Rewrite/delete .mca files on disk.")
    p_prune.add_argument("--json", action="store_true", help="Output JSON summary.")

    p_pack = sub.add_parser("pack", help="Pack manifest + dirty-only chunks into a .tar.gz archive.")
    p_pack.add_argument("--manifest", required=True, type=Path)
    p_pack.add_argument("--regions", required=True, type=Path)
    p_pack.add_argument("--output", required=True, type=Path)
    p_pack.add_argument("--json", action="store_true", help="Output JSON summary.")

    p_restore = sub.add_parser("restore", help="Safely unpack a seed-delta .tar.gz archive.")
    p_restore.add_argument("--archive", required=True, type=Path)
    p_restore.add_argument("--output", required=True, type=Path)
    p_restore.add_argument(
        "--expected-mc-version",
        type=int,
        default=None,
        help="Optional safety guard verifying manifest mc_data_version during restore.",
    )
    p_restore.add_argument("--json", action="store_true", help="Output JSON summary.")

    p_bench = sub.add_parser("bench", help="Benchmark PSDM encode/decode throughput and size ratio.")
    p_bench.add_argument("--chunks", type=int, default=10000, help="Number of dirty chunks to benchmark.")
    p_bench.add_argument("--iterations", type=int, default=5, help="Encode/decode loop iterations.")
    p_bench.add_argument(
        "--regions",
        type=Path,
        default=None,
        help="Optional .mca region directory to compare manifest size against real files.",
    )
    p_bench.add_argument("--json", action="store_true", help="Output JSON summary.")

    p_report = sub.add_parser("report", help="Generate a Markdown or JSON delta storage report.")
    p_report.add_argument("--manifest", required=True, type=Path)
    p_report.add_argument("--regions", required=True, type=Path)
    p_report.add_argument("--format", choices=("markdown", "json"), default="markdown")
    p_report.add_argument("--output", type=Path, help="Optional file path to write the report.")

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "restore":
        try:
            result = restore_delta_archive(
                args.archive,
                args.output,
                expected_mc_version=args.expected_mc_version,
            )
        except (OSError, tarfile.TarError, UnsafeArchiveError, CorruptManifestError) as exc:
            print(f"ERROR: failed to restore archive: {exc}", file=sys.stderr)
            return 2
        except VersionMismatchError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 3
        print(json.dumps(result, indent=2))
        return 0

    if args.command == "bench":
        result = benchmark_psdm(
            chunk_count=args.chunks,
            iterations=args.iterations,
            region_dir=args.regions,
        )
        print(json.dumps(result, indent=2))
        return 0

    try:
        manifest = read_manifest(args.manifest)
    except (OSError, CorruptManifestError) as exc:
        print(f"ERROR: failed to read manifest: {exc}", file=sys.stderr)
        return 2

    if args.command == "inspect":
        summary = inspect_world(args.regions, manifest)
        if args.json:
            print(json.dumps(summary, indent=2))
        else:
            print(render_markdown_report(summary))
        return 0

    if args.command == "prune":
        try:
            result = prune_world(
                args.regions,
                manifest,
                expected_mc_version=args.expected_mc_version,
                apply_changes=bool(args.apply),
            )
        except VersionMismatchError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 3
        print(json.dumps(result, indent=2) if args.json else json.dumps(result, indent=2))
        return 0

    if args.command == "pack":
        result = pack_delta_archive(args.regions, args.manifest, manifest, args.output)
        print(json.dumps(result, indent=2) if args.json else json.dumps(result, indent=2))
        return 0

    if args.command == "report":
        summary = inspect_world(args.regions, manifest)
        output_text = (
            json.dumps(summary, indent=2) + "\n"
            if args.format == "json"
            else render_markdown_report(summary)
        )
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(output_text, encoding="utf-8")
        else:
            sys.stdout.write(output_text)
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
