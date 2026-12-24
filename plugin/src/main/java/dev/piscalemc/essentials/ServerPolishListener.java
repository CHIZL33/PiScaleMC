package dev.piscalemc.essentials;

import dev.piscalemc.governor.TpsGovernor;
import dev.piscalemc.scheduler.PlatformScheduler;
import net.kyori.adventure.text.Component;
import net.kyori.adventure.text.format.NamedTextColor;
import net.kyori.adventure.text.format.TextDecoration;
import org.bukkit.Bukkit;
import org.bukkit.entity.Player;
import org.bukkit.event.EventHandler;
import org.bukkit.event.EventPriority;
import org.bukkit.event.Listener;
import org.bukkit.event.player.PlayerJoinEvent;
import org.bukkit.event.player.PlayerQuitEvent;

import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;

/**
 * Lightweight, Folia-safe server polish for {@code play.chez.games}:
 * styled join/quit messages, first-join welcome banner, and clean Adventure
 * tablist header/footer displaying online count and live TPS.
 */
public final class ServerPolishListener implements Listener {

    private final PlatformScheduler scheduler;
    private final TpsGovernor governor;
    private final TpaManager tpaManager;
    private final AtomicReference<PlatformScheduler.CancellableTask> tabTaskRef =
            new AtomicReference<>(PlatformScheduler.CancellableTask.NOOP);

    private volatile String serverName;
    private volatile boolean styledJoinQuit;
    private volatile boolean tablistEnabled;

    public ServerPolishListener(
            PlatformScheduler scheduler,
            TpsGovernor governor,
            TpaManager tpaManager,
            String serverName,
            boolean styledJoinQuit,
            boolean tablistEnabled
    ) {
        this.scheduler = scheduler;
        this.governor = governor;
        this.tpaManager = tpaManager;
        updateSettings(serverName, styledJoinQuit, tablistEnabled);
    }

    public void updateSettings(String serverName, boolean styledJoinQuit, boolean tablistEnabled) {
        this.serverName = (serverName == null || serverName.isBlank()) ? "play.chez.games" : serverName.trim();
        this.styledJoinQuit = styledJoinQuit;
        this.tablistEnabled = tablistEnabled;
    }

    public void start() {
        stop();
        if (!tablistEnabled) {
            return;
        }
        PlatformScheduler.CancellableTask task = scheduler.runAsyncAtFixedRate(
                this::refreshAllTablists,
                10L,
                10L,
                TimeUnit.SECONDS
        );
        tabTaskRef.set(task);
    }

    public void stop() {
        tabTaskRef.getAndSet(PlatformScheduler.CancellableTask.NOOP).cancel();
    }

    @EventHandler(priority = EventPriority.HIGH)
    public void onPlayerJoin(PlayerJoinEvent event) {
        Player player = event.getPlayer();
        if (styledJoinQuit) {
            event.joinMessage(
                    Component.text("+ ", NamedTextColor.GREEN, TextDecoration.BOLD)
                            .append(Component.text(player.getName(), NamedTextColor.WHITE))
            );
        }
        if (!player.hasPlayedBefore()) {
            player.sendMessage(Component.text("Welcome to " + serverName + "!", NamedTextColor.AQUA, TextDecoration.BOLD));
            player.sendMessage(Component.text("Commands: ", NamedTextColor.GRAY)
                    .append(Component.text("/hub  /rtp  /sethome  /home  /tpa  /rules", NamedTextColor.GREEN)));
        }
        if (tablistEnabled) {
            sendTablist(player, Bukkit.getOnlinePlayers().size(), governor.getEngine().getLastTps());
        }
    }

    @EventHandler(priority = EventPriority.HIGH)
    public void onPlayerQuit(PlayerQuitEvent event) {
        Player player = event.getPlayer();
        tpaManager.clearPlayer(player.getUniqueId());
        if (styledJoinQuit) {
            event.quitMessage(
                    Component.text("- ", NamedTextColor.RED, TextDecoration.BOLD)
                            .append(Component.text(player.getName(), NamedTextColor.GRAY))
            );
        }
    }

    private void refreshAllTablists() {
        if (!tablistEnabled) {
            return;
        }
        int online;
        try {
            online = Bukkit.getOnlinePlayers().size();
        } catch (Throwable ignored) {
            return;
        }
        if (online == 0) {
            return;
        }
        double tps = governor.getEngine().getLastTps();
        for (Player player : Bukkit.getOnlinePlayers()) {
            scheduler.runForEntity(player, p -> sendTablist((Player) p, online, tps));
        }
    }

    private void sendTablist(Player player, int online, double tps) {
        NamedTextColor tpsColor = tps >= 19.0 ? NamedTextColor.GREEN
                : (tps >= 16.5 ? NamedTextColor.YELLOW : NamedTextColor.RED);
        Component header = Component.text(serverName, NamedTextColor.AQUA, TextDecoration.BOLD)
                .append(Component.newline())
                .append(Component.text("Java + Bedrock  |  PiScaleMC 1.21.x", NamedTextColor.GRAY));
        Component footer = Component.text("Online: ", NamedTextColor.GRAY)
                .append(Component.text(String.valueOf(online), NamedTextColor.WHITE))
                .append(Component.text("  |  TPS: ", NamedTextColor.GRAY))
                .append(Component.text(String.format("%.1f", tps), tpsColor));
        player.sendPlayerListHeaderAndFooter(header, footer);
    }
}
