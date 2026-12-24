package dev.piscalemc.hub;

import dev.piscalemc.scheduler.PlatformScheduler;
import org.bukkit.Bukkit;
import org.bukkit.Location;
import org.bukkit.Material;
import org.bukkit.World;
import org.bukkit.block.Block;
import org.bukkit.entity.Player;

import java.util.EnumSet;
import java.util.Random;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ThreadLocalRandom;
import java.util.logging.Logger;

/**
 * Folia-safe asynchronous random teleport ({@code /rtp}) service.
 *
 * <p>Uses {@link World#getChunkAtAsync(int, int)}, region-thread safety inspection,
 * and {@link Player#teleportAsync(Location)} so it never blocks a tick thread or
 * touches chunks owned by another Folia region.</p>
 */
public final class SafeRtpService {

    private static final Set<Material> UNSAFE_GROUND = EnumSet.of(
            Material.AIR,
            Material.CAVE_AIR,
            Material.VOID_AIR,
            Material.WATER,
            Material.LAVA,
            Material.MAGMA_BLOCK,
            Material.FIRE,
            Material.SOUL_FIRE,
            Material.CACTUS,
            Material.CAMPFIRE,
            Material.SOUL_CAMPFIRE,
            Material.SWEET_BERRY_BUSH,
            Material.POWDER_SNOW,
            Material.POINTED_DRIPSTONE
    );

    private final PlatformScheduler scheduler;
    private final Logger logger;
    private final ConcurrentHashMap<UUID, Long> lastRtpEpochMs = new ConcurrentHashMap<>();

    private volatile String survivalWorldName;
    private volatile int minRadius;
    private volatile int maxRadius;
    private volatile int cooldownSeconds;
    private volatile int maxAttempts;

    public SafeRtpService(
            PlatformScheduler scheduler,
            Logger logger,
            String survivalWorldName,
            int minRadius,
            int maxRadius,
            int cooldownSeconds,
            int maxAttempts
    ) {
        this.scheduler = scheduler;
        this.logger = logger;
        updateSettings(survivalWorldName, minRadius, maxRadius, cooldownSeconds, maxAttempts);
    }

    public void updateSettings(
            String survivalWorldName,
            int minRadius,
            int maxRadius,
            int cooldownSeconds,
            int maxAttempts
    ) {
        this.survivalWorldName = (survivalWorldName == null || survivalWorldName.isBlank())
                ? "world" : survivalWorldName.trim();
        this.minRadius = Math.max(16, minRadius);
        this.maxRadius = Math.max(this.minRadius + 32, maxRadius);
        this.cooldownSeconds = Math.max(0, cooldownSeconds);
        this.maxAttempts = Math.max(1, Math.min(32, maxAttempts));
    }

    public long getRemainingCooldownSeconds(UUID playerId) {
        Long lastUsed = lastRtpEpochMs.get(playerId);
        if (lastUsed == null) {
            return 0L;
        }
        return remainingCooldownSeconds(lastUsed, cooldownSeconds, System.currentTimeMillis());
    }

    public void startRtp(Player player, boolean bypassCooldown) {
        if (player == null || !player.isOnline()) {
            return;
        }
        World world = Bukkit.getWorld(survivalWorldName);
        if (world == null) {
            player.sendMessage("[PiScaleMC] Survival world '" + survivalWorldName + "' is not loaded.");
            return;
        }

        UUID playerId = player.getUniqueId();
        if (!bypassCooldown) {
            long waitSec = getRemainingCooldownSeconds(playerId);
            if (waitSec > 0L) {
                player.sendMessage("[PiScaleMC] /rtp is on cooldown. Try again in " + waitSec + "s.");
                return;
            }
        }

        Location spawn = world.getSpawnLocation();
        int centerX = spawn.getBlockX();
        int centerZ = spawn.getBlockZ();
        player.sendMessage("[PiScaleMC] Searching for a safe spot in " + world.getName() + "...");
        attemptLocation(player, world, centerX, centerZ, 1);
    }

