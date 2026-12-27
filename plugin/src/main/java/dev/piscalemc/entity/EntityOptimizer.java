package dev.piscalemc.entity;

import dev.piscalemc.config.ProfileConfig;
import dev.piscalemc.config.ProfileManager;
import dev.piscalemc.culprit.ChunkCulpritTracker;
import org.bukkit.Chunk;
import org.bukkit.block.Block;
import org.bukkit.entity.Boss;
import org.bukkit.entity.Entity;
import org.bukkit.entity.Item;
import org.bukkit.entity.LivingEntity;
import org.bukkit.entity.Mob;
import org.bukkit.entity.Player;
import org.bukkit.entity.Tameable;
import org.bukkit.entity.Villager;
import org.bukkit.event.EventHandler;
import org.bukkit.event.EventPriority;
import org.bukkit.event.Listener;
import org.bukkit.event.block.BlockRedstoneEvent;
import org.bukkit.event.entity.CreatureSpawnEvent;
import org.bukkit.event.entity.ItemSpawnEvent;
import org.bukkit.inventory.ItemStack;

import java.util.Collection;
import java.util.concurrent.atomic.AtomicLong;

/**
 * Folia-safe entity optimizer respecting {@code vanilla-faithful} vs {@code extreme} profiles.
 *
 * <p>All event handlers only inspect or mutate entities inside the calling region thread
 * (the chunk owning the spawned entity/item), avoiding cross-region contention on Folia.</p>
 */
public final class EntityOptimizer implements Listener {

    private final ProfileManager profileManager;
    private final ChunkCulpritTracker culpritTracker;
    private final AtomicLong suppressedSpawns = new AtomicLong();
    private final AtomicLong mergedItemHints = new AtomicLong();
    private final AtomicLong aiThrottledEntities = new AtomicLong();

    public EntityOptimizer(ProfileManager profileManager) {
        this(profileManager, null);
    }

    public EntityOptimizer(ProfileManager profileManager, ChunkCulpritTracker culpritTracker) {
        this.profileManager = profileManager;
        this.culpritTracker = culpritTracker;
    }

    @EventHandler(priority = EventPriority.HIGH, ignoreCancelled = true)
    public void onCreatureSpawn(CreatureSpawnEvent event) {
        CreatureSpawnEvent.SpawnReason reason = event.getSpawnReason();
        boolean throttleEligible = reason == CreatureSpawnEvent.SpawnReason.NATURAL
                || reason == CreatureSpawnEvent.SpawnReason.SPAWNER
                || reason == CreatureSpawnEvent.SpawnReason.PATROL
                || reason == CreatureSpawnEvent.SpawnReason.REINFORCEMENTS;
        boolean sampleForCulprit = throttleEligible
                || reason == CreatureSpawnEvent.SpawnReason.BREEDING
                || reason == CreatureSpawnEvent.SpawnReason.CURED
                || reason == CreatureSpawnEvent.SpawnReason.BUILD_IRONGOLEM
                || reason == CreatureSpawnEvent.SpawnReason.BUILD_SNOWMAN
                || reason == CreatureSpawnEvent.SpawnReason.VILLAGE_DEFENSE;

        if (!sampleForCulprit) {
            return;
        }

        ProfileConfig profile = profileManager.getActiveProfile();
        LivingEntity entity = event.getEntity();
        boolean entityProtected = isProtectedEntity(entity, profile);

        // If we are not throttling this spawn and culprit tracking is disabled, exit immediately.
        if ((!throttleEligible || entityProtected)
                && (culpritTracker == null || !culpritTracker.isEnabled())) {
            return;
        }

        Chunk chunk = entity.getChunk();
        String worldName = chunk.getWorld().getName();
        int chunkX = chunk.getX();
        int chunkZ = chunk.getZ();

        int cap = profile.entityCapPerChunk();
        if (throttleEligible && !entityProtected
                && culpritTracker != null && culpritTracker.isChunkHot(worldName, chunkX, chunkZ)) {
            // Surgical isolation: tighten cap inside ONLY the hot culprit chunk first.
            cap = Math.max(4, cap / 2);
        }

        int counted = 0;
        int totalEntities = 0;
        int villagers = 0;
        int items = 0;
        int mobs = 0;
        String chunkPlayer = null;
        boolean cancelSpawn = false;

        // Strictly inspect only entities in this chunk (same Folia region thread!).
        for (Entity existing : chunk.getEntities()) {
            totalEntities++;
            if (existing instanceof Player p) {
                if (chunkPlayer == null) {
                    chunkPlayer = p.getName();
                }
                continue;
            }
            if (existing instanceof Item) {
                items++;
                continue;
            }
            if (existing instanceof Villager) {
                villagers++;
            }
            if (existing instanceof Mob) {
                mobs++;
            }
            if (throttleEligible && !entityProtected
                    && existing instanceof LivingEntity living && !isProtectedEntity(living, profile)) {
                counted++;
                if (counted >= cap) {
                    cancelSpawn = true;
                }
            }
        }

        if (culpritTracker != null && culpritTracker.isEnabled() && totalEntities >= Math.min(cap, 12)) {
            culpritTracker.recordChunkSnapshot(
                    worldName, chunkX, chunkZ, totalEntities, villagers, items, mobs, chunkPlayer
            );
        }

        if (cancelSpawn) {
            event.setCancelled(true);
            suppressedSpawns.incrementAndGet();
        }
    }

