package dev.piscalemc;

import dev.piscalemc.beta.BlockDeltaCodec;
import dev.piscalemc.beta.BlockDeltaCodec.BlockDeltaSnapshot;
import dev.piscalemc.beta.BlockDeltaCodec.BlockEdit;
import dev.piscalemc.beta.BlockDeltaCodec.ChunkCoord;
import dev.piscalemc.beta.BlockDeltaCodec.CorruptBlockDeltaException;
import org.junit.jupiter.api.Test;

import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.*;

class BlockDeltaCodecTest {

    @Test
    void packUnpackHandlesNegativeAndHighY() {
        int packed = BlockDeltaCodec.packBlockRecord(15, -64, 7, 4095);
        assertEquals(15, BlockDeltaCodec.unpackLocalX(packed));
        assertEquals(7, BlockDeltaCodec.unpackLocalZ(packed));
        assertEquals(-64, BlockDeltaCodec.unpackLocalY(packed));
        assertEquals(4095, BlockDeltaCodec.unpackPaletteId(packed));

        int packedHigh = BlockDeltaCodec.packBlockRecord(0, 320, 15, 0);
        assertEquals(0, BlockDeltaCodec.unpackLocalX(packedHigh));
        assertEquals(15, BlockDeltaCodec.unpackLocalZ(packedHigh));
        assertEquals(320, BlockDeltaCodec.unpackLocalY(packedHigh));
        assertEquals(0, BlockDeltaCodec.unpackPaletteId(packedHigh));
    }

    @Test
    void encodeDecodeRoundtripMatchesFixture() throws Exception {
        Map<ChunkCoord, List<BlockEdit>> chunks = Map.of(
                new ChunkCoord(0, -1), List.of(
                        new BlockEdit(3, 64, 9, "minecraft:oak_planks"),
                        new BlockEdit(4, -58, 12, "minecraft:air")
                ),
                new ChunkCoord(-2, 5), List.of(
                        new BlockEdit(0, 120, 15, "minecraft:oak_planks")
                )
        );
        BlockDeltaSnapshot original = BlockDeltaSnapshot.create(6465179236303867750L, 4189, chunks);
        byte[] encoded = BlockDeltaCodec.encode(original);

        assertEquals('P', encoded[0]);
        assertEquals('S', encoded[1]);
        assertEquals('B', encoded[2]);
        assertEquals('D', encoded[3]);

        // Deterministic layout: 26B header + palette(2+20 + 2+13) + 2*10B chunk headers + 3*4B blocks + 4B CRC32
        assertEquals(26 + (2 + 20) + (2 + 13) + (2 * 10) + (3 * 4) + 4, encoded.length);

        BlockDeltaSnapshot decoded = BlockDeltaCodec.decode(encoded);
        assertEquals(original.worldSeed(), decoded.worldSeed());
        assertEquals(original.mcDataVersion(), decoded.mcDataVersion());
        assertEquals(original.totalBlocks(), decoded.totalBlocks());
        assertEquals(original.chunks(), decoded.chunks());
    }

    @Test
    void crcCorruptionRejected() {
        BlockDeltaSnapshot snap = BlockDeltaSnapshot.create(
                1234L,
                4189,
                Map.of(new ChunkCoord(0, 0), List.of(new BlockEdit(1, 64, 1, "minecraft:stone")))
        );
        byte[] encoded = BlockDeltaCodec.encode(snap);
        encoded[10] ^= (byte) 0xFF;
        assertThrows(CorruptBlockDeltaException.class, () -> BlockDeltaCodec.decode(encoded));
    }

    @Test
    void invalidCoordinatesRejected() {
        assertThrows(IllegalArgumentException.class, () -> new BlockEdit(16, 64, 0, "minecraft:stone"));
        assertThrows(IllegalArgumentException.class, () -> new BlockEdit(0, -65, 0, "minecraft:stone"));
        assertThrows(IllegalArgumentException.class, () -> new BlockEdit(0, 64, -1, "minecraft:stone"));
    }
}
