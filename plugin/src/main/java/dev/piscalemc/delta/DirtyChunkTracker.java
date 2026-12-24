package dev.piscalemc.delta;

import java.io.IOException;
import java.nio.file.DirectoryStream;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicLong;
import java.util.logging.Level;
import java.util.logging.Logger;

/**
 * Thread-safe (Folia-safe) tracker for dirty (player/gameplay-modified) chunks.
 *
 * <p>Uses lock-free concurrent structures on the hot path so event listeners never block
 * region tick threads or trigger microSD I/O. Coalesced flushes atomically write one compact
 * {@code .psdm} binary manifest per modified world.
 */
public final class DirtyChunkTracker {

    private final Path manifestDir;
    private final int mcDataVersion;
    private final Logger logger;

    private final ConcurrentHashMap<ChunkKey, MutableChunkState> dirtyChunks = new ConcurrentHashMap<>();
    private final ConcurrentHashMap<String, Long> worldSeeds = new ConcurrentHashMap<>();
    private final Set<String> modifiedWorldsSinceFlush = ConcurrentHashMap.newKeySet();

    private final AtomicBoolean idleMaintenance = new AtomicBoolean(false);
    private final AtomicLong lastFlushEpochMs = new AtomicLong(0L);
    private final AtomicLong totalFlushCount = new AtomicLong(0L);
    private final AtomicLong totalMarkOperations = new AtomicLong(0L);

    /**
     * Per-chunk mutable state updated atomically via {@link ConcurrentHashMap#compute}.
     */
    private static final class MutableChunkState {
        final AtomicInteger reasonMask = new AtomicInteger(0);
        final AtomicLong editCount = new AtomicLong(0L);
        final AtomicLong lastModifiedEpochMs = new AtomicLong(0L);

        void record(int bit, long nowEpochMs) {
            reasonMask.getAndUpdate(prev -> prev | bit);
            editCount.updateAndGet(prev -> prev < DeltaManifestCodec.MAX_UINT32 ? prev + 1L : prev);
            lastModifiedEpochMs.accumulateAndGet(nowEpochMs, Math::max);
        }

        void merge(int mask, long edits, long modifiedEpochMs) {
            reasonMask.getAndUpdate(prev -> prev | mask);
            editCount.updateAndGet(prev -> Math.min(DeltaManifestCodec.MAX_UINT32, prev + edits));
            lastModifiedEpochMs.accumulateAndGet(modifiedEpochMs, Math::max);
        }

        DeltaManifestCodec.DirtyChunkEntry toEntry(ChunkKey key) {
            return new DeltaManifestCodec.DirtyChunkEntry(
                    key.chunkX(),
                    key.chunkZ(),
                    reasonMask.get() & 0xFFFF,
                    Math.min(DeltaManifestCodec.MAX_UINT32, editCount.get()),
                    lastModifiedEpochMs.get()
            );
        }
    }

    public DirtyChunkTracker(Path manifestDir, int mcDataVersion, Logger logger) {
        this.manifestDir = Objects.requireNonNull(manifestDir, "manifestDir must not be null");
        this.mcDataVersion = mcDataVersion;
        this.logger = logger != null ? logger : Logger.getLogger("PiScaleMC-Delta");
    }

    /**
     * Registers or updates the known world seed for manifest metadata.
     */
    public void registerWorld(String worldName, long seed) {
        if (worldName != null && !worldName.isEmpty()) {
            worldSeeds.put(worldName, seed);
        }
    }

    /**
     * Marks a chunk dirty with the given reason. Safe to call from any Folia region thread.
     */
    public void markDirty(String worldName, int chunkX, int chunkZ, DirtyReason reason) {
        if (worldName == null || worldName.isEmpty() || reason == null) {
            return;
        }
        markDirty(new ChunkKey(worldName, chunkX, chunkZ), reason);
    }

    /**
     * Marks a chunk dirty using a string reason name (for {@code DeltaBridge} compatibility).
     */
    public void markDirty(String worldName, int chunkX, int chunkZ, String reasonName) {
        markDirty(worldName, chunkX, chunkZ, DirtyReason.parseOrManual(reasonName));
    }

    /**
     * Marks a chunk dirty using a pre-constructed {@link ChunkKey}.
     */
    public void markDirty(ChunkKey key, DirtyReason reason) {
        Objects.requireNonNull(key, "key must not be null");
        Objects.requireNonNull(reason, "reason must not be null");

        long now = System.currentTimeMillis();
        MutableChunkState state = dirtyChunks.computeIfAbsent(key, ignored -> new MutableChunkState());
        state.record(reason.bit(), now);
        modifiedWorldsSinceFlush.add(key.worldName());
        totalMarkOperations.incrementAndGet();
    }

    public boolean isDirty(ChunkKey key) {
        return dirtyChunks.containsKey(key);
    }

    public boolean isDirty(String worldName, int chunkX, int chunkZ) {
        return dirtyChunks.containsKey(new ChunkKey(worldName, chunkX, chunkZ));
    }

    public int getDirtyCount() {
        return dirtyChunks.size();
    }

    public int getDirtyCount(String worldName) {
        int count = 0;
        for (ChunkKey key : dirtyChunks.keySet()) {
            if (key.worldName().equals(worldName)) {
                count++;
            }
        }
        return count;
    }

    public long getTotalMarkOperations() {
        return totalMarkOperations.get();
    }

    public long getLastFlushEpochMs() {
        return lastFlushEpochMs.get();
    }

