package dev.piscalemc.delta;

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
import java.util.List;
import java.util.Objects;
import java.util.zip.CRC32;

/**
 * Binary encoder/decoder for PiScaleMC Seed-Delta Manifest ({@code .psdm}) files.
 *
 * <p>Binary layout (big-endian / network byte order):
 * <pre>
 * Header (32 bytes):
 *   [0..3]   magic             4B ASCII "PSDM"
 *   [4..5]   formatVersion     uint16 (= 1)
 *   [6..7]   flags             uint16 (= 0, reserved)
 *   [8..15]  worldSeed         int64
 *   [16..19] mcDataVersion     int32
 *   [20..27] snapshotEpochMs   int64
 *   [28..31] recordCount       uint32
 *
 * World name:
 *   [+0..1]  worldNameLen      uint16
 *   [+2..]   worldNameUtf8     worldNameLen bytes (UTF-8)
 *
 * Dirty chunk records (repeated recordCount times, sorted by chunkX, chunkZ):
 *   [+0..3]  chunkX            int32
 *   [+4..7]  chunkZ            int32
 *   [+8..9]  reasonMask        uint16
 *   [+10..11] reserved         uint16 (= 0)
 *   [+12..15] editCount        uint32
 *   [+16..23] lastModEpochMs   int64
 *   (24 bytes per record)
 *
 * Trailer (4 bytes):
 *   [end-4..end-1] crc32       uint32 IEEE CRC-32 over all preceding bytes
 * </pre>
 *
 * <p>MUST stay byte-for-byte identical to {@code tools/delta-prune/delta_prune.py}.
 */
public final class DeltaManifestCodec {

    public static final byte[] MAGIC = new byte[]{'P', 'S', 'D', 'M'};
    public static final int FORMAT_VERSION = 1;
    public static final int HEADER_SIZE = 32;
    public static final int RECORD_SIZE = 24;
    public static final int TRAILER_SIZE = 4;
    public static final int MAX_WORLD_NAME_BYTES = 1024;
    public static final long MAX_UINT32 = 0xFFFF_FFFFL;

    private DeltaManifestCodec() {
    }

    /**
     * Immutable representation of a single dirty chunk entry inside a manifest.
     */
    public record DirtyChunkEntry(
            int chunkX,
            int chunkZ,
            int reasonMask,
            long editCount,
            long lastModifiedEpochMs
    ) {
        public DirtyChunkEntry {
            if (editCount < 0 || editCount > MAX_UINT32) {
                throw new IllegalArgumentException("editCount out of uint32 range: " + editCount);
            }
            reasonMask &= 0xFFFF;
        }
    }

    /**
     * Immutable representation of a complete {@code .psdm} manifest file.
     */
    public record Manifest(
            int version,
            int flags,
            String worldName,
            long worldSeed,
            int mcDataVersion,
            long snapshotEpochMs,
            List<DirtyChunkEntry> entries
    ) {
        public Manifest {
            Objects.requireNonNull(worldName, "worldName must not be null");
            Objects.requireNonNull(entries, "entries must not be null");
            if (version != FORMAT_VERSION) {
                throw new IllegalArgumentException("Unsupported manifest version: " + version);
            }
            entries = List.copyOf(entries);
        }

        public static Manifest create(
                String worldName,
                long worldSeed,
                int mcDataVersion,
                long snapshotEpochMs,
                List<DirtyChunkEntry> entries
        ) {
            return new Manifest(FORMAT_VERSION, 0, worldName, worldSeed, mcDataVersion, snapshotEpochMs, entries);
        }
    }

    /**
     * Thrown when a manifest fails structural validation or CRC32 verification.
     */
    public static final class CorruptManifestException extends IOException {
        public CorruptManifestException(String message) {
            super(message);
        }
    }

    /**
     * Encodes a {@link Manifest} into a big-endian byte array with trailing IEEE CRC32.
     */
    public static byte[] encode(Manifest manifest) {
        Objects.requireNonNull(manifest, "manifest must not be null");

        byte[] worldNameBytes = manifest.worldName().getBytes(StandardCharsets.UTF_8);
        if (worldNameBytes.length > MAX_WORLD_NAME_BYTES) {
            throw new IllegalArgumentException("worldName exceeds " + MAX_WORLD_NAME_BYTES + " UTF-8 bytes");
        }

        List<DirtyChunkEntry> sorted = new ArrayList<>(manifest.entries());
        sorted.sort(Comparator.comparingInt(DirtyChunkEntry::chunkX)
                .thenComparingInt(DirtyChunkEntry::chunkZ));

        int payloadSize = HEADER_SIZE + 2 + worldNameBytes.length + (sorted.size() * RECORD_SIZE);
        ByteBuffer buf = ByteBuffer.allocate(payloadSize + TRAILER_SIZE).order(ByteOrder.BIG_ENDIAN);

        buf.put(MAGIC);
        buf.putShort((short) (manifest.version() & 0xFFFF));
        buf.putShort((short) (manifest.flags() & 0xFFFF));
        buf.putLong(manifest.worldSeed());
        buf.putInt(manifest.mcDataVersion());
        buf.putLong(manifest.snapshotEpochMs());
        buf.putInt(sorted.size());

        buf.putShort((short) worldNameBytes.length);
        buf.put(worldNameBytes);

        for (DirtyChunkEntry entry : sorted) {
            buf.putInt(entry.chunkX());
            buf.putInt(entry.chunkZ());
            buf.putShort((short) (entry.reasonMask() & 0xFFFF));
            buf.putShort((short) 0); // reserved
            buf.putInt((int) (entry.editCount() & 0xFFFF_FFFFL));
            buf.putLong(entry.lastModifiedEpochMs());
        }

        byte[] array = buf.array();
        CRC32 crc = new CRC32();
        crc.update(array, 0, payloadSize);
        buf.putInt((int) (crc.getValue() & 0xFFFF_FFFFL));
        return array;
    }