    @EventHandler(priority = EventPriority.MONITOR, ignoreCancelled = true)
    public void onItemSpawn(ItemSpawnEvent event) {
        ProfileConfig profile = profileManager.getActiveProfile();
        Item spawned = event.getEntity();

        if (culpritTracker != null && culpritTracker.isEnabled()) {
            Chunk chunk = spawned.getChunk();
            Entity[] entities = chunk.getEntities();
            if (entities.length >= 16) {
                int villagers = 0;
                int items = 0;
                int mobs = 0;
                String chunkPlayer = null;
                for (Entity e : entities) {
                    if (e instanceof Player p) {
                        if (chunkPlayer == null) chunkPlayer = p.getName();
                    } else if (e instanceof Item) {
                        items++;
                    } else if (e instanceof Villager) {
                        villagers++;
                    } else if (e instanceof Mob) {
                        mobs++;
                    }
                }
                culpritTracker.recordChunkSnapshot(
                        chunk.getWorld().getName(), chunk.getX(), chunk.getZ(),
                        entities.length, villagers, items, mobs, chunkPlayer
                );
            }
        }

        if (!profile.itemMergeOnSpawn()) {
            // Fast-path in vanilla-faithful mode: avoid cloning ItemStack or querying nearby entities.
            mergedItemHints.incrementAndGet();
            return;
        }
        ItemStack stack = spawned.getItemStack();
        int amount = stack.getAmount();
        if (amount >= stack.getMaxStackSize()) {
            return;
        }

        double radius = Math.min(profile.itemMergeRadiusHint(), 6.0);
        // In extreme mode, merge directly with a matching nearby item in the same region thread.
        Collection<Entity> nearby = spawned.getNearbyEntities(radius, radius * 0.5, radius);
        for (Entity candidate : nearby) {
            if (candidate == spawned || !(candidate instanceof Item other) || !other.isValid()) {
                continue;
            }
            ItemStack otherStack = other.getItemStack();
            if (otherStack.isSimilar(stack)) {
                int space = otherStack.getMaxStackSize() - otherStack.getAmount();
                if (space > 0) {
                    int moved = Math.min(space, amount);
                    otherStack.setAmount(otherStack.getAmount() + moved);
                    other.setItemStack(otherStack);
                    if (moved >= amount) {
                        spawned.remove();
                    } else {
                        stack.setAmount(amount - moved);
                        spawned.setItemStack(stack);
                    }
                    mergedItemHints.incrementAndGet();
                    return;
                }
            }
        }
    }

    @EventHandler(priority = EventPriority.MONITOR, ignoreCancelled = true)
    public void onRedstoneChange(BlockRedstoneEvent event) {
        if (culpritTracker == null || !culpritTracker.isEnabled()) {
            return;
        }
        if (event.getNewCurrent() == event.getOldCurrent()) {
            return;
        }
        Block block = event.getBlock();
        culpritTracker.recordRedstoneEvent(
                block.getWorld().getName(),
                block.getX() >> 4,
                block.getZ() >> 4
        );
    }

    /**
     * Applies distant AI throttling to a mob if it is farther than the active profile's
     * {@code distantAiRangeBlocks} from the nearest player and is not protected.
     *
     * <p>Must be called from the region/entity thread owning {@code entity}.</p>
     */
    public boolean applyDistantAiPolicy(Mob entity, double nearestPlayerDistanceBlocks) {
        ProfileConfig profile = profileManager.getActiveProfile();
        if (isProtectedEntity(entity, profile)) {
            if (!entity.isAware()) {
                entity.setAware(true);
            }
            return false;
        }
        boolean shouldBeAware = nearestPlayerDistanceBlocks <= profile.distantAiRangeBlocks();
        if (entity.isAware() != shouldBeAware) {
            entity.setAware(shouldBeAware);
            if (!shouldBeAware) {
                aiThrottledEntities.incrementAndGet();
            }
            return true;
        }
        return false;
    }

    public boolean isProtectedEntity(Entity entity, ProfileConfig profile) {
        if (entity instanceof Player) {
            return true;
        }
        if (profile.protectNamedEntities() && entity.customName() != null) {
            return true;
        }
        if (profile.protectBossEntities() && entity instanceof Boss) {
            return true;
        }
        if (profile.protectTamedEntities() && entity instanceof Tameable tameable && tameable.isTamed()) {
            return true;
        }
        if (profile.protectTradingVillagers() && entity instanceof Villager villager) {
            // Protect villagers that have locked in a profession/trades (experience > 0 or non-NONE).
            if (villager.getVillagerExperience() > 0 || villager.getProfession() != Villager.Profession.NONE) {
                return true;
            }
        }
        return false;
    }

    public long getSuppressedSpawns() {
        return suppressedSpawns.get();
    }

    public long getMergedItemHints() {
        return mergedItemHints.get();
    }

    public long getAiThrottledEntities() {
        return aiThrottledEntities.get();
    }
}
