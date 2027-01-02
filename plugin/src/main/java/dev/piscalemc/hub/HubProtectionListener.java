package dev.piscalemc.hub;

import org.bukkit.Bukkit;
import org.bukkit.GameMode;
import org.bukkit.Location;
import org.bukkit.World;
import org.bukkit.entity.Player;
import org.bukkit.event.EventHandler;
import org.bukkit.event.EventPriority;
import org.bukkit.event.Listener;
import org.bukkit.event.block.BlockBreakEvent;
import org.bukkit.event.block.BlockBurnEvent;
import org.bukkit.event.block.BlockFadeEvent;
import org.bukkit.event.block.BlockIgniteEvent;
import org.bukkit.event.block.BlockPlaceEvent;
import org.bukkit.event.block.BlockSpreadEvent;
import org.bukkit.event.block.LeavesDecayEvent;
import org.bukkit.event.entity.EntityDamageEvent;
import org.bukkit.event.entity.EntityExplodeEvent;
import org.bukkit.event.entity.FoodLevelChangeEvent;
import org.bukkit.event.hanging.HangingBreakByEntityEvent;
import org.bukkit.event.player.PlayerChangedWorldEvent;
import org.bukkit.event.player.PlayerDropItemEvent;
import org.bukkit.event.player.PlayerInteractEvent;
import org.bukkit.event.player.PlayerJoinEvent;
import org.bukkit.event.player.PlayerMoveEvent;

import java.util.Locale;

/**
 * Protects the starter hub island like an official lobby server: Adventure mode
 * inside the hub (auto-restoring Survival when leaving to play), full block /
 * fire / explosion / leaf-decay / item-drop protection, void rescue, and
 * welcome/onboarding tutorial on join.
 *
 * <p>All teleports use Folia-safe {@link Player#teleportAsync(Location)}.</p>
 */
public final class HubProtectionListener implements Listener {

    public static final double DEFAULT_VOID_RESCUE_Y = 0.0;
    public static final double MIN_SPAWN_CLEARANCE = 25.0;

    private final HubPortalListener hubPortalListener;

    private volatile boolean hubEnabled;
    private volatile boolean protectHub;
    private volatile String hubWorldName;
    private volatile String spawnOnJoinMode;
    private volatile String serverName;
    private volatile boolean tutorialEnabled;
    private volatile double configuredVoidRescueY;

    public HubProtectionListener(
            HubPortalListener hubPortalListener,
            boolean hubEnabled,
            boolean protectHub,
            String hubWorldName,
            String spawnOnJoinMode,
            String serverName,
            boolean tutorialEnabled,
            double configuredVoidRescueY
    ) {
        this.hubPortalListener = hubPortalListener;
        updateSettings(
                hubEnabled,
                protectHub,
                hubWorldName,
                spawnOnJoinMode,
                serverName,
                tutorialEnabled,
                configuredVoidRescueY
        );
    }

    public void updateSettings(
            boolean hubEnabled,
            boolean protectHub,
            String hubWorldName,
            String spawnOnJoinMode,
            String serverName,
            boolean tutorialEnabled,
            double configuredVoidRescueY
    ) {
        this.hubEnabled = hubEnabled;
        this.protectHub = protectHub;
        this.hubWorldName = (hubWorldName == null || hubWorldName.isBlank()) ? "world_hub" : hubWorldName.trim();
        this.spawnOnJoinMode = (spawnOnJoinMode == null || spawnOnJoinMode.isBlank())
                ? "always"
                : spawnOnJoinMode.trim().toLowerCase(Locale.ROOT);
        this.serverName = (serverName == null || serverName.isBlank()) ? "play.example.com" : serverName.trim();
        this.tutorialEnabled = tutorialEnabled;
        this.configuredVoidRescueY = configuredVoidRescueY;
    }

    /**
     * Pure static decision helper for spawning joining players on the starter hub island.
     */
    public static boolean shouldSpawnInHub(String spawnMode, boolean hasPlayedBefore) {
        if (spawnMode == null) {
            return false;
        }
        return switch (spawnMode.trim().toLowerCase(Locale.ROOT)) {
            case "always" -> true;
            case "first" -> !hasPlayedBefore;
            default -> false;
        };
    }

