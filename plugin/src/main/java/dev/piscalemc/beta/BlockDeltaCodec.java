package dev.piscalemc.beta;

import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.channels.FileChannel;
import java.nio.charset.StandardCharsets;
import java.nio.file.AtomicMoveNotSupportedException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.nio.file.StandardOpenOption;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.TreeMap;
import java.util.zip.CRC32;

/**
 * Beta binary encoder/decoder for PiScale Block-Level Seed-Delta ({@code PSBD} v1).
 *
 * <p>Stores only exact changed blocks relative to a world seed as compact 4-byte packed records,
 * instead of full 4KB+ Anvil chunk blobs. Ideal for compact off-device backups and rare-edit worlds.
 *
 * <p>Big-endian layout (MUST match {@code tools/delta-prune/block_delta.py} byte-for-byte):
 * <pre>
 * Header (26 bytes):
 *   [0..3]   magic          4B ASCII "PSBD"
 *   [4..5]   version        uint16 (= 1)
 *   [6..7]   flags          uint16 (= 0, reserved)
 *   [8..15]  worldSeed      int64
 *   [16..19] mcDataVersion  int32
 *   [20..21] paletteCount   uint16 (0..4096)
 *   [22..25] chunkCount     uint32
 *
 * Palette (paletteCount entries):
 *   [+0..1]  stateLen       uint16
 *   [+2..]   stateUtf8      UTF-8 block state string (e.g. "minecraft:oak_planks")
 *
 * Chunk groups (chunkCount entries, sorted by chunkX, chunkZ):
 *   [+0..3]  chunkX         int32
 *   [+4..7]  chunkZ         int32
 *   [+8..9]  blockCount     uint16
 *   [+10..]  blocks         blockCount * 4B uint32 packed records sorted by (y, localZ, localX):
 *              bits 31..28 (4b):  localX    (0..15)
 *              bits 27..24 (4b):  localZ    (0..15)
 *              bits 23..12 (12b): y + 64    (0..4095 => Y = -64..4031)
 *              bits 11..0  (12b): paletteId (0..4095)
 *
 * Trailer (4 bytes):
 *   [end-4..end-1] crc32    uint32 IEEE CRC-32 over all preceding bytes
 * </pre>
 */
public final class BlockDeltaCodec {

    public static final byte[] MAGIC = new byte[]{'P', 'S', 'B', 'D'};
    public static final int FORMAT_VERSION = 1;
    public static final int HEADER_SIZE = 26;
    public static final int CHUNK_HEADER_SIZE = 10;
    public static final int BLOCK_RECORD_SIZE = 4;
    public static final int TRAILER_SIZE = 4;

    public static final int MAX_PALETTE_SIZE = 4096;
    public static final int MIN_Y = -64;
    public static final int MAX_Y = 4031;
    public static final int MAX_BLOCK_STATE_BYTES = 512;

    private BlockDeltaCodec() {
    }

    /**
     * Single changed block inside a chunk (world-relative local coordinates + block state string).
     */
    public record BlockEdit(int localX, int localY, int localZ, String blockState) {
        public BlockEdit {
            if (localX < 0 || localX > 15) {
                throw new IllegalArgumentException("localX out of range 0..15: " + localX);
            }
            if (localZ < 0 || localZ > 15) {
                throw new IllegalArgumentException("localZ out of range 0..15: " + localZ);
            }
            if (localY < MIN_Y || localY > MAX_Y) {
                throw new IllegalArgumentException("localY out of range " + MIN_Y + ".." + MAX_Y + ": " + localY);
            }
            Objects.requireNonNull(blockState, "blockState must not be null");
            if (blockState.isEmpty()) {
                throw new IllegalArgumentException("blockState must not be empty");
            }
        }
    }

    /**
     * Chunk coordinate key sorted by {@code (chunkX, chunkZ)}.
     */
    public record ChunkCoord(int chunkX, int chunkZ) implements Comparable<ChunkCoord> {
        @Override
        public int compareTo(ChunkCoord other) {
            int cmp = Integer.compare(this.chunkX, other.chunkX);
            return cmp != 0 ? cmp : Integer.compare(this.chunkZ, other.chunkZ);
        }
    }

