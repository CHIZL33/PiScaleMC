package dev.piscalemc.beta;

import org.bukkit.World;

import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;

/**
 * Experimental portal destination chunk pre-warmer (gated strictly behind
 * {@code modules.beta_experiments: true}).
 *
 * <p>Uses Folia-safe {@link World#getChunkAtAsync(int, int)} with a per-player
 * cooldown so Nether/End arrivals do not stall a region thread on cold reads.</p>
 */
public final class PortalPreWarmer {

    public static final long DEFAULT_COOLDOWN_MS = 2_000L;

    public record ChunkCoord(int chunkX, int chunkZ) {}

    private final ConcurrentHashMap<UUID, Long> lastWarmEpochMs = new ConcurrentHashMap<>();
    private final long cooldownMs;

    public PortalPreWarmer() {
        this(DEFAULT_COOLDOWN_MS);
    }

    public PortalPreWarmer(long cooldownMs) {
        this.cooldownMs = Math.max(250L, cooldownMs);
    }

    /**
     * Computes destination chunk coordinates for vanilla portal scaling.
     *
     * @param fromEnv environment name of origin ({@code NORMAL}, {@code NETHER}, {@code THE_END})
     * @param toEnv   environment name of destination ({@code NORMAL}, {@code NETHER}, {@code THE_END})
     * @param blockX  origin block X
     * @param blockZ  origin block Z
     */
    public static ChunkCoord computeDestinationChunk(String fromEnv, String toEnv, int blockX, int blockZ) {
        if ("THE_END".equals(toEnv)) {
            // Vanilla End obsidian spawn platform at (100, 49, 0) -> chunk (6, 0).
            return new ChunkCoord(100 >> 4, 0);
        }
        if ("NORMAL".equals(fromEnv) && "NETHER".equals(toEnv)) {
            int destX = Math.floorDiv(blockX, 8);
            int destZ = Math.floorDiv(blockZ, 8);
            return new ChunkCoord(destX >> 4, destZ >> 4);
        }
        if ("NETHER".equals(fromEnv) && "NORMAL".equals(toEnv)) {
            int destX = blockX * 8;
            int destZ = blockZ * 8;
            return new ChunkCoord(destX >> 4, destZ >> 4);
        }
        return new ChunkCoord(blockX >> 4, blockZ >> 4);
    }

    /**
     * Returns {@code true} and records the timestamp if the player is off cooldown.
     */
    public boolean tryAcquireCooldown(UUID playerId, long nowMs) {
        if (playerId == null) {
            return false;
        }
        Long prev = lastWarmEpochMs.get(playerId);
        if (prev != null && (nowMs - prev) < cooldownMs) {
            return false;
        }
        lastWarmEpochMs.put(playerId, nowMs);
        return true;
    }

    /**
     * Asynchronously pre-warms the destination chunk if the player is off cooldown.
     */
    public boolean preWarmDestinationAsync(UUID playerId, World dest, int chunkX, int chunkZ) {
        if (dest == null || !tryAcquireCooldown(playerId, System.currentTimeMillis())) {
            return false;
        }
        dest.getChunkAtAsync(chunkX, chunkZ);
        return true;
    }
}