    /**
     * Pure static helper choosing the safe GameMode when entering or leaving the hub.
     */
    public static GameMode resolveWorldGameMode(
            boolean protectHub,
            boolean isAdmin,
            boolean enteringHub
    ) {
        if (!protectHub || isAdmin) {
            return null;
        }
        return enteringHub ? GameMode.ADVENTURE : GameMode.SURVIVAL;
    }

    /**
     * Computes a safe void-rescue altitude clamped at least 25 blocks below the
     * hub world's spawn Y so lower-altitude downloaded maps never loop players.
     */
    public static double computeVoidRescueY(double configuredY, double spawnY) {
        return Math.min(configuredY, spawnY - MIN_SPAWN_CLEARANCE);
    }

    /**
     * Pure static decision helper for rescuing players who fall off the floating island.
     */
    public static boolean shouldRescueFromVoid(
            boolean hubEnabled,
            boolean protectHub,
            String worldName,
            String hubWorldName,
            double y,
            double rescueThresholdY
    ) {
        if (!hubEnabled || !protectHub || worldName == null || hubWorldName == null) {
            return false;
        }
        return worldName.equalsIgnoreCase(hubWorldName) && y < rescueThresholdY;
    }

    private boolean isInHub(World world) {
        return hubEnabled && world != null && world.getName().equalsIgnoreCase(hubWorldName);
    }

    private static boolean isHubAdmin(Player player) {
        return player.hasPermission("piscalemc.admin") || player.isOp();
    }

    private static Location safeSpawnLocation(World hubWorld) {
        Location spawn = hubWorld.getSpawnLocation().clone();
        if (spawn.getX() == Math.floor(spawn.getX())) {
            spawn.setX(spawn.getX() + 0.5);
        }
        if (spawn.getZ() == Math.floor(spawn.getZ())) {
            spawn.setZ(spawn.getZ() + 0.5);
        }
        int bx = spawn.getBlockX();
        int bz = spawn.getBlockZ();
        int by = spawn.getBlockY();
        for (int i = 0; i < 16; i++) {
            if (hubWorld.getBlockAt(bx, by + i, bz).getType().isAir()
                    && hubWorld.getBlockAt(bx, by + i + 1, bz).getType().isAir()) {
                spawn.setY(by + i);
                break;
            }
        }
        return spawn;
    }

    private void applyHubGameMode(Player player, boolean enteringHub) {
        GameMode target = resolveWorldGameMode(protectHub, isHubAdmin(player), enteringHub);
        if (target != null && player.getGameMode() != target) {
            player.setGameMode(target);
        }
    }

    @EventHandler(priority = EventPriority.HIGH)
    public void onPlayerJoin(PlayerJoinEvent event) {
        if (!hubEnabled) {
            return;
        }
        Player player = event.getPlayer();
        boolean isFirstJoin = !player.hasPlayedBefore();
        World hubWorld = Bukkit.getWorld(hubWorldName);

        if (hubWorld != null && shouldSpawnInHub(spawnOnJoinMode, player.hasPlayedBefore())) {
            hubPortalListener.saveIfSurvival(player);
            Location spawn = safeSpawnLocation(hubWorld);
            player.setFallDistance(0.0f);
            applyHubGameMode(player, true);
            player.teleportAsync(spawn).whenComplete((ok, err) -> {
                if (Boolean.TRUE.equals(ok) && err == null) {
                    HubTutorial.sendJoinWelcome(player, serverName, isFirstJoin, tutorialEnabled);
                }
            });
            return;
        }
        if (isInHub(player.getWorld())) {
            applyHubGameMode(player, true);
        }
        if (tutorialEnabled) {
            HubTutorial.sendJoinWelcome(player, serverName, isFirstJoin, true);
        }
    }

    @EventHandler(priority = EventPriority.MONITOR)
    public void onWorldChange(PlayerChangedWorldEvent event) {
        if (!hubEnabled || !protectHub) {
            return;
        }
        Player player = event.getPlayer();
        boolean nowInHub = isInHub(player.getWorld());
        boolean wasInHub = event.getFrom().getName().equalsIgnoreCase(hubWorldName);
        if (nowInHub) {
            applyHubGameMode(player, true);
        } else if (wasInHub) {
            applyHubGameMode(player, false);
        }
    }

