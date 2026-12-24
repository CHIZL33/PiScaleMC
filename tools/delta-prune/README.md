# PiScaleMC `delta-prune`

Zero-dependency Python 3 CLI for inspecting, pruning, and packing Minecraft Anvil (`.mca`) worlds using binary **PiScaleMC Seed-Delta Manifests** (`.psdm`).

Designed for **Raspberry Pi 5 16GB** servers running off microSD storage, where untouched exploration chunks consume gigabytes of disk space and backup bandwidth.

## Safety First

- **Never prune while the server is running.** Stop Paper/Folia or run against a staged copy.
- **Always pass `--expected-mc-version <dataVersion>`.** `prune` refuses to modify any region file if the manifest's Minecraft data version differs from your target version, preventing chunk-border cliff seams after an upgrade.
- **Dry-run is the default.** Nothing is rewritten or deleted unless `--apply` is explicitly supplied.
- **Power-loss safe manifests.** `.psdm` files include a trailing IEEE CRC-32 checksum; corrupt manifests are rejected immediately with exit code `2`.

## Binary Manifest Format (`.psdm`)

Matches `plugin/src/main/java/dev/piscalemc/delta/DeltaManifestCodec.java` byte-for-byte (big-endian):

| Offset | Size | Field |
| --- | --- | --- |
| `0` | 4 B | Magic ASCII `PSDM` |
| `4` | 2 B | Format version (`uint16`, currently `1`) |
| `6` | 2 B | Flags (`uint16`, reserved `0`) |
| `8` | 8 B | World seed (`int64`) |
| `16` | 4 B | Minecraft data version (`int32`) |
| `20` | 8 B | Snapshot epoch millis (`int64`) |
| `28` | 4 B | Record count (`uint32`) |
| `32` | 2 B + N B | World name length (`uint16`) + UTF-8 bytes |
| `...` | 24 B × count | Dirty chunk records: `chunkX (i32)`, `chunkZ (i32)`, `reasonMask (u16)`, `reserved (u16)`, `editCount (u32)`, `lastModEpochMs (i64)` |
| `end-4` | 4 B | IEEE CRC-32 (`uint32`) over all preceding bytes |

## Usage

### 1. Inspect world vs delta manifest
```bash
python3 delta_prune.py inspect \
  --manifest /srv/mc/plugins/PiScaleMC/delta/world.psdm \
  --regions /srv/mc/world/region
```

### 2. Generate Markdown or JSON report
```bash
python3 delta_prune.py report \
  --manifest /srv/mc/plugins/PiScaleMC/delta/world.psdm \
  --regions /srv/mc/world/region \
  --format markdown \
  --output delta-report.md
```

### 3. Create a compact seed-delta backup (zero risk to live files)
```bash
python3 delta_prune.py pack \
  --manifest /srv/mc/plugins/PiScaleMC/delta/world.psdm \
  --regions /srv/mc/world/region \
  --output /mnt/backups/world-delta.tar.gz
```

### 4. Restore a seed-delta archive safely (CRC32 + path-traversal verified)
```bash
python3 delta_prune.py restore \
  --archive /mnt/backups/world-delta.tar.gz \
  --output /srv/mc/restore-stage \
  --expected-mc-version 4082
```

### 5. Benchmark PSDM encode/decode throughput and size ratio
```bash
python3 delta_prune.py bench --chunks 10000 --iterations 5
```

### 6. Prune untouched chunks (dry-run first, then apply)
```bash
# Preview only (default)
python3 delta_prune.py prune \
  --manifest /srv/mc/plugins/PiScaleMC/delta/world.psdm \
  --regions /srv/mc/world/region \
  --expected-mc-version 4082 \
  --dry-run

# Apply after verifying the dry-run summary and backing up
python3 delta_prune.py prune \
  --manifest /srv/mc/plugins/PiScaleMC/delta/world.psdm \
  --regions /srv/mc/world/region \
  --expected-mc-version 4082 \
  --apply
```

## MicroSD Wear-Reduction Workflow

1. **Runtime**: `DirtyChunkTracker` records edits in RAM (`ConcurrentHashMap`) and coalesces writes into a single compact `.psdm` file per world (24 bytes/dirty chunk).
2. **Backups**: Run `delta_prune.py pack` off-hours to archive only the `.psdm` manifest + dirty chunks instead of copying gigabytes of untouched terrain over microSD/USB.
3. **Maintenance**: Periodically inspect and prune untouched chunks only during planned downtime with `--expected-mc-version` verified. Never regenerate chunks synchronously while players are online.

## Tests

```bash
python3 -m unittest test_delta_prune.py -v
```
