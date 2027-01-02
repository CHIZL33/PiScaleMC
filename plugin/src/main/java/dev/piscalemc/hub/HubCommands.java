package dev.piscalemc.hub;

import org.bukkit.Bukkit;
import org.bukkit.Location;
import org.bukkit.World;
import org.bukkit.command.Command;
import org.bukkit.command.CommandExecutor;
import org.bukkit.command.CommandSender;
import org.bukkit.entity.Player;

import java.util.Locale;

/**
 * Player-facing Folia-safe commands: {@code /hub} (alias {@code /spawn}),
 * {@code /back}, and {@code /rtp}.
 */
public final class HubCommands implements CommandExecutor {

    private final HubPortalListener hubListener;
    private final LastLocationStore locationStore;
    private final SafeRtpService rtpService;
    private volatile String serverName;

    public HubCommands(
            HubPortalListener hubListener,
            LastLocationStore locationStore,
            SafeRtpService rtpService,
            String serverName
    ) {
        this.hubListener = hubListener;
        this.locationStore = locationStore;
        this.rtpService = rtpService;
        this.serverName = (serverName == null || serverName.isBlank()) ? "play.example.com" : serverName.trim();
    }

    public void setServerName(String serverName) {
        this.serverName = (serverName == null || serverName.isBlank()) ? "play.example.com" : serverName.trim();
    }

    @Override
    public boolean onCommand(CommandSender sender, Command command, String label, String[] args) {
        if (!(sender instanceof Player player)) {
            sender.sendMessage("[PiScaleMC] /" + label + " can only be used by an in-game player.");
            return true;
        }
        if (!hubListener.isEnabled()) {
            player.sendMessage("[PiScaleMC] Hub/RTP features are currently disabled.");
            return true;
        }

        String cmd = command.getName().toLowerCase(Locale.ROOT);
        switch (cmd) {
            case "hub" -> handleHub(player);
            case "back" -> handleBack(player);
            case "rtp" -> handleRtp(player);
            case "tutorial" -> HubTutorial.sendFullTutorial(player, serverName, true);
            default -> player.sendMessage("[PiScaleMC] Unknown hub command: " + cmd);
        }
        return true;
    }

    private void handleHub(Player player) {
        World hubWorld = Bukkit.getWorld(hubListener.getHubWorldName());
        if (hubWorld == null) {
            // Fall back cleanly to survival world spawn if world_hub hasn't been installed yet.
            World fallback = Bukkit.getWorld(hubListener.getSurvivalWorldName());
            if (fallback == null) {
                player.sendMessage("[PiScaleMC] Hub world '" + hubListener.getHubWorldName() + "' is not loaded.");
                return;
            }
            hubWorld = fallback;
        }
        hubListener.saveIfSurvival(player);
        Location spawn = hubWorld.getSpawnLocation().clone();
        if (spawn.getX() == Math.floor(spawn.getX())) {
            spawn.setX(spawn.getX() + 0.5);
        }
        if (spawn.getZ() == Math.floor(spawn.getZ())) {
            spawn.setZ(spawn.getZ() + 0.5);
        }
        World finalWorld = hubWorld;
        player.setFallDistance(0.0f);
        player.teleportAsync(spawn).whenComplete((ok, err) -> {
            if (Boolean.TRUE.equals(ok) && err == null) {
                player.sendMessage("[PiScaleMC] Welcome to " + finalWorld.getName()
                        + "! Step into the Nether portal, use /rtp, or /back to return.");
            }
        });
    }

    private void handleBack(Player player) {
        LastLocationStore.SavedLocation saved = locationStore.get(player.getUniqueId());
        if (saved == null) {
            player.sendMessage("[PiScaleMC] No saved survival location found yet. Use /rtp to explore!");
            return;
        }
        World targetWorld = Bukkit.getWorld(saved.world());
        if (targetWorld == null) {
            player.sendMessage("[PiScaleMC] Saved world '" + saved.world() + "' is not loaded. Use /rtp instead.");
            return;
        }
        Location target = new Location(
                targetWorld, saved.x(), saved.y(), saved.z(), saved.yaw(), saved.pitch()
        );
        player.teleportAsync(target).whenComplete((ok, err) -> {
            if (Boolean.TRUE.equals(ok) && err == null) {
                player.sendMessage("[PiScaleMC] Returned to your last location in " + targetWorld.getName() + ".");
            }
        });
    }

    private void handleRtp(Player player) {
        boolean bypass = player.hasPermission("piscalemc.admin");
        rtpService.startRtp(player, bypass);
    }
}
