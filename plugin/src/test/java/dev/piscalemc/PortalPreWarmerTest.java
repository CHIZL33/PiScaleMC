package dev.piscalemc;

import dev.piscalemc.beta.PortalPreWarmer;
import dev.piscalemc.beta.PortalPreWarmer.ChunkCoord;
import org.junit.jupiter.api.Test;

import java.util.UUID;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class PortalPreWarmerTest {

    @Test
    void computesPortalDestinationChunksCorrectly() {
        // Overworld (256, 128) -> Nether (32, 16) -> chunk (2, 1).
        assertEquals(new ChunkCoord(2, 1),
                PortalPreWarmer.computeDestinationChunk("NORMAL", "NETHER", 256, 128));
        // Nether (32, 16) -> Overworld (256, 128) -> chunk (16, 8).
        assertEquals(new ChunkCoord(16, 8),
                PortalPreWarmer.computeDestinationChunk("NETHER", "NORMAL", 32, 16));
        // Overworld -> End platform (100, 0) -> chunk (6, 0).
        assertEquals(new ChunkCoord(6, 0),
                PortalPreWarmer.computeDestinationChunk("NORMAL", "THE_END", -500, 900));
    }

    @Test
    void enforcesPerPlayerCooldown() {
        PortalPreWarmer warmer = new PortalPreWarmer(2_000L);
        UUID p = UUID.randomUUID();
        assertTrue(warmer.tryAcquireCooldown(p, 10_000L));
        assertFalse(warmer.tryAcquireCooldown(p, 10_500L));
        assertFalse(warmer.tryAcquireCooldown(p, 11_999L));
        assertTrue(warmer.tryAcquireCooldown(p, 12_000L));
    }
}