    /**
     * Complete block-level seed-delta snapshot.
     */
    public record BlockDeltaSnapshot(
            int version,
            int flags,
            long worldSeed,
            int mcDataVersion,
            Map<ChunkCoord, List<BlockEdit>> chunks
    ) {
        public BlockDeltaSnapshot {
            if (version != FORMAT_VERSION) {
                throw new IllegalArgumentException("Unsupported PSBD version: " + version);
            }
            Objects.requireNonNull(chunks, "chunks must not be null");
            TreeMap<ChunkCoord, List<BlockEdit>> sorted = new TreeMap<>();
            for (Map.Entry<ChunkCoord, List<BlockEdit>> entry : chunks.entrySet()) {
                List<BlockEdit> edits = new ArrayList<>(entry.getValue());
                edits.sort(Comparator.comparingInt(BlockEdit::localY)
                        .thenComparingInt(BlockEdit::localZ)
                        .thenComparingInt(BlockEdit::localX));
                sorted.put(entry.getKey(), List.copyOf(edits));
            }
            chunks = Map.copyOf(sorted);
        }

        public static BlockDeltaSnapshot create(
                long worldSeed,
                int mcDataVersion,
                Map<ChunkCoord, List<BlockEdit>> chunks
        ) {
            return new BlockDeltaSnapshot(FORMAT_VERSION, 0, worldSeed, mcDataVersion, chunks);
        }

        public int totalBlocks() {
            int total = 0;
            for (List<BlockEdit> list : chunks.values()) {
                total += list.size();
            }
            return total;
        }
    }

    public static final class CorruptBlockDeltaException extends IOException {
        public CorruptBlockDeltaException(String message) {
            super(message);
        }
    }

    /**
     * Packs a block edit and its palette index into an exact 32-bit big-endian record.
     */
    public static int packBlockRecord(int localX, int localY, int localZ, int paletteId) {
        if (localX < 0 || localX > 15 || localZ < 0 || localZ > 15) {
            throw new IllegalArgumentException("localX/localZ must be 0..15");
        }
        if (localY < MIN_Y || localY > MAX_Y) {
            throw new IllegalArgumentException("localY out of range: " + localY);
        }
        if (paletteId < 0 || paletteId >= MAX_PALETTE_SIZE) {
            throw new IllegalArgumentException("paletteId out of range 0..4095: " + paletteId);
        }
        return ((localX & 0xF) << 28)
                | ((localZ & 0xF) << 24)
                | (((localY - MIN_Y) & 0xFFF) << 12)
                | (paletteId & 0xFFF);
    }

    public static int unpackLocalX(int packed) {
        return (packed >>> 28) & 0xF;
    }

    public static int unpackLocalZ(int packed) {
        return (packed >>> 24) & 0xF;
    }

    public static int unpackLocalY(int packed) {
        return ((packed >>> 12) & 0xFFF) + MIN_Y;
    }

    public static int unpackPaletteId(int packed) {
        return packed & 0xFFF;
    }

