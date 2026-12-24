package dev.piscalemc.beta;

import dev.piscalemc.beta.BlockDeltaCodec.BlockDeltaSnapshot;
import dev.piscalemc.beta.BlockDeltaCodec.BlockEdit;
import dev.piscalemc.beta.BlockDeltaCodec.ChunkCoord;
import dev.piscalemc.beta.BlockDeltaCodec.CorruptBlockDeltaException;

import java.io.ByteArrayOutputStream;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.TreeMap;
import java.util.zip.CRC32;

/**
 * Beta Round 3: pure Java 21 encoder/decoder for {@code PSBD} v2 ({@code PSB2}).
 *
 * <p>Matches {@code tools/delta-prune/block_delta_v2.py} byte-for-byte:
 * <ul>
 *   <li>26-byte big-endian header ({@code "PSB2"}, version=2, flags, worldSeed, mcDataVersion, paletteCount, chunkCount)</li>
 *   <li>UTF-8 block-state palette ({@code uint16 len + bytes})</li>
 *   <li>Sorted chunk groups ({@code int32 chunkX, int32 chunkZ, varint runCount})</li>
 *   <li>Flattened monotonic index {@code ((y + 64) << 8) | (z << 4) | x}</li>
 *   <li>Unsigned LEB128 VarInt delta encoding + strided RLE ({@code runLen == 1} omits {@code step})</li>
 *   <li>Trailing 4-byte IEEE CRC-32 over all preceding bytes</li>
 * </ul>
 */
public final class BlockDeltaV2Codec {

    public static final byte[] MAGIC_V2 = new byte[]{'P', 'S', 'B', '2'};
    public static final int FORMAT_VERSION_V2 = 2;
    public static final int HEADER_SIZE = 26;
    public static final int CHUNK_COORD_SIZE = 8;
    public static final int TRAILER_SIZE = 4;
    public static final int MIN_Y = BlockDeltaCodec.MIN_Y;
    public static final int MAX_PALETTE_SIZE = BlockDeltaCodec.MAX_PALETTE_SIZE;

    private BlockDeltaV2Codec() {
    }

    private record IndexedEdit(int flatIdx, int paletteId) {
    }

    private record StridedRun(int startIdx, int paletteId, int runLen, int step) {
    }

    public static int flattenCoord(int localX, int localY, int localZ) {
        return ((localY - MIN_Y) << 8) | ((localZ & 0xF) << 4) | (localX & 0xF);
    }

    public static int unflattenX(int idx) {
        return idx & 0xF;
    }

    public static int unflattenZ(int idx) {
        return (idx >>> 4) & 0xF;
    }

    public static int unflattenY(int idx) {
        return (idx >>> 8) + MIN_Y;
    }

    private static void writeVarInt(long value, ByteArrayOutputStream out) {
        if (value < 0) {
            throw new IllegalArgumentException("VarInt requires non-negative value: " + value);
        }
        long v = value;
        while (true) {
            int b = (int) (v & 0x7FL);
            v >>>= 7;
            if (v != 0) {
                out.write(b | 0x80);
            } else {
                out.write(b);
                return;
            }
        }
    }

    private static long readVarInt(ByteBuffer buf, int limit) throws CorruptBlockDeltaException {
        int shift = 0;
        long result = 0L;
        while (true) {
            if (buf.position() >= limit) {
                throw new CorruptBlockDeltaException("Truncated VarInt");
            }
            int b = Byte.toUnsignedInt(buf.get());
            result |= ((long) (b & 0x7F)) << shift;
            if ((b & 0x80) == 0) {
                return result;
            }
            shift += 7;
            if (shift > 63) {
                throw new CorruptBlockDeltaException("VarInt overflow (>64 bits)");
            }
        }
    }

    private static List<StridedRun> groupIntoStridedRuns(List<IndexedEdit> items) {
        List<StridedRun> runs = new ArrayList<>();
        int n = items.size();
        int i = 0;
        while (i < n) {
            IndexedEdit cur = items.get(i);
            int startIdx = cur.flatIdx();
            int pid = cur.paletteId();
            if (i + 1 < n && items.get(i + 1).paletteId() == pid) {
                int step = items.get(i + 1).flatIdx() - startIdx;
                int runLen = 2;
                int lastIdx = items.get(i + 1).flatIdx();
                int j = i + 2;
                while (j < n && items.get(j).paletteId() == pid && (items.get(j).flatIdx() - lastIdx) == step) {
                    lastIdx = items.get(j).flatIdx();
                    runLen++;
                    j++;
                }
                runs.add(new StridedRun(startIdx, pid, runLen, step));
                i = j;
            } else {
                runs.add(new StridedRun(startIdx, pid, 1, 0));
                i++;
            }
        }
        return runs;
    }

