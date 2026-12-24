package dev.piscalemc.api;

/**
 * Minimal decoupled contract between PiScaleMC core and the optional
 * {@code dev.piscalemc.delta} dirty-chunk tracking module.
 *
 * <p>Implementations must be thread-safe and Folia-safe (non-blocking on
 * region tick threads).</p>
 */
public interface DeltaBridge {

    /**
     * Marks a chunk as modified.
     *
     * @param worldName world name containing the chunk
     * @param chunkX    chunk X coordinate
     * @param chunkZ    chunk Z coordinate
     * @param reason    short reason label (e.g., {@code BLOCK_PLACE}, {@code MANUAL})
     */
    void markDirty(String worldName, int chunkX, int chunkZ, String reason);

    /**
     * Returns the current number of tracked dirty chunks awaiting or retained in the manifest.
     */
    int getDirtyCount();

    /**
     * Atomically flushes the dirty-chunk manifest to disk.
     * Safe to invoke from an async scheduler thread or during shutdown.
     */
    void flush();

    /**
     * Informs the delta module whether the server is currently in idle maintenance mode
     * (0 online players after the configured idle delay).
     */
    void setIdleMaintenance(boolean idle);

    /**
     * Optional human-readable status summary for {@code /piscalemc status}.
     */
    default String getStatusSummary() {
        return "dirty=" + getDirtyCount();
    }

    /**
     * Safe no-op implementation used when the optional delta module is not present.
     */
    static DeltaBridge noop() {
        return NoopDeltaBridge.INSTANCE;
    }

    enum NoopDeltaBridge implements DeltaBridge {
        INSTANCE;

        @Override
        public void markDirty(String worldName, int chunkX, int chunkZ, String reason) {
            // No-op when delta module is absent.
        }

        @Override
        public int getDirtyCount() {
            return 0;
        }

        @Override
        public void flush() {
            // No-op when delta module is absent.
        }

        @Override
        public void setIdleMaintenance(boolean idle) {
            // No-op when delta module is absent.
        }

        @Override
        public String getStatusSummary() {
            return "delta=disabled (standalone mode)";
        }
    }
}
