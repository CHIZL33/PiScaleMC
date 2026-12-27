package dev.piscalemc;

import dev.piscalemc.culprit.ChunkCulpritTracker;
import dev.piscalemc.culprit.ChunkCulpritTracker.ChunkHeat;
import org.junit.jupiter.api.Test;

import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class ChunkCulpritTrackerTest {

    @Test
    void ranksHotChunksByWeightedScoreAndFormatsPlainEnglish() {
        ChunkCulpritTracker tracker = new ChunkCulpritTracker(true, 60, 2, 120_000L);
        long t0 = 1_000_000L;

        tracker.recordChunkSnapshot("world", 0, 0, 20, 2, 4, 14, 0, "Steve", t0);
        ChunkHeat hot = tracker.recordChunkSnapshot("world", 14, -8, 130, 78, 22, 30, 0, "Alex", t0);

        assertFalse(tracker.isChunkHot("world", 0, 0, t0));
        assertTrue(tracker.isChunkHot("world", 14, -8, t0));
        // 52 non-villagers + 78*2 villagers = 208
        assertEquals(208, hot.heatScore());

        String text = hot.formatPlainEnglish();
        assertTrue(text.contains("Chunk [14, -8] (world) near Alex"));
        assertTrue(text.contains("130 entities (78 villagers, 22 items)"));
        assertTrue(text.contains("score 208"));
        assertTrue(text.contains("[THROTTLED]"));

        List<ChunkHeat> top = tracker.topCulprits(5, t0);
        assertEquals(2, top.size());
        assertEquals(14, top.get(0).chunkX());
        assertEquals(0, top.get(1).chunkX());
    }

    @Test
    void prunesStaleChunksAndRespectsDisabledFlag() {
        ChunkCulpritTracker tracker = new ChunkCulpritTracker(true, 60, 2, 10_000L);
        tracker.recordChunkSnapshot("world", 5, 5, 90, 10, 5, 75, 0, null, 1_000L);
        assertTrue(tracker.isChunkHot("world", 5, 5, 5_000L));
        // Past stale expiry (10s)
        assertFalse(tracker.isChunkHot("world", 5, 5, 15_000L));
        assertTrue(tracker.topCulprits(5, 15_000L).isEmpty());

        tracker.updateSettings(false, 60, 2);
        tracker.recordChunkSnapshot("world", 1, 1, 200, 50, 0, 150, 0, null, 20_000L);
        assertFalse(tracker.isChunkHot("world", 1, 1, 20_000L));
    }

    @Test
    void recordsRedstoneEventsAtomicallyAndCapsMapSize() {
        ChunkCulpritTracker tracker = new ChunkCulpritTracker(true, 60, 2, 120_000L);
        long t0 = 5_000L;
        for (int i = 0; i < 65; i++) {
            tracker.recordRedstoneEvent("world", 3, 4, t0);
        }
        assertTrue(tracker.isChunkHot("world", 3, 4, t0));
        ChunkHeat hot = tracker.topCulprits(1, t0).get(0);
        assertEquals(65, hot.redstoneEvents());
        assertTrue(hot.formatPlainEnglish().contains("65 redstone"));

        // Verify strict upper bound eviction (never grows unboundedly).
        for (int i = 0; i < ChunkCulpritTracker.MAX_TRACKED_CHUNKS + 200; i++) {
            tracker.recordChunkSnapshot("world", i, 0, 10, 0, 0, 10, 0, null, t0);
        }
        assertTrue(tracker.trackedCount() <= ChunkCulpritTracker.MAX_TRACKED_CHUNKS);
    }
}