    private void attemptLocation(Player player, World world, int centerX, int centerZ, int attempt) {
        if (!player.isOnline()) {
            return;
        }
        if (attempt > maxAttempts) {
            player.sendMessage("[PiScaleMC] Could not find a safe RTP spot after "
                    + maxAttempts + " attempts. Please try again.");
            return;
        }

        int[] coords = pickCandidateCoords(centerX, centerZ, minRadius, maxRadius, ThreadLocalRandom.current());
        int x = coords[0];
        int z = coords[1];
        int chunkX = x >> 4;
        int chunkZ = z >> 4;

        world.getChunkAtAsync(chunkX, chunkZ).whenComplete((chunk, error) -> {
            if (error != null || chunk == null || !player.isOnline()) {
                attemptLocation(player, world, centerX, centerZ, attempt + 1);
                return;
            }
            Location regionLoc = new Location(world, x + 0.5, 64.0, z + 0.5);
            scheduler.runAtLocation(regionLoc, () -> {
                if (!player.isOnline()) {
                    return;
                }
                Block highest = world.getHighestBlockAt(x, z);
                int y = highest.getY();
                if (y <= world.getMinHeight() + 1 || y >= world.getMaxHeight() - 3) {
                    attemptLocation(player, world, centerX, centerZ, attempt + 1);
                    return;
                }
                Material ground = highest.getType();
                Material feet = world.getBlockAt(x, y + 1, z).getType();
                Material head = world.getBlockAt(x, y + 2, z).getType();
                if (!isSafeSurface(ground, feet, head)) {
                    attemptLocation(player, world, centerX, centerZ, attempt + 1);
                    return;
                }

                Location dest = new Location(world, x + 0.5, y + 1.0, z + 0.5, player.getLocation().getYaw(), 0.0f);
                player.teleportAsync(dest).whenComplete((ok, tpErr) -> {
                    if (Boolean.TRUE.equals(ok) && tpErr == null) {
                        lastRtpEpochMs.put(player.getUniqueId(), System.currentTimeMillis());
                        player.sendMessage("[PiScaleMC] Teleported to " + x + ", " + (y + 1) + ", " + z
                                + " in " + world.getName() + "!");
                    } else {
                        logger.warning("RTP teleportAsync failed for " + player.getName() + ": "
                                + (tpErr != null ? tpErr.getMessage() : "cancelled"));
                    }
                });
            });
        });
    }

    // -------------------------------------------------------------------------
    // Pure static helpers (unit-tested directly)
    // -------------------------------------------------------------------------

    /**
     * Picks an integer {@code [x, z]} coordinate uniformly in the annular ring
     * {@code [minRadius, maxRadius]} around {@code (centerX, centerZ)}.
     */
    public static int[] pickCandidateCoords(
            int centerX,
            int centerZ,
            int minRadius,
            int maxRadius,
            Random random
    ) {
        int safeMin = Math.max(0, minRadius);
        int safeMax = Math.max(safeMin + 1, maxRadius);
        double angle = random.nextDouble() * Math.PI * 2.0;
        double minSq = (double) safeMin * safeMin;
        double maxSq = (double) safeMax * safeMax;
        double radius = Math.sqrt(minSq + random.nextDouble() * (maxSq - minSq));
        int x = centerX + (int) Math.round(Math.cos(angle) * radius);
        int z = centerZ + (int) Math.round(Math.sin(angle) * radius);
        return new int[]{x, z};
    }

    /**
     * Returns remaining whole seconds of cooldown, or {@code 0} if ready.
     */
    public static long remainingCooldownSeconds(long lastUsedEpochMs, int cooldownSeconds, long nowEpochMs) {
        if (cooldownSeconds <= 0 || lastUsedEpochMs <= 0L) {
            return 0L;
        }
        long elapsedMs = Math.max(0L, nowEpochMs - lastUsedEpochMs);
        long cooldownMs = cooldownSeconds * 1000L;
        if (elapsedMs >= cooldownMs) {
            return 0L;
        }
        return (long) Math.ceil((cooldownMs - elapsedMs) / 1000.0);
    }

    /**
     * Pure material safety check for RTP landing spots.
     */
    public static boolean isSafeSurface(Material ground, Material feet, Material head) {
        if (ground == null || feet == null || head == null) {
            return false;
        }
        if (UNSAFE_GROUND.contains(ground) || !ground.isSolid()) {
            return false;
        }
        return feet.isAir() && head.isAir();
    }
}