    /**
     * Decodes and CRC32-verifies a {@code .psdm} binary manifest.
     */
    public static Manifest decode(byte[] data) throws CorruptManifestException {
        if (data == null || data.length < HEADER_SIZE + 2 + TRAILER_SIZE) {
            throw new CorruptManifestException("Manifest truncated: length=" + (data == null ? 0 : data.length));
        }

        int payloadSize = data.length - TRAILER_SIZE;
        CRC32 crc = new CRC32();
        crc.update(data, 0, payloadSize);
        long computedCrc = crc.getValue() & 0xFFFF_FFFFL;

        ByteBuffer buf = ByteBuffer.wrap(data).order(ByteOrder.BIG_ENDIAN);
        long storedCrc = Integer.toUnsignedLong(buf.getInt(payloadSize));
        if (computedCrc != storedCrc) {
            throw new CorruptManifestException(String.format(
                    "CRC32 mismatch: expected 0x%08X, got 0x%08X", computedCrc, storedCrc));
        }

        byte[] magic = new byte[4];
        buf.get(magic);
        for (int i = 0; i < 4; i++) {
            if (magic[i] != MAGIC[i]) {
                throw new CorruptManifestException("Invalid magic header (expected PSDM)");
            }
        }

        int version = Short.toUnsignedInt(buf.getShort());
        if (version != FORMAT_VERSION) {
            throw new CorruptManifestException("Unsupported PSDM format version: " + version);
        }
        int flags = Short.toUnsignedInt(buf.getShort());
        long worldSeed = buf.getLong();
        int mcDataVersion = buf.getInt();
        long snapshotEpochMs = buf.getLong();
        long recordCountUnsigned = Integer.toUnsignedLong(buf.getInt());

        int worldNameLen = Short.toUnsignedInt(buf.getShort());
        if (worldNameLen > MAX_WORLD_NAME_BYTES || buf.position() + worldNameLen > payloadSize) {
            throw new CorruptManifestException("Invalid worldName length: " + worldNameLen);
        }
        byte[] worldNameBytes = new byte[worldNameLen];
        buf.get(worldNameBytes);
        String worldName = new String(worldNameBytes, StandardCharsets.UTF_8);

        long remaining = payloadSize - buf.position();
        long expectedRecordBytes = recordCountUnsigned * RECORD_SIZE;
        if (remaining != expectedRecordBytes) {
            throw new CorruptManifestException(
                    "Record byte length mismatch: expected " + expectedRecordBytes + ", got " + remaining);
        }

        int recordCount = Math.toIntExact(recordCountUnsigned);
        List<DirtyChunkEntry> entries = new ArrayList<>(recordCount);
        for (int i = 0; i < recordCount; i++) {
            int chunkX = buf.getInt();
            int chunkZ = buf.getInt();
            int reasonMask = Short.toUnsignedInt(buf.getShort());
            buf.getShort(); // reserved
            long editCount = Integer.toUnsignedLong(buf.getInt());
            long lastModEpochMs = buf.getLong();
            entries.add(new DirtyChunkEntry(chunkX, chunkZ, reasonMask, editCount, lastModEpochMs));
        }

        return new Manifest(version, flags, worldName, worldSeed, mcDataVersion, snapshotEpochMs, entries);
    }

    /**
     * Atomically writes a manifest to disk (write temp file, fsync, atomic rename).
     * Minimizes microSD corruption risk on sudden Raspberry Pi power loss.
     */
    public static void writeAtomic(Path target, Manifest manifest) throws IOException {
        Objects.requireNonNull(target, "target must not be null");
        Objects.requireNonNull(manifest, "manifest must not be null");

        Path parent = target.toAbsolutePath().getParent();
        if (parent != null) {
            Files.createDirectories(parent);
        }

        byte[] encoded = encode(manifest);
        Path temp = parent != null
                ? parent.resolve("." + target.getFileName() + ".tmp")
                : target.resolveSibling("." + target.getFileName() + ".tmp");

        try (FileChannel channel = FileChannel.open(
                temp,
                StandardOpenOption.CREATE,
                StandardOpenOption.TRUNCATE_EXISTING,
                StandardOpenOption.WRITE)) {
            ByteBuffer buffer = ByteBuffer.wrap(encoded);
            while (buffer.hasRemaining()) {
                channel.write(buffer);
            }
            channel.force(true);
        }

        try {
            Files.move(temp, target, StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING);
        } catch (AtomicMoveNotSupportedException ignored) {
            Files.move(temp, target, StandardCopyOption.REPLACE_EXISTING);
        }
    }

    /**
     * Reads and validates a manifest from disk.
     */
    public static Manifest read(Path source) throws IOException {
        Objects.requireNonNull(source, "source must not be null");
        return decode(Files.readAllBytes(source));
    }
}
