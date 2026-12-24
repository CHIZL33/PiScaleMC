package dev.piscalemc.hub;

import org.bukkit.Bukkit;
import org.bukkit.Location;
import org.bukkit.World;
import org.bukkit.entity.Player;
import org.bukkit.event.EventHandler;
import org.bukkit.event.EventPriority;
import org.bukkit.event.Listener;
import org.bukkit.event.player.PlayerChangedWorldEvent;
import org.bukkit.event.player.PlayerPortalEvent;
import org.bukkit.event.player.PlayerQuitEvent;
import org.bukkit.event.player.PlayerTeleportEvent;

import java.util.logging.Logger;

/**
 * Handles hub return Nether portals and automatic saving of players' last
 * survival locations when entering the hub or quitting.
 *
 * <p>All teleports use Folia-safe {@link Player#teleportAsync(Location)}.</p>
 */
public final class HubPortalListener implements Listener {

    public enum RouteAction {
        RETURN_SAVED,
        RTP_NEW,
        IGNORE
    }

    private final LastLocationStore locationStore;
    private final SafeRtpService rtpService;
    private final Logger logger;

    private volatile boolean enabled;
    private volatile String hubWorldName;
    private volatile String survivalWorldName;
    private volatile boolean netherPortalReturns;

    public HubPortalListener(
            LastLocationStore locationStore,
            SafeRtpService rtpService,
            Logger logger,
            boolean enabled,
            String hubWorldName,
            String survivalWorldName,
            boolean netherPortalReturns
    ) {
        this.locationStore = locationStore;
        this.rtpService = rtpService;
        this.logger = logger;
        updateSettings(enabled, hubWorldName, survivalWorldName, netherPortalReturns);
    }

    public void updateSettings(
            boolean enabled,
            String hubWorldName,
            String survivalWorldName,
            boolean netherPortalReturns
    ) {
        this.enabled = enabled;
        this.hubWorldName = (hubWorldName == null || hubWorldName.isBlank()) ? "world_hub" : hubWorldName.trim();
        this.survivalWorldName = (survivalWorldName == null || survivalWorldName.isBlank()) ? "world" : survivalWorldName.trim();
        this.netherPortalReturns = netherPortalReturns;
    }

    public boolean isEnabled() {
        return enabled;
    }

    public String getHubWorldName() {
        return hubWorldName;
    }

    public String getSurvivalWorldName() {
        return survivalWorldName;
    }

    /**
     * Pure static decision logic for Nether portal routing inside the hub world.
     */
    public static RouteAction decidePortalAction(
            boolean hubEnabled,
            boolean netherPortalReturns,
            String fromWorld,
            String hubWorld,
            boolean isNetherPortal,
            boolean hasSavedLocation
    ) {
        if (!hubEnabled || !netherPortalReturns || !isNetherPortal) {
            return RouteAction.IGNORE;
        }
        if (fromWorld == null || hubWorld == null || !fromWorld.equalsIgnoreCase(hubWorld)) {
            return RouteAction.IGNORE;
        }
        return hasSavedLocation ? RouteAction.RETURN_SAVED : RouteAction.RTP_NEW;
    }

    /**
     * Saves a player's current location if they are currently outside the hub world
     * (so returning via portal or {@code /back} takes them right back to survival).
     */
    public boolean saveIfSurvival(Player player) {
        if (!enabled || player == null) {
            return false;
        }
        Location loc = player.getLocation();
        World world = loc.getWorld();
        if (world == null || world.getName().equalsIgnoreCase(hubWorldName)) {
            return false;
        }
        locationStore.put(player.getUniqueId(), new LastLocationStore.SavedLocation(
                world.getName(),
                loc.getX(),
                loc.getY(),
                loc.getZ(),
                loc.getYaw(),
                loc.getPitch(),
                System.currentTimeMillis()
        ));
        return true;
    }

    @EventHandler(priority = EventPriority.HIGH, ignoreCancelled = true)
    public void onPlayerPortal(PlayerPortalEvent event) {
        Player player = event.getPlayer();
        World fromWorld = event.getFrom().getWorld();
        boolean isNetherPortal = event.getCause() == PlayerTeleportEvent.TeleportCause.NETHER_PORTAL;
        LastLocationStore.SavedLocation saved = locationStore.get(player.getUniqueId());

        RouteAction action = decidePortalAction(
                enabled,
                netherPortalReturns,
                fromWorld != null ? fromWorld.getName() : null,
                hubWorldName,
                isNetherPortal,
                saved != null
        );
        if (action == RouteAction.IGNORE) {
            return;
        }

        event.setCancelled(true);
        if (action == RouteAction.RETURN_SAVED && saved != null) {
            World targetWorld = Bukkit.getWorld(saved.world());
            if (targetWorld != null) {
                Location target = new Location(
                        targetWorld, saved.x(), saved.y(), saved.z(), saved.yaw(), saved.pitch()
                );
                player.sendMessage("[PiScaleMC] Returning you to where you left off in " + targetWorld.getName() + "...");
                player.teleportAsync(target).whenComplete((ok, err) -> {
                    if (err != null) {
                        logger.warning("Portal return teleport failed for " + player.getName() + ": " + err.getMessage());
                    }
                });
                return;
            }
        }
        // First-time player (or saved world unavailable): safe RTP into survival!
        rtpService.startRtp(player, true);
    }

    @EventHandler(priority = EventPriority.MONITOR)
    public void onWorldChange(PlayerChangedWorldEvent event) {
        if (!enabled) {
            return;
        }
        Player player = event.getPlayer();
        World toWorld = player.getWorld();
        if (toWorld.getName().equalsIgnoreCase(hubWorldName)) {
            return;
        }
        // When entering survival from hub, record arrival if no location exists yet.
        if (event.getFrom().getName().equalsIgnoreCase(hubWorldName)
                && locationStore.get(player.getUniqueId()) == null) {
            saveIfSurvival(player);
        }
    }

    @EventHandler(priority = EventPriority.MONITOR)
    public void onPlayerQuit(PlayerQuitEvent event) {
        saveIfSurvival(event.getPlayer());
    }
}
