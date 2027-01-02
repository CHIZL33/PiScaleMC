package dev.piscalemc.hub;

import net.kyori.adventure.text.Component;
import net.kyori.adventure.text.format.NamedTextColor;
import net.kyori.adventure.text.format.TextDecoration;
import org.bukkit.Bukkit;
import org.bukkit.Location;
import org.bukkit.World;
import org.bukkit.entity.Player;
import org.bukkit.event.EventHandler;
import org.bukkit.event.EventPriority;
import org.bukkit.event.Listener;
import org.bukkit.event.block.BlockBreakEvent;
import org.bukkit.event.block.BlockPlaceEvent;
import org.bukkit.event.entity.EntityDamageEvent;
import org.bukkit.event.entity.EntityExplodeEvent;
import org.bukkit.event.entity.FoodLevelChangeEvent;
import org.bukkit.event.player.PlayerJoinEvent;
import org.bukkit.event.player.PlayerMoveEvent;

import java.util.Locale;

/**
 * Protects the floating starter hub island, rescues players who jump off into
 * the void, and optionally spawns joining players on the hub island.
 *
 * <p>All teleports use Folia-safe {@link Player#teleportAsync(Location)}.</p>
 */
public final class HubProtectionListener implements Listener {

    public static final double VOID_RESCUE_Y = 60.0;

    private final HubPortalListener hubPortalListener;

    private volatile boolean hubEnabled;
    private volatile boolean protectHub;
    private volatile String hubWorldName;
    private volatile String spawnOnJoinMode;

    public HubProtectionListener(
            HubPortalListener hubPortalListener,
            boolean hubEnabled,
            boolean protectHub,
            String hubWorldName,
            String spawnOnJoinMode
    ) {
        this.hubPortalListener = hubPortalListener;
        updateSettings(hubEnabled, protectHub, hubWorldName, spawnOnJoinMode);
    }

    public void updateSettings(
            boolean hubEnabled,
            boolean protectHub,
            String hubWorldName,
            String spawnOnJoinMode
    ) {
        this.hubEnabled = hubEnabled;
        this.protectHub = protectHub;
        this.hubWorldName = (hubWorldName == null || hubWorldName.isBlank()) ? "world_hub" : hubWorldName.trim();
        this.spawnOnJoinMode = (spawnOnJoinMode == null || spawnOnJoinMode.isBlank())
                ? "always"
                : spawnOnJoinMode.trim().toLowerCase(Locale.ROOT);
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
     * Pure static decision helper for rescuing players who fall off the floating island.
     */
    public static boolean shouldRescueFromVoid(
            boolean hubEnabled,
            boolean protectHub,
            String worldName,
            String hubWorldName,
            double y
    ) {
        if (!hubEnabled || !protectHub || worldName == null || hubWorldName == null) {
            return false;
        }
        return worldName.equalsIgnoreCase(hubWorldName) && y < VOID_RESCUE_Y;
    }

    private boolean isInHub(World world) {
        return hubEnabled && world != null && world.getName().equalsIgnoreCase(hubWorldName);
    }

    @EventHandler(priority = EventPriority.HIGH)
    public void onPlayerJoin(PlayerJoinEvent event) {
        if (!hubEnabled || !shouldSpawnInHub(spawnOnJoinMode, event.getPlayer().hasPlayedBefore())) {
            return;
        }
        World hubWorld = Bukkit.getWorld(hubWorldName);
        if (hubWorld == null) {
            return;
        }
        Player player = event.getPlayer();
        hubPortalListener.saveIfSurvival(player);
        Location spawn = hubWorld.getSpawnLocation();
        player.setFallDistance(0.0f);
        player.teleportAsync(spawn).whenComplete((ok, err) -> {
            if (Boolean.TRUE.equals(ok) && err == null) {
                player.sendMessage(
                        Component.text("Welcome to the Starter Island! ", NamedTextColor.AQUA, TextDecoration.BOLD)
                                .append(Component.text("Step into the Survival Portal ahead to play.", NamedTextColor.GREEN))
                );
            }
        });
    }

    @EventHandler(priority = EventPriority.HIGH, ignoreCancelled = true)
    public void onPlayerMove(PlayerMoveEvent event) {
        Location to = event.getTo();
        if (to == null) {
            return;
        }
        World world = to.getWorld();
        if (!shouldRescueFromVoid(hubEnabled, protectHub, world != null ? world.getName() : null, hubWorldName, to.getY())) {
            return;
        }
        Player player = event.getPlayer();
        player.setFallDistance(0.0f);
        player.teleportAsync(world.getSpawnLocation());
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
        if (!event.getPlayer().hasPermission("piscalemc.admin") && !event.getPlayer().isOp()) {
            event.setCancelled(true);
        }
    }

    @EventHandler(priority = EventPriority.HIGH, ignoreCancelled = true)
    public void onBlockPlace(BlockPlaceEvent event) {
        if (!protectHub || !isInHub(event.getBlock().getWorld())) {
            return;
        }
        if (!event.getPlayer().hasPermission("piscalemc.admin") && !event.getPlayer().isOp()) {
            event.setCancelled(true);
        }
    }

    @EventHandler(priority = EventPriority.HIGH, ignoreCancelled = true)
    public void onEntityExplode(EntityExplodeEvent event) {
        if (protectHub && isInHub(event.getLocation().getWorld())) {
            event.blockList().clear();
        }
    }
}
