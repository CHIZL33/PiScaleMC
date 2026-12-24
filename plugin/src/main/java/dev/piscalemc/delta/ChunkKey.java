package dev.piscalemc.delta;

import java.util.Objects;

/**
 * Immutable identifier for a Minecraft chunk with fast region math.
 * Folia-safe: pure value object with zero Bukkit/NMS state.
 */
public record ChunkKey(String worldName, int chunkX, int chunkZ) implements Comparable<ChunkKey> {

    public ChunkKey {
        Objects.requireNonNull(worldName, "worldName must not be null");
        if (worldName.isEmpty()) {
            throw new IllegalArgumentException("worldName must not be empty");
        }
    }

    /**
     * Region X coordinate (Anvil 32x32 chunk region).
     */
    public int regionX() {
        return chunkX >> 5;
    }

    /**
     * Region Z coordinate (Anvil 32x32 chunk region).
     */
    public int regionZ() {
        return chunkZ >> 5;
    }

    /**
     * Local chunk X within its region (0..31).
     */
    public int localX() {
        return chunkX & 31;
    }

    /**
     * Local chunk Z within its region (0..31).
     */
    public int localZ() {
        return chunkZ & 31;
    }

    /**
     * Anvil region file name for this chunk, e.g. {@code r.-1.3.mca}.
     */
    public String regionFileName() {
        return "r." + regionX() + "." + regionZ() + ".mca";
    }

    /**
     * Packs chunk coordinates into a single 64-bit long (X in upper 32 bits, Z in lower 32 bits).
     */
    public long packedCoords() {
        return packCoords(chunkX, chunkZ);
    }

    public static long packCoords(int chunkX, int chunkZ) {
        return (((long) chunkX) << 32) | (chunkZ & 0xFFFF_FFFFL);
    }

    @Override
    public int compareTo(ChunkKey other) {
        int cmp = this.worldName.compareTo(other.worldName);
        if (cmp != 0) {
            return cmp;
        }
        cmp = Integer.compare(this.chunkX, other.chunkX);
        if (cmp != 0) {
            return cmp;
        }
        return Integer.compare(this.chunkZ, other.chunkZ);
    }

    @Override
    public String toString() {
        return worldName + ":" + chunkX + "," + chunkZ;
    }
}