    public long getTotalFlushCount() {
        return totalFlushCount.get();
    }

    public void setIdleMaintenance(boolean idle) {
        idleMaintenance.set(idle);
    }

    public boolean isIdleMaintenance() {
        return idleMaintenance.get();
    }

    public Path getManifestDir() {
        return manifestDir;
    }

    public int getMcDataVersion() {
        return mcDataVersion;
    }

    /**
     * Builds an immutable snapshot manifest for the given world.
     */
    public DeltaManifestCodec.Manifest snapshotForWorld(String worldName) {
        Objects.requireNonNull(worldName, "worldName must not be null");
        List<DeltaManifestCodec.DirtyChunkEntry> entries = new ArrayList<>();
        for (Map.Entry<ChunkKey, MutableChunkState> mapEntry : dirtyChunks.entrySet()) {
            ChunkKey key = mapEntry.getKey();
            if (key.worldName().equals(worldName)) {
                entries.add(mapEntry.getValue().toEntry(key));
            }
        }
        long seed = worldSeeds.getOrDefault(worldName, 0L);
        return DeltaManifestCodec.Manifest.create(
                worldName,
                seed,
                mcDataVersion,
                System.currentTimeMillis(),
                entries
        );
    }

    /**
     * Flushes only worlds that have received new dirty chunk marks since the last flush.
     * Minimizes microSD write amplification.
     *
     * @return number of world manifests written to disk
     */
    public int flush() {
        return flush(false);
    }

    /**
     * Flushes dirty chunk manifests atomically to {@code manifestDir/<worldName>.psdm}.
     *
     * @param force when {@code true}, writes all known worlds even if unchanged since last flush
     * @return number of world manifests written to disk
     */
    public int flush(boolean force) {
        List<String> targets;
        if (force) {
            Set<String> allWorlds = ConcurrentHashMap.newKeySet();
            allWorlds.addAll(worldSeeds.keySet());
            for (ChunkKey key : dirtyChunks.keySet()) {
                allWorlds.add(key.worldName());
            }
            targets = new ArrayList<>(allWorlds);
            modifiedWorldsSinceFlush.clear();
        } else {
            targets = new ArrayList<>(modifiedWorldsSinceFlush);
            modifiedWorldsSinceFlush.removeAll(targets);
        }

        if (targets.isEmpty()) {
            return 0;
        }

        int written = 0;
        for (String worldName : targets) {
            DeltaManifestCodec.Manifest manifest = snapshotForWorld(worldName);
            Path targetPath = manifestPathForWorld(worldName);
            try {
                DeltaManifestCodec.writeAtomic(targetPath, manifest);
                written++;
            } catch (IOException ex) {
                // Re-mark world so the next coalesced flush retries safely.
                modifiedWorldsSinceFlush.add(worldName);
                logger.log(Level.WARNING, "Failed to flush delta manifest for world '" + worldName + "'", ex);
            }
        }

        if (written > 0) {
            lastFlushEpochMs.set(System.currentTimeMillis());
            totalFlushCount.incrementAndGet();
        }
        return written;
    }

    /**
     * Loads all existing {@code *.psdm} manifests from {@link #manifestDir} into memory.
     * Corrupt files are logged and skipped without crashing server startup.
     *
     * @return number of manifests successfully loaded
     */
    public int loadExistingManifests() {
        if (!Files.isDirectory(manifestDir)) {
            return 0;
        }
        int loaded = 0;
        try (DirectoryStream<Path> stream = Files.newDirectoryStream(manifestDir, "*.psdm")) {
            for (Path file : stream) {
                if (loadManifest(file)) {
                    loaded++;
                }
            }
        } catch (IOException ex) {
            logger.log(Level.WARNING, "Failed to scan delta manifest directory: " + manifestDir, ex);
        }
        return loaded;
    }

    /**
     * Loads and merges a single {@code .psdm} manifest file into memory.
     */
    public boolean loadManifest(Path manifestPath) {
        try {
            DeltaManifestCodec.Manifest manifest = DeltaManifestCodec.read(manifestPath);
            worldSeeds.putIfAbsent(manifest.worldName(), manifest.worldSeed());
            for (DeltaManifestCodec.DirtyChunkEntry entry : manifest.entries()) {
                ChunkKey key = new ChunkKey(manifest.worldName(), entry.chunkX(), entry.chunkZ());
                MutableChunkState state = dirtyChunks.computeIfAbsent(key, ignored -> new MutableChunkState());
                state.merge(entry.reasonMask(), entry.editCount(), entry.lastModifiedEpochMs());
            }
            if (manifest.mcDataVersion() != mcDataVersion && mcDataVersion > 0) {
                logger.warning("Loaded delta manifest for '" + manifest.worldName()
                        + "' with MC dataVersion=" + manifest.mcDataVersion()
                        + " (server dataVersion=" + mcDataVersion + "). "
                        + "Do NOT prune untouched chunks until reviewed.");
            }
            return true;
        } catch (IOException ex) {
            logger.log(Level.WARNING, "Skipping invalid/corrupt delta manifest: " + manifestPath, ex);
            return false;
        }
    }

    public Path manifestPathForWorld(String worldName) {
        String safeName = worldName.replaceAll("[^a-zA-Z0-9._-]", "_");
        return manifestDir.resolve(safeName + ".psdm");
    }

    public void clear() {
        dirtyChunks.clear();
        modifiedWorldsSinceFlush.clear();
    }
}