    @EventHandler(priority = EventPriority.HIGH, ignoreCancelled = true)
    public void onPlayerMove(PlayerMoveEvent event) {
        Location to = event.getTo();
        if (to == null) {
            return;
        }
        World world = to.getWorld();
        if (world == null) {
            return;
        }
        double threshold = computeVoidRescueY(configuredVoidRescueY, world.getSpawnLocation().getY());
        if (!shouldRescueFromVoid(hubEnabled, protectHub, world.getName(), hubWorldName, to.getY(), threshold)) {
            return;
        }
        Player player = event.getPlayer();
        player.setFallDistance(0.0f);
        player.teleportAsync(safeSpawnLocation(world));
    }

    @EventHandler(priority = EventPriority.HIGH, ignoreCancelled = true)
    public void onEntityDamage(EntityDamageEvent event) {
        if (!protectHub || !(event.getEntity() instanceof Player player)) {
            return;
        }
        if (isInHub(player.getWorld())) {
            event.setCancelled(true);
        }
    }

    @EventHandler(priority = EventPriority.HIGH, ignoreCancelled = true)
    public void onFoodLevelChange(FoodLevelChangeEvent event) {
        if (!protectHub || !(event.getEntity() instanceof Player player)) {
            return;
        }
        if (isInHub(player.getWorld())) {
            event.setCancelled(true);
        }
    }

    @EventHandler(priority = EventPriority.HIGH, ignoreCancelled = true)
    public void onBlockBreak(BlockBreakEvent event) {
        if (!protectHub || !isInHub(event.getBlock().getWorld())) {
            return;
        }
        if (!isHubAdmin(event.getPlayer())) {
            event.setCancelled(true);
        }
    }

    @EventHandler(priority = EventPriority.HIGH, ignoreCancelled = true)
    public void onBlockPlace(BlockPlaceEvent event) {
        if (!protectHub || !isInHub(event.getBlock().getWorld())) {
            return;
        }
        if (!isHubAdmin(event.getPlayer())) {
            event.setCancelled(true);
        }
    }

    @EventHandler(priority = EventPriority.HIGH, ignoreCancelled = true)
    public void onPlayerInteract(PlayerInteractEvent event) {
        if (!protectHub || !isInHub(event.getPlayer().getWorld())) {
            return;
        }
        if (event.getClickedBlock() != null && !isHubAdmin(event.getPlayer())) {
            event.setCancelled(true);
        }
    }

    @EventHandler(priority = EventPriority.HIGH, ignoreCancelled = true)
    public void onHangingBreak(HangingBreakByEntityEvent event) {
        if (!protectHub || !isInHub(event.getEntity().getWorld())) {
            return;
        }
        if (!(event.getRemover() instanceof Player player) || !isHubAdmin(player)) {
            event.setCancelled(true);
        }
    }

    @EventHandler(priority = EventPriority.HIGH, ignoreCancelled = true)
    public void onDropItem(PlayerDropItemEvent event) {
        if (protectHub && isInHub(event.getPlayer().getWorld()) && !isHubAdmin(event.getPlayer())) {
            event.setCancelled(true);
        }
    }

    @EventHandler(priority = EventPriority.HIGH, ignoreCancelled = true)
    public void onEntityExplode(EntityExplodeEvent event) {
        if (protectHub && isInHub(event.getLocation().getWorld())) {
            event.blockList().clear();
        }
    }

    @EventHandler(priority = EventPriority.HIGH, ignoreCancelled = true)
    public void onBlockBurn(BlockBurnEvent event) {
        if (protectHub && isInHub(event.getBlock().getWorld())) {
            event.setCancelled(true);
        }
    }

    @EventHandler(priority = EventPriority.HIGH, ignoreCancelled = true)
    public void onBlockIgnite(BlockIgniteEvent event) {
        if (protectHub && isInHub(event.getBlock().getWorld())) {
            event.setCancelled(true);
        }
    }

    @EventHandler(priority = EventPriority.HIGH, ignoreCancelled = true)
    public void onBlockFade(BlockFadeEvent event) {
        if (protectHub && isInHub(event.getBlock().getWorld())) {
            event.setCancelled(true);
        }
    }

    @EventHandler(priority = EventPriority.HIGH, ignoreCancelled = true)
    public void onBlockSpread(BlockSpreadEvent event) {
        if (protectHub && isInHub(event.getBlock().getWorld())) {
            event.setCancelled(true);
        }
    }

    @EventHandler(priority = EventPriority.HIGH, ignoreCancelled = true)
    public void onLeavesDecay(LeavesDecayEvent event) {
        if (protectHub && isInHub(event.getBlock().getWorld())) {
            event.setCancelled(true);
        }
    }
}