    public static byte[] encode(BlockDeltaSnapshot snapshot) {
        Objects.requireNonNull(snapshot, "snapshot must not be null");

        TreeMap<ChunkCoord, List<BlockEdit>> sortedChunks = new TreeMap<>(snapshot.chunks());
        LinkedHashMap<String, Integer> paletteIndex = new LinkedHashMap<>();
        List<byte[]> paletteBytes = new ArrayList<>();
        List<byte[]> chunkPayloads = new ArrayList<>(sortedChunks.size());

        for (Map.Entry<ChunkCoord, List<BlockEdit>> entry : sortedChunks.entrySet()) {
            List<IndexedEdit> indexed = new ArrayList<>(entry.getValue().size());
            for (BlockEdit edit : entry.getValue()) {
                Integer pid = paletteIndex.get(edit.blockState());
                if (pid == null) {
                    if (paletteBytes.size() >= MAX_PALETTE_SIZE) {
                        throw new IllegalArgumentException("Palette exceeds " + MAX_PALETTE_SIZE + " block states");
                    }
                    byte[] utf8 = edit.blockState().getBytes(StandardCharsets.UTF_8);
                    pid = paletteBytes.size();
                    paletteIndex.put(edit.blockState(), pid);
                    paletteBytes.add(utf8);
                }
                indexed.add(new IndexedEdit(flattenCoord(edit.localX(), edit.localY(), edit.localZ()), pid));
            }
            indexed.sort(Comparator.comparingInt(IndexedEdit::flatIdx));

            List<StridedRun> runs = groupIntoStridedRuns(indexed);
            ByteArrayOutputStream cOut = new ByteArrayOutputStream(16 + runs.size() * 4);
            ChunkCoord coord = entry.getKey();
            ByteBuffer coordBuf = ByteBuffer.allocate(CHUNK_COORD_SIZE).order(ByteOrder.BIG_ENDIAN);
            coordBuf.putInt(coord.chunkX());
            coordBuf.putInt(coord.chunkZ());
            cOut.writeBytes(coordBuf.array());
            writeVarInt(runs.size(), cOut);

            int prevIdx = 0;
            for (StridedRun run : runs) {
                int delta = run.startIdx() - prevIdx;
                writeVarInt(delta, cOut);
                writeVarInt(run.paletteId(), cOut);
                writeVarInt(run.runLen(), cOut);
                if (run.runLen() > 1) {
                    writeVarInt(run.step(), cOut);
                    prevIdx = run.startIdx() + (run.runLen() - 1) * run.step();
                } else {
                    prevIdx = run.startIdx();
                }
            }
            chunkPayloads.add(cOut.toByteArray());
        }

        int payloadSize = HEADER_SIZE;
        for (byte[] state : paletteBytes) {
            payloadSize += 2 + state.length;
        }
        for (byte[] cp : chunkPayloads) {
            payloadSize += cp.length;
        }

        ByteBuffer buf = ByteBuffer.allocate(payloadSize + TRAILER_SIZE).order(ByteOrder.BIG_ENDIAN);
        buf.put(MAGIC_V2);
        buf.putShort((short) FORMAT_VERSION_V2);
        buf.putShort((short) (snapshot.flags() & 0xFFFF));
        buf.putLong(snapshot.worldSeed());
        buf.putInt(snapshot.mcDataVersion());
        buf.putShort((short) (paletteBytes.size() & 0xFFFF));
        buf.putInt(chunkPayloads.size());

        for (byte[] state : paletteBytes) {
            buf.putShort((short) (state.length & 0xFFFF));
            buf.put(state);
        }
        for (byte[] cp : chunkPayloads) {
            buf.put(cp);
        }

        byte[] array = buf.array();
        CRC32 crc = new CRC32();
        crc.update(array, 0, payloadSize);
        buf.putInt((int) (crc.getValue() & 0xFFFF_FFFFL));
        return array;
    }

