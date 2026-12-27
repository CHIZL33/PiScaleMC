package dev.piscalemc.culprit;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;
import java.util.Objects;
import java.util.concurrent.ConcurrentHashMap;

/**
 * Folia-safe per-chunk "Lag Culprit" tracker.
 *
 * <p>Records per-chunk entity counts (total, villagers, items, mobs), optional
 * nearest-player hint (read strictly within the owning region thread), and
 * redstone/hopper pressure score. Enables surgical per-chunk throttling and
 * plain-English {@code /piscalemc top} diagnostics without punishing the whole
 * server when one farm explodes.</p>
 */
public final class ChunkCulpritTracker {

    public static final int DEFAULT_HOT_ENTITY_THRESHOLD = 60;
    public static final int DEFAULT_VILLAGER_WEIGHT = 2;
    public static final long DEFAULT_STALE_EXPIRY_MS = 120_000L;
    public static final int MAX_TRACKED_CHUNKS = 2048;

    public record ChunkKey(String world, int chunkX, int chunkZ) {
        public ChunkKey {
            Objects.requireNonNull(world, "world");
        }
    }

    public record ChunkHeat(
            String world,
            int chunkX,
            int chunkZ,
            int totalEntities,
            int villagers,
            int items,
            int mobs,
            int redstoneEvents,
            String nearestPlayer,
            int heatScore,
            boolean throttled,
            long updatedEpochMs
    ) {
        /**
         * Formats a human-readable line for {@code /piscalemc top}.
         */
        public String formatPlainEnglish() {
            StringBuilder sb = new StringBuilder(96);
            sb.append("Chunk [").append(chunkX).append(", ").append(chunkZ)
                    .append("] (").append(world).append(')');
            if (nearestPlayer != null && !nearestPlayer.isBlank()) {
                sb.append(" near ").append(nearestPlayer);
            }
            sb.append(": ").append(totalEntities).append(" entities (")
                    .append(villagers).append(" villagers, ")
                    .append(items).append(" items)");
            if (redstoneEvents > 0) {
                sb.append(", ").append(redstoneEvents).append(" redstone");
            }
            sb.append(" — score ").append(heatScore);
            if (throttled) {
                sb.append(" [THROTTLED]");
            }
            return sb.toString();
        }
    }

    private final ConcurrentHashMap<ChunkKey, ChunkHeat> heatMap = new ConcurrentHashMap<>();
    private volatile boolean enabled;
    private volatile int hotEntityThreshold;
    private volatile int villagerWeight;
    private final long staleExpiryMs;

    public ChunkCulpritTracker() {
        this(true, DEFAULT_HOT_ENTITY_THRESHOLD, DEFAULT_VILLAGER_WEIGHT, DEFAULT_STALE_EXPIRY_MS);
    }

    public ChunkCulpritTracker(boolean enabled, int hotEntityThreshold, int villagerWeight) {
        this(enabled, hotEntityThreshold, villagerWeight, DEFAULT_STALE_EXPIRY_MS);
    }

    public ChunkCulpritTracker(boolean enabled, int hotEntityThreshold, int villagerWeight, long staleExpiryMs) {
        this.enabled = enabled;
        this.hotEntityThreshold = Math.max(8, hotEntityThreshold);
        this.villagerWeight = Math.max(1, villagerWeight);
        this.staleExpiryMs = Math.max(5_000L, staleExpiryMs);
    }

    public void updateSettings(boolean enabled, int hotEntityThreshold, int villagerWeight) {
        this.enabled = enabled;
        this.hotEntityThreshold = Math.max(8, hotEntityThreshold);
        this.villagerWeight = Math.max(1, villagerWeight);
    }

    public boolean isEnabled() {
        return enabled;
    }

    public int getHotEntityThreshold() {
        return hotEntityThreshold;
    }

    public int getVillagerWeight() {
        return villagerWeight;
    }

    /**
     * Pure deterministic heat score formula.
     * Villagers carry extra weight ({@code villagerWeight}) because trading/AI
     * pathfinding is disproportionately expensive on 4-core ARM64 CPUs.
     */
    public static int computeHeatScore(int totalEntities, int villagers, int redstoneEvents, int villagerWeight) {
        int safeTotal = Math.max(0, totalEntities);
        int safeVillagers = Math.max(0, Math.min(safeTotal, villagers));
        int safeRedstone = Math.max(0, redstoneEvents);
        int safeWeight = Math.max(1, villagerWeight);
        int nonVillagers = safeTotal - safeVillagers;
        return nonVillagers + (safeVillagers * safeWeight) + safeRedstone;
    }

    public ChunkHeat recordChunkSnapshot(
            String world,
            int chunkX,
            int chunkZ,
            int totalEntities,
            int villagers,
            int items,
            int mobs,
            String nearestPlayer
    ) {
        return recordChunkSnapshot(
                world, chunkX, chunkZ, totalEntities, villagers, items, mobs,
                0, nearestPlayer, System.currentTimeMillis()
        );
    }

