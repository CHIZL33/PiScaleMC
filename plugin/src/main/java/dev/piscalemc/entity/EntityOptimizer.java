package dev.piscalemc.entity;

import dev.piscalemc.config.ProfileConfig;
import dev.piscalemc.config.ProfileManager;
import org.bukkit.Chunk;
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
    private final AtomicLong suppressedSpawns = new AtomicLong();
    private final AtomicLong mergedItemHints = new AtomicLong();
    private final AtomicLong aiThrottledEntities = new AtomicLong();

    public EntityOptimizer(ProfileManager profileManager) {
        this.profileManager = profileManager;
    }

    @EventHandler(priority = EventPriority.HIGH, ignoreCancelled = true)
    public void onCreatureSpawn(CreatureSpawnEvent event) {
        // Fast-path: reject non-throttled spawn reasons BEFORE any Location/Chunk/entity lookups.
        CreatureSpawnEvent.SpawnReason reason = event.getSpawnReason();
        if (reason != CreatureSpawnEvent.SpawnReason.NATURAL
                && reason != CreatureSpawnEvent.SpawnReason.SPAWNER
                && reason != CreatureSpawnEvent.SpawnReason.PATROL
                && reason != CreatureSpawnEvent.SpawnReason.REINFORCEMENTS) {
            return;
        }

        ProfileConfig profile = profileManager.getActiveProfile();
        LivingEntity entity = event.getEntity();

        // Never suppress protected entities.
        if (isProtectedEntity(entity, profile)) {
            return;
        }

        Chunk chunk = entity.getChunk();
        int cap = profile.entityCapPerChunk();
        int counted = 0;
        for (Entity existing : chunk.getEntities()) {
            if (existing instanceof LivingEntity living && !(living instanceof Player)) {
                if (!isProtectedEntity(living, profile)) {
                    counted++;
                    if (counted >= cap) {
                        event.setCancelled(true);
                        suppressedSpawns.incrementAndGet();
                        return;
                    }
                }
            }
        }
    }

    @EventHandler(priority = EventPriority.MONITOR, ignoreCancelled = true)
    public void onItemSpawn(ItemSpawnEvent event) {
        ProfileConfig profile = profileManager.getActiveProfile();
        if (!profile.itemMergeOnSpawn()) {
            // Fast-path in vanilla-faithful mode: avoid cloning ItemStack or querying nearby entities.
            mergedItemHints.incrementAndGet();
            return;
        }

        Item spawned = event.getEntity();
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