    public static byte[] encode(BlockDeltaSnapshot snapshot) {
        Objects.requireNonNull(snapshot, "snapshot must not be null");

        // Build deterministic sorted chunk order and insertion-ordered palette.
        TreeMap<ChunkCoord, List<BlockEdit>> sortedChunks = new TreeMap<>(snapshot.chunks());
        LinkedHashMap<String, Integer> paletteIndex = new LinkedHashMap<>();
        List<byte[]> paletteBytes = new ArrayList<>();

        int totalPayloadSize = HEADER_SIZE;
        for (Map.Entry<ChunkCoord, List<BlockEdit>> entry : sortedChunks.entrySet()) {
            List<BlockEdit> edits = entry.getValue();
            if (edits.size() > 0xFFFF) {
                throw new IllegalArgumentException("Chunk exceeds uint16 blockCount (65535): " + entry.getKey());
            }
            for (BlockEdit edit : edits) {
                if (!paletteIndex.containsKey(edit.blockState())) {
                    if (paletteBytes.size() >= MAX_PALETTE_SIZE) {
                        throw new IllegalArgumentException("Palette exceeds " + MAX_PALETTE_SIZE + " block states");
                    }
                    byte[] utf8 = edit.blockState().getBytes(StandardCharsets.UTF_8);
                    if (utf8.length > MAX_BLOCK_STATE_BYTES) {
                        throw new IllegalArgumentException("Block state exceeds " + MAX_BLOCK_STATE_BYTES + " bytes");
                    }
                    paletteIndex.put(edit.blockState(), paletteBytes.size());
                    paletteBytes.add(utf8);
                    totalPayloadSize += 2 + utf8.length;
                }
            }
            totalPayloadSize += CHUNK_HEADER_SIZE + (edits.size() * BLOCK_RECORD_SIZE);
        }

        ByteBuffer buf = ByteBuffer.allocate(totalPayloadSize + TRAILER_SIZE).order(ByteOrder.BIG_ENDIAN);
        buf.put(MAGIC);
        buf.putShort((short) (snapshot.version() & 0xFFFF));
        buf.putShort((short) (snapshot.flags() & 0xFFFF));
        buf.putLong(snapshot.worldSeed());
        buf.putInt(snapshot.mcDataVersion());
        buf.putShort((short) (paletteBytes.size() & 0xFFFF));
        buf.putInt(sortedChunks.size());

        for (byte[] stateBytes : paletteBytes) {
            buf.putShort((short) (stateBytes.length & 0xFFFF));
            buf.put(stateBytes);
        }

        for (Map.Entry<ChunkCoord, List<BlockEdit>> entry : sortedChunks.entrySet()) {
            ChunkCoord coord = entry.getKey();
            List<BlockEdit> edits = new ArrayList<>(entry.getValue());
            edits.sort(Comparator.comparingInt(BlockEdit::localY)
                    .thenComparingInt(BlockEdit::localZ)
                    .thenComparingInt(BlockEdit::localX));
            buf.putInt(coord.chunkX());
            buf.putInt(coord.chunkZ());
            buf.putShort((short) (edits.size() & 0xFFFF));
            for (BlockEdit edit : edits) {
                int pid = paletteIndex.get(edit.blockState());
                buf.putInt(packBlockRecord(edit.localX(), edit.localY(), edit.localZ(), pid));
            }
        }

        byte[] array = buf.array();
        CRC32 crc = new CRC32();
        crc.update(array, 0, totalPayloadSize);
        buf.putInt((int) (crc.getValue() & 0xFFFF_FFFFL));
        return array;
    }