    public ChunkHeat recordChunkSnapshot(
            String world,
            int chunkX,
            int chunkZ,
            int totalEntities,
            int villagers,
            int items,
            int mobs,
            int redstoneEvents,
            String nearestPlayer,
            long nowMs
    ) {
        if (!enabled || world == null || world.isBlank()) {
            return null;
        }
        ChunkKey key = new ChunkKey(world, chunkX, chunkZ);
        if (!heatMap.containsKey(key) && heatMap.size() >= MAX_TRACKED_CHUNKS) {
            evictIfOverCapacity(nowMs);
        }
        return heatMap.compute(key, (k, previous) -> {
            int combinedRedstone = redstoneEvents;
            if (previous != null && (nowMs - previous.updatedEpochMs()) < staleExpiryMs && redstoneEvents == 0) {
                // Gently decay prior redstone pressure rather than dropping immediately.
                combinedRedstone = previous.redstoneEvents() / 2;
            }
            if (totalEntities <= 0 && combinedRedstone <= 0) {
                return null;
            }
            int score = computeHeatScore(totalEntities, villagers, combinedRedstone, villagerWeight);
            boolean throttled = totalEntities >= hotEntityThreshold || score >= hotEntityThreshold;
            return new ChunkHeat(
                    world,
                    chunkX,
                    chunkZ,
                    Math.max(0, totalEntities),
                    Math.max(0, villagers),
                    Math.max(0, items),
                    Math.max(0, mobs),
                    Math.max(0, combinedRedstone),
                    nearestPlayer,
                    score,
                    throttled,
                    nowMs
            );
        });
    }

    /**
     * Atomically records a single redstone power transition in the given chunk.
     * Zero extra allocations beyond key lookup on an already-tracked chunk.
     */
    public ChunkHeat recordRedstoneEvent(String world, int chunkX, int chunkZ) {
        return recordRedstoneEvent(world, chunkX, chunkZ, System.currentTimeMillis());
    }

    public ChunkHeat recordRedstoneEvent(String world, int chunkX, int chunkZ, long nowMs) {
        if (!enabled || world == null || world.isBlank()) {
            return null;
        }
        ChunkKey key = new ChunkKey(world, chunkX, chunkZ);
        if (!heatMap.containsKey(key) && heatMap.size() >= MAX_TRACKED_CHUNKS) {
            evictIfOverCapacity(nowMs);
        }
        return heatMap.compute(key, (k, previous) -> {
            int totalEntities = previous != null && (nowMs - previous.updatedEpochMs()) < staleExpiryMs
                    ? previous.totalEntities() : 0;
            int villagers = previous != null && (nowMs - previous.updatedEpochMs()) < staleExpiryMs
                    ? previous.villagers() : 0;
            int items = previous != null && (nowMs - previous.updatedEpochMs()) < staleExpiryMs
                    ? previous.items() : 0;
            int mobs = previous != null && (nowMs - previous.updatedEpochMs()) < staleExpiryMs
                    ? previous.mobs() : 0;
            int redstone = previous != null && (nowMs - previous.updatedEpochMs()) < staleExpiryMs
                    ? Math.min(100_000, previous.redstoneEvents() + 1) : 1;
            String nearest = previous != null ? previous.nearestPlayer() : null;
            int score = computeHeatScore(totalEntities, villagers, redstone, villagerWeight);
            boolean throttled = totalEntities >= hotEntityThreshold || score >= hotEntityThreshold;
            return new ChunkHeat(
                    world, chunkX, chunkZ, totalEntities, villagers, items, mobs,
                    redstone, nearest, score, throttled, nowMs
            );
        });
    }

    private void evictIfOverCapacity(long nowMs) {
        heatMap.entrySet().removeIf(e -> (nowMs - e.getValue().updatedEpochMs()) > staleExpiryMs);
        if (heatMap.size() < MAX_TRACKED_CHUNKS) {
            return;
        }
        // Evict lowest-heat entry batches to bound memory strictly.
        List<HeatEntry> snapshot = new ArrayList<>(heatMap.size());
        for (var e : heatMap.entrySet()) {
            snapshot.add(new HeatEntry(e.getKey(), e.getValue().heatScore()));
        }
        snapshot.sort(Comparator.comparingInt(e -> e.score));
        int toRemove = Math.max(1, (heatMap.size() - MAX_TRACKED_CHUNKS) + 64);
        for (int i = 0; i < Math.min(toRemove, snapshot.size()); i++) {
            heatMap.remove(snapshot.get(i).key);
        }
    }

    private record HeatEntry(ChunkKey key, int score) {}

    public boolean isChunkHot(String world, int chunkX, int chunkZ) {
        return isChunkHot(world, chunkX, chunkZ, System.currentTimeMillis());
    }

    public boolean isChunkHot(String world, int chunkX, int chunkZ, long nowMs) {
        if (!enabled || world == null) {
            return false;
        }
        ChunkHeat heat = heatMap.get(new ChunkKey(world, chunkX, chunkZ));
        if (heat == null) {
            return false;
        }
        if ((nowMs - heat.updatedEpochMs()) > staleExpiryMs) {
            heatMap.remove(new ChunkKey(world, chunkX, chunkZ), heat);
            return false;
        }
        return heat.throttled();
    }

    public List<ChunkHeat> topCulprits(int limit) {
        return topCulprits(limit, System.currentTimeMillis());
    }

    public List<ChunkHeat> topCulprits(int limit, long nowMs) {
        if (limit <= 0 || heatMap.isEmpty()) {
            return List.of();
        }
        List<ChunkHeat> active = new ArrayList<>();
        for (var entry : heatMap.entrySet()) {
            ChunkHeat heat = entry.getValue();
            if ((nowMs - heat.updatedEpochMs()) > staleExpiryMs) {
                heatMap.remove(entry.getKey(), heat);
            } else {
                active.add(heat);
            }
        }
        active.sort(Comparator.comparingInt(ChunkHeat::heatScore).reversed());
        return active.size() <= limit ? active : List.copyOf(active.subList(0, limit));
    }

    public int trackedCount() {
        return heatMap.size();
    }

    public void clear() {
        heatMap.clear();
    }
}
