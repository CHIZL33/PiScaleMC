package dev.piscalemc.delta;

import dev.piscalemc.api.DeltaBridge;
import org.bukkit.Bukkit;
import org.bukkit.World;
import org.bukkit.plugin.Plugin;

import java.nio.file.Path;
import java.util.Objects;
import java.util.logging.Logger;

/**
 * Standalone bootstrap for the PiScaleMC Seed-Delta tracking engine.
 *
 * <p>Implements {@link DeltaBridge} so {@code PiScalePlugin} can hook it cleanly
 * without tight coupling.
 */
public final class DeltaTrackerBootstrap implements DeltaBridge {

    private final DirtyChunkTracker tracker;
    private final DeltaEventListener listener;
    private final Logger logger;

    public DeltaTrackerBootstrap(Path manifestDir, int mcDataVersion, Logger logger) {
        this.logger = logger != null ? logger : Logger.getLogger("PiScaleMC-Delta");
        this.tracker = new DirtyChunkTracker(manifestDir, mcDataVersion, this.logger);
        this.listener = new DeltaEventListener(this.tracker);
    }

    /**
     * Convenience factory for Bukkit/Paper/Folia plugins.
     * Loads existing manifests, registers current world seeds, and registers event listeners.
     */
    public static DeltaTrackerBootstrap start(Plugin plugin, Path manifestDir) {
        Objects.requireNonNull(plugin, "plugin must not be null");
        int dataVersion = resolveServerDataVersion(plugin.getLogger());
        DeltaTrackerBootstrap bootstrap = new DeltaTrackerBootstrap(manifestDir, dataVersion, plugin.getLogger());
        bootstrap.loadAndRegisterWorlds();
        Bukkit.getPluginManager().registerEvents(bootstrap.listener, plugin);
        plugin.getLogger().info("PiScaleMC Delta engine initialized (dirtyChunks="
                + bootstrap.getDirtyCount() + ", dataVersion=" + dataVersion + ")");
        return bootstrap;
    }

    /**
     * Loads persisted manifests and captures seeds for all currently loaded worlds.
     */
    public int loadAndRegisterWorlds() {
        int loaded = tracker.loadExistingManifests();
        try {
            for (World world : Bukkit.getWorlds()) {
                tracker.registerWorld(world.getName(), world.getSeed());
            }
        } catch (Throwable ignored) {
            // Safe when executed outside a live server runtime (e.g., unit tests).
        }
        return loaded;
    }

    @Override
    public void markDirty(String worldName, int chunkX, int chunkZ, String reason) {
        tracker.markDirty(worldName, chunkX, chunkZ, reason);
    }

    public void markDirty(String worldName, int chunkX, int chunkZ, DirtyReason reason) {
        tracker.markDirty(worldName, chunkX, chunkZ, reason);
    }

    @Override
    public int getDirtyCount() {
        return tracker.getDirtyCount();
    }

    public int getDirtyCount(String worldName) {
        return tracker.getDirtyCount(worldName);
    }

    @Override
    public void flush() {
        tracker.flush(false);
    }

    public int flush(boolean force) {
        return tracker.flush(force);
    }

    @Override
    public void setIdleMaintenance(boolean idle) {
        tracker.setIdleMaintenance(idle);
        if (idle) {
            // Coalesce pending dirty-chunk metadata while server is idle.
            tracker.flush(false);
        }
    }

    @Override
    public String getStatusSummary() {
        return "dirty=" + tracker.getDirtyCount()
                + ", flushes=" + tracker.getTotalFlushCount()
                + ", idle=" + tracker.isIdleMaintenance();
    }

    public boolean isIdleMaintenance() {
        return tracker.isIdleMaintenance();
    }

    public DirtyChunkTracker getTracker() {
        return tracker;
    }

    public DeltaEventListener getListener() {
        return listener;
    }

    @SuppressWarnings("deprecation")
    private static int resolveServerDataVersion(Logger logger) {
        try {
            return Bukkit.getUnsafe().getDataVersion();
        } catch (Throwable ex) {
            logger.warning("Could not query server dataVersion; defaulting to 0: " + ex.getMessage());
            return 0;
        }
    }
}