    public static BlockDeltaSnapshot decode(byte[] data) throws CorruptBlockDeltaException {
        if (data == null || data.length < HEADER_SIZE + TRAILER_SIZE) {
            throw new CorruptBlockDeltaException("PSB2 truncated: length=" + (data == null ? 0 : data.length));
        }

        int payloadEnd = data.length - TRAILER_SIZE;
        CRC32 crc = new CRC32();
        crc.update(data, 0, payloadEnd);
        long computedCrc = crc.getValue() & 0xFFFF_FFFFL;

        ByteBuffer buf = ByteBuffer.wrap(data).order(ByteOrder.BIG_ENDIAN);
        long storedCrc = Integer.toUnsignedLong(buf.getInt(payloadEnd));
        if (computedCrc != storedCrc) {
            throw new CorruptBlockDeltaException(String.format(
                    "PSB2 CRC32 mismatch: expected 0x%08X, got 0x%08X", computedCrc, storedCrc));
        }

        byte[] magic = new byte[4];
        buf.get(magic);
        for (int i = 0; i < 4; i++) {
            if (magic[i] != MAGIC_V2[i]) {
                throw new CorruptBlockDeltaException("Invalid magic header (expected PSB2)");
            }
        }

        int version = Short.toUnsignedInt(buf.getShort());
        if (version != FORMAT_VERSION_V2) {
            throw new CorruptBlockDeltaException("Unsupported PSB2 version: " + version);
        }
        int flags = Short.toUnsignedInt(buf.getShort());
        long worldSeed = buf.getLong();
        int mcDataVersion = buf.getInt();
        int paletteCount = Short.toUnsignedInt(buf.getShort());
        if (paletteCount > MAX_PALETTE_SIZE) {
            throw new CorruptBlockDeltaException("Palette count exceeds max " + MAX_PALETTE_SIZE + ": " + paletteCount);
        }
        int chunkCount = Math.toIntExact(Integer.toUnsignedLong(buf.getInt()));

        String[] palette = new String[paletteCount];
        for (int i = 0; i < paletteCount; i++) {
            if (buf.position() + 2 > payloadEnd) {
                throw new CorruptBlockDeltaException("Truncated palette length");
            }
            int stateLen = Short.toUnsignedInt(buf.getShort());
            if (buf.position() + stateLen > payloadEnd) {
                throw new CorruptBlockDeltaException("Truncated palette entry");
            }
            byte[] stateBytes = new byte[stateLen];
            buf.get(stateBytes);
            palette[i] = new String(stateBytes, StandardCharsets.UTF_8);
        }

        TreeMap<ChunkCoord, List<BlockEdit>> chunks = new TreeMap<>();
        for (int c = 0; c < chunkCount; c++) {
            if (buf.position() + CHUNK_COORD_SIZE > payloadEnd) {
                throw new CorruptBlockDeltaException("Truncated chunk header");
            }
            int chunkX = buf.getInt();
            int chunkZ = buf.getInt();
            int runCount = Math.toIntExact(readVarInt(buf, payloadEnd));
            List<BlockEdit> edits = new ArrayList<>();
            int prevIdx = 0;
            for (int r = 0; r < runCount; r++) {
                int delta = Math.toIntExact(readVarInt(buf, payloadEnd));
                int pid = Math.toIntExact(readVarInt(buf, payloadEnd));
                int runLen = Math.toIntExact(readVarInt(buf, payloadEnd));
                if (pid >= paletteCount) {
                    throw new CorruptBlockDeltaException("Invalid paletteId: " + pid);
                }
                if (runLen == 0) {
                    throw new CorruptBlockDeltaException("Invalid zero runLen");
                }
                int startIdx = prevIdx + delta;
                int step = 0;
                if (runLen > 1) {
                    step = Math.toIntExact(readVarInt(buf, payloadEnd));
                }
                String state = palette[pid];
                for (int k = 0; k < runLen; k++) {
                    int idx = startIdx + (k * step);
                    edits.add(new BlockEdit(unflattenX(idx), unflattenY(idx), unflattenZ(idx), state));
                }
                prevIdx = startIdx + (runLen > 1 ? (runLen - 1) * step : 0);
            }
            chunks.put(new ChunkCoord(chunkX, chunkZ), edits);
        }

        if (buf.position() != payloadEnd) {
            throw new CorruptBlockDeltaException("Unexpected trailing bytes before CRC32: " + (payloadEnd - buf.position()));
        }

        return BlockDeltaSnapshot.create(worldSeed, mcDataVersion, chunks);
    }
}
