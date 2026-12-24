package dev.piscalemc;

import dev.piscalemc.beta.BlockDeltaCodec;
import dev.piscalemc.beta.BlockDeltaCodec.BlockDeltaSnapshot;
import dev.piscalemc.beta.BlockDeltaCodec.BlockEdit;
import dev.piscalemc.beta.BlockDeltaCodec.ChunkCoord;
import dev.piscalemc.beta.BlockDeltaCodec.CorruptBlockDeltaException;
import dev.piscalemc.beta.BlockDeltaV2Codec;
import org.junit.jupiter.api.Test;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;

import static org.junit.jupiter.api.Assertions.*;

class BlockDeltaV2CodecTest {

    @Test
    void singleBlockRoundtrip() throws Exception {
        BlockDeltaSnapshot snap = BlockDeltaSnapshot.create(
                42L,
                4189,
                Map.of(new ChunkCoord(3, -4), List.of(new BlockEdit(7, -64, 15, "minecraft:torch")))
        );
        byte[] encoded = BlockDeltaV2Codec.encode(snap);
        assertEquals('P', encoded[0]);
        assertEquals('S', encoded[1]);
        assertEquals('B', encoded[2]);
        assertEquals('2', encoded[3]);

        BlockDeltaSnapshot decoded = BlockDeltaV2Codec.decode(encoded);
        assertEquals(snap.worldSeed(), decoded.worldSeed());
        assertEquals(snap.mcDataVersion(), decoded.mcDataVersion());
        assertEquals(snap.chunks(), decoded.chunks());
    }

    @Test
    void cobblestoneWall100MatchesPythonByteCountAndBeatsV1() throws Exception {
        List<BlockEdit> edits = new ArrayList<>();
        for (int y = 0; y < 10; y++) {
            for (int x = 0; x < 10; x++) {
                edits.add(new BlockEdit(x, 64 + y, 3, "minecraft:cobblestone"));
            }
        }
        BlockDeltaSnapshot wall = BlockDeltaSnapshot.create(
                6465179236303867750L,
                4189,
                Map.of(new ChunkCoord(0, 0), edits)
        );
        byte[] v1 = BlockDeltaCodec.encode(wall);
        byte[] v2 = BlockDeltaV2Codec.encode(wall);

        assertEquals(463, v1.length);
        assertEquals(113, v2.length);
        assertTrue(v2.length < v1.length);

        BlockDeltaSnapshot decoded = BlockDeltaV2Codec.decode(v2);
        assertEquals(100, decoded.totalBlocks());
        assertEquals(wall.chunks(), decoded.chunks());
    }

    @Test
    void airTunnel200MatchesPythonByteCount() throws Exception {
        Map<ChunkCoord, List<BlockEdit>> chunks = new TreeMap<>();
        for (int step = 0; step < 50; step++) {
            int cx = step >> 4;
            int lx = step & 15;
            for (int z : new int[]{5, 6}) {
                for (int y : new int[]{64, 65}) {
                    chunks.computeIfAbsent(new ChunkCoord(cx, 0), ignored -> new ArrayList<>())
                            .add(new BlockEdit(lx, y, z, "minecraft:air"));
                }
            }
        }
        BlockDeltaSnapshot tunnel = BlockDeltaSnapshot.create(6465179236303867750L, 4189, chunks);
        byte[] v1 = BlockDeltaCodec.encode(tunnel);
        byte[] v2 = BlockDeltaV2Codec.encode(tunnel);

        assertEquals(885, v1.length);
        assertEquals(133, v2.length);
        BlockDeltaSnapshot decoded = BlockDeltaV2Codec.decode(v2);
        assertEquals(200, decoded.totalBlocks());
        assertEquals(tunnel.chunks(), decoded.chunks());
    }

    @Test
    void sparseEditsRoundtrip() throws Exception {
        List<BlockEdit> edits = new ArrayList<>();
        for (int i = 0; i < 40; i++) {
            edits.add(new BlockEdit((i * 7) % 16, -60 + (i * 19) % 250, (i * 11) % 16, "minecraft:block_" + (i % 5)));
        }
        BlockDeltaSnapshot snap = BlockDeltaSnapshot.create(-555L, 4189, Map.of(new ChunkCoord(-1, 2), edits));
        BlockDeltaSnapshot decoded = BlockDeltaV2Codec.decode(BlockDeltaV2Codec.encode(snap));
        assertEquals(snap.chunks(), decoded.chunks());
    }

    @Test
    void corruptCrcRejected() {
        BlockDeltaSnapshot snap = BlockDeltaSnapshot.create(
                1234L,
                4189,
                Map.of(new ChunkCoord(0, 0), List.of(new BlockEdit(1, 64, 1, "minecraft:stone")))
        );
        byte[] encoded = BlockDeltaV2Codec.encode(snap);
        encoded[12] ^= (byte) 0x55;
        assertThrows(CorruptBlockDeltaException.class, () -> BlockDeltaV2Codec.decode(encoded));
    }
}