    public static BlockDeltaSnapshot decode(byte[] data) throws CorruptBlockDeltaException {
        if (data == null || data.length < HEADER_SIZE + TRAILER_SIZE) {
            throw new CorruptBlockDeltaException("PSBD truncated: length=" + (data == null ? 0 : data.length));
        }

        int payloadSize = data.length - TRAILER_SIZE;
        CRC32 crc = new CRC32();
        crc.update(data, 0, payloadSize);
        long computedCrc = crc.getValue() & 0xFFFF_FFFFL;

        ByteBuffer buf = ByteBuffer.wrap(data).order(ByteOrder.BIG_ENDIAN);
        long storedCrc = Integer.toUnsignedLong(buf.getInt(payloadSize));
        if (computedCrc != storedCrc) {
            throw new CorruptBlockDeltaException(String.format(
                    "PSBD CRC32 mismatch: expected 0x%08X, got 0x%08X", computedCrc, storedCrc));
        }

        byte[] magic = new byte[4];
        buf.get(magic);
        for (int i = 0; i < 4; i++) {
            if (magic[i] != MAGIC[i]) {
                throw new CorruptBlockDeltaException("Invalid magic header (expected PSBD)");
            }
        }

        int version = Short.toUnsignedInt(buf.getShort());
        if (version != FORMAT_VERSION) {
            throw new CorruptBlockDeltaException("Unsupported PSBD version: " + version);
        }
        int flags = Short.toUnsignedInt(buf.getShort());
        long worldSeed = buf.getLong();
        int mcDataVersion = buf.getInt();
        int paletteCount = Short.toUnsignedInt(buf.getShort());
        if (paletteCount > MAX_PALETTE_SIZE) {
            throw new CorruptBlockDeltaException("Palette count exceeds max " + MAX_PALETTE_SIZE + ": " + paletteCount);
        }
        long chunkCountUnsigned = Integer.toUnsignedLong(buf.getInt());

        String[] palette = new String[paletteCount];
        for (int i = 0; i < paletteCount; i++) {
            if (buf.position() + 2 > payloadSize) {
                throw new CorruptBlockDeltaException("Truncated palette entry length");
            }
            int stateLen = Short.toUnsignedInt(buf.getShort());
            if (stateLen > MAX_BLOCK_STATE_BYTES || buf.position() + stateLen > payloadSize) {
                throw new CorruptBlockDeltaException("Invalid palette state byte length: " + stateLen);
            }
            byte[] stateBytes = new byte[stateLen];
            buf.get(stateBytes);
            palette[i] = new String(stateBytes, StandardCharsets.UTF_8);
        }

        int chunkCount = Math.toIntExact(chunkCountUnsigned);
        TreeMap<ChunkCoord, List<BlockEdit>> chunks = new TreeMap<>();
        for (int c = 0; c < chunkCount; c++) {
            if (buf.position() + CHUNK_HEADER_SIZE > payloadSize) {
                throw new CorruptBlockDeltaException("Truncated chunk header");
            }
            int chunkX = buf.getInt();
            int chunkZ = buf.getInt();
            int blockCount = Short.toUnsignedInt(buf.getShort());
            if (buf.position() + (blockCount * BLOCK_RECORD_SIZE) > payloadSize) {
                throw new CorruptBlockDeltaException("Truncated block records for chunk " + chunkX + "," + chunkZ);
            }
            List<BlockEdit> edits = new ArrayList<>(blockCount);
            for (int b = 0; b < blockCount; b++) {
                int packed = buf.getInt();
                int pid = unpackPaletteId(packed);
                if (pid >= paletteCount) {
                    throw new CorruptBlockDeltaException("Block references invalid paletteId: " + pid);
                }
                edits.add(new BlockEdit(
                        unpackLocalX(packed),
                        unpackLocalY(packed),
                        unpackLocalZ(packed),
                        palette[pid]
                ));
            }
            chunks.put(new ChunkCoord(chunkX, chunkZ), edits);
        }

        if (buf.position() != payloadSize) {
            throw new CorruptBlockDeltaException(
                    "Unexpected trailing bytes before CRC32: " + (payloadSize - buf.position()));
        }

        return new BlockDeltaSnapshot(version, flags, worldSeed, mcDataVersion, chunks);
    }

    public static void writeAtomic(Path target, BlockDeltaSnapshot snapshot) throws IOException {
        Path parent = target.toAbsolutePath().getParent();
        if (parent != null) {
            Files.createDirectories(parent);
        }
        byte[] encoded = encode(snapshot);
        Path temp = parent != null
                ? parent.resolve("." + target.getFileName() + ".tmp")
                : target.resolveSibling("." + target.getFileName() + ".tmp");
        try (FileChannel ch = FileChannel.open(
                temp,
                StandardOpenOption.CREATE,
                StandardOpenOption.TRUNCATE_EXISTING,
                StandardOpenOption.WRITE)) {
            ByteBuffer bb = ByteBuffer.wrap(encoded);
            while (bb.hasRemaining()) {
                ch.write(bb);
            }
            ch.force(true);
        }
        try {
            Files.move(temp, target, StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING);
        } catch (AtomicMoveNotSupportedException ignored) {
            Files.move(temp, target, StandardCopyOption.REPLACE_EXISTING);
        }
    }
}
