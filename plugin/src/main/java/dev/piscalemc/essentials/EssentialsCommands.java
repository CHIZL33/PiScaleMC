package dev.piscalemc.essentials;

import dev.piscalemc.hub.LastLocationStore.SavedLocation;
import dev.piscalemc.scheduler.PlatformScheduler;
import net.kyori.adventure.text.Component;
import net.kyori.adventure.text.format.NamedTextColor;
import org.bukkit.Bukkit;
import org.bukkit.Location;
import org.bukkit.World;
import org.bukkit.command.Command;
import org.bukkit.command.CommandExecutor;
import org.bukkit.command.CommandSender;
import org.bukkit.entity.Player;

import java.util.List;
import java.util.Locale;
import java.util.Optional;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;

/**
 * Lightweight, Folia-safe player commands for {@code play.chez.games}:
 * {@code /sethome}, {@code /home}, {@code /delhome}, {@code /homes},
 * {@code /tpa}, {@code /tpaccept}, {@code /tpdeny}, {@code /rules}, {@code /ping}.
 */
public final class EssentialsCommands implements CommandExecutor {

    private final HomeStore homeStore;
    private final TpaManager tpaManager;
    private final PlatformScheduler scheduler;
    private final ConcurrentHashMap<UUID, Long> lastHomeUseMs = new ConcurrentHashMap<>();
    private final ConcurrentHashMap<UUID, Long> lastTpaUseMs = new ConcurrentHashMap<>();
    private volatile String serverName;
    private volatile List<String> rules;

    private static final long HOME_COOLDOWN_MS = 3_000L;
    private static final long TPA_COOLDOWN_MS = 3_000L;

    public EssentialsCommands(
            HomeStore homeStore,
            TpaManager tpaManager,
            PlatformScheduler scheduler,
            String serverName,
            List<String> rules
    ) {
        this.homeStore = homeStore;
        this.tpaManager = tpaManager;
        this.scheduler = scheduler;
        updateSettings(serverName, rules);
    }

    public void updateSettings(String serverName, List<String> rules) {
        this.serverName = (serverName == null || serverName.isBlank()) ? "play.chez.games" : serverName.trim();
        this.rules = (rules == null || rules.isEmpty())
                ? List.of(
                        "Be respectful to everyone.",
                        "No griefing, stealing, or cheating.",
                        "No lag machines or abusive chunk loaders.",
                        "Have fun on " + this.serverName + "!"
                )
                : List.copyOf(rules);
    }

    @Override
    public boolean onCommand(CommandSender sender, Command command, String label, String[] args) {
        String cmd = command.getName().toLowerCase(Locale.ROOT);
        if ("rules".equals(cmd)) {
            sendRules(sender);
            return true;
        }
        if (!(sender instanceof Player player)) {
            sender.sendMessage("[PiScaleMC] /" + label + " can only be used by an in-game player.");
            return true;
        }

        switch (cmd) {
            case "sethome" -> handleSetHome(player, args);
            case "home" -> handleHome(player, args);
            case "delhome" -> handleDelHome(player, args);
            case "homes" -> handleHomes(player);
            case "tpa" -> handleTpa(player, args);
            case "tpaccept" -> handleTpAccept(player);
            case "tpdeny" -> handleTpDeny(player);
            case "ping" -> handlePing(player);
            default -> player.sendMessage(Component.text("Unknown command: /" + cmd, NamedTextColor.RED));
        }
        return true;
    }

    private void handleSetHome(Player player, String[] args) {
        String name = args.length > 0 ? args[0] : HomeStore.DEFAULT_HOME;
        Location loc = player.getLocation();
        World world = loc.getWorld();
        if (world == null) {
            return;
        }
        SavedLocation saved = new SavedLocation(
                world.getName(), loc.getX(), loc.getY(), loc.getZ(),
                loc.getYaw(), loc.getPitch(), System.currentTimeMillis()
        );
        HomeStore.SetHomeResult result = homeStore.setHome(player.getUniqueId(), name, saved);
        String clean = HomeStore.normalizeName(name);
        switch (result) {
            case SAVED -> player.sendMessage(Component.text("Home '", NamedTextColor.GREEN)
                    .append(Component.text(clean, NamedTextColor.AQUA))
                    .append(Component.text("' saved!", NamedTextColor.GREEN)));
            case UPDATED -> player.sendMessage(Component.text("Home '", NamedTextColor.GREEN)
                    .append(Component.text(clean, NamedTextColor.AQUA))
                    .append(Component.text("' updated!", NamedTextColor.GREEN)));
            case LIMIT_REACHED -> player.sendMessage(Component.text(
                    "You reached your limit of " + homeStore.getMaxHomes()
                            + " homes. Use /delhome <name> to free a slot.",
                    NamedTextColor.RED
            ));
            case INVALID_NAME -> player.sendMessage(Component.text(
                    "Invalid home name. Use letters, numbers, '-' or '_'.", NamedTextColor.RED
            ));
        }
    }

    private void handleHome(Player player, String[] args) {
        if (!player.hasPermission("piscalemc.admin") && isOnCooldown(lastHomeUseMs, player.getUniqueId(), HOME_COOLDOWN_MS)) {
            player.sendMessage(Component.text("Please wait a moment before using /home again.", NamedTextColor.YELLOW));
            return;
        }
        String name = args.length > 0 ? args[0] : HomeStore.DEFAULT_HOME;
        String clean = HomeStore.normalizeName(name);
        if (clean.isEmpty()) {
            player.sendMessage(Component.text("Invalid home name.", NamedTextColor.RED));
            return;
        }
        SavedLocation saved = homeStore.getHome(player.getUniqueId(), clean);
        if (saved == null) {
            player.sendMessage(Component.text("Home '" + clean + "' not found. Use /homes to list yours.", NamedTextColor.YELLOW));
            return;
        }
        World world = Bukkit.getWorld(saved.world());
        if (world == null) {
            player.sendMessage(Component.text("World '" + saved.world() + "' is not loaded.", NamedTextColor.RED));
            return;
        }
        lastHomeUseMs.put(player.getUniqueId(), System.currentTimeMillis());
        Location dest = new Location(world, saved.x(), saved.y(), saved.z(), saved.yaw(), saved.pitch());
        player.teleportAsync(dest).whenComplete((ok, err) -> {
            if (Boolean.TRUE.equals(ok) && err == null) {
                player.sendMessage(Component.text("Teleported to home '", NamedTextColor.GREEN)
                        .append(Component.text(clean, NamedTextColor.AQUA))
                        .append(Component.text("'.", NamedTextColor.GREEN)));
            }
        });
    }

    private void handleDelHome(Player player, String[] args) {
        if (args.length == 0) {
            player.sendMessage(Component.text("Usage: /delhome <name>", NamedTextColor.YELLOW));
            return;
        }
        String clean = HomeStore.normalizeName(args[0]);
        if (homeStore.deleteHome(player.getUniqueId(), clean)) {
            player.sendMessage(Component.text("Deleted home '" + clean + "'.", NamedTextColor.GREEN));
        } else {
            player.sendMessage(Component.text("Home '" + clean + "' not found.", NamedTextColor.YELLOW));
        }
    }

    private void handleHomes(Player player) {
        List<String> list = homeStore.listHomes(player.getUniqueId());
        if (list.isEmpty()) {
            player.sendMessage(Component.text("You have no homes yet. Use /sethome [name] to create one!", NamedTextColor.YELLOW));
            return;
        }
        player.sendMessage(Component.text(
                "Homes (" + list.size() + "/" + homeStore.getMaxHomes() + "): ", NamedTextColor.AQUA
        ).append(Component.text(String.join(", ", list), NamedTextColor.WHITE)));
    }

    private void handleTpa(Player player, String[] args) {
        if (args.length == 0) {
            player.sendMessage(Component.text("Usage: /tpa <player>", NamedTextColor.YELLOW));
            return;
        }
        if (args[0].length() > 32) {
            player.sendMessage(Component.text("Invalid player name.", NamedTextColor.RED));
            return;
        }
        if (!player.hasPermission("piscalemc.admin") && isOnCooldown(lastTpaUseMs, player.getUniqueId(), TPA_COOLDOWN_MS)) {
            player.sendMessage(Component.text("Please wait a moment before sending another /tpa.", NamedTextColor.YELLOW));
            return;
        }
        Player target = Bukkit.getPlayerExact(args[0]);
        if (target == null || !target.isOnline()) {
            player.sendMessage(Component.text("Player '" + args[0] + "' is not online.", NamedTextColor.RED));
            return;
        }
        TpaManager.RequestResult result = tpaManager.request(player.getUniqueId(), player.getName(), target.getUniqueId());
        switch (result) {
            case SENT -> {
                lastTpaUseMs.put(player.getUniqueId(), System.currentTimeMillis());
                player.sendMessage(Component.text("Teleport request sent to " + target.getName() + ".", NamedTextColor.GREEN));
                target.sendMessage(Component.text(player.getName(), NamedTextColor.AQUA)
                        .append(Component.text(" wants to teleport to you. ", NamedTextColor.GRAY))
                        .append(Component.text("/tpaccept", NamedTextColor.GREEN))
                        .append(Component.text(" or ", NamedTextColor.GRAY))
                        .append(Component.text("/tpdeny", NamedTextColor.RED))
                        .append(Component.text(" (" + tpaManager.getExpireSeconds() + "s).", NamedTextColor.DARK_GRAY)));
            }
            case SELF_NOT_ALLOWED -> player.sendMessage(Component.text("You cannot send a TPA request to yourself.", NamedTextColor.RED));
            case ALREADY_PENDING -> player.sendMessage(Component.text(target.getName() + " already has a pending request.", NamedTextColor.YELLOW));
        }
    }

    private void handleTpAccept(Player target) {
        Optional<TpaManager.TpaRequest> pending = tpaManager.accept(target.getUniqueId());
        if (pending.isEmpty()) {
            target.sendMessage(Component.text("You have no pending teleport requests.", NamedTextColor.YELLOW));
            return;
        }
        TpaManager.TpaRequest req = pending.get();
        Player requester = Bukkit.getPlayer(req.senderId());
        if (requester == null || !requester.isOnline()) {
            target.sendMessage(Component.text(req.senderName() + " is no longer online.", NamedTextColor.RED));
            return;
        }
        target.sendMessage(Component.text("Accepted teleport request from " + req.senderName() + ".", NamedTextColor.GREEN));
        // Read target location on target's own region thread for strict Folia safety.
        scheduler.runForEntity(target, t -> {
            Location dest = t.getLocation();
            requester.teleportAsync(dest).whenComplete((ok, err) -> {
                if (Boolean.TRUE.equals(ok) && err == null) {
                    requester.sendMessage(Component.text("Teleported to " + t.getName() + "!", NamedTextColor.GREEN));
                }
            });
        });
    }

    private void handleTpDeny(Player target) {
        Optional<TpaManager.TpaRequest> pending = tpaManager.deny(target.getUniqueId());
        if (pending.isEmpty()) {
            target.sendMessage(Component.text("You have no pending teleport requests.", NamedTextColor.YELLOW));
            return;
        }
        TpaManager.TpaRequest req = pending.get();
        target.sendMessage(Component.text("Denied teleport request from " + req.senderName() + ".", NamedTextColor.YELLOW));
        Player requester = Bukkit.getPlayer(req.senderId());
        if (requester != null && requester.isOnline()) {
            requester.sendMessage(Component.text(target.getName() + " denied your teleport request.", NamedTextColor.RED));
        }
    }

    private void sendRules(CommandSender sender) {
        sender.sendMessage(Component.text("=== " + serverName + " Rules ===", NamedTextColor.AQUA));
        for (int i = 0; i < rules.size(); i++) {
            sender.sendMessage(Component.text((i + 1) + ". ", NamedTextColor.GREEN)
                    .append(Component.text(rules.get(i), NamedTextColor.WHITE)));
        }
    }

    private void handlePing(Player player) {
        int ping = player.getPing();
        NamedTextColor color = ping < 80 ? NamedTextColor.GREEN
                : (ping < 160 ? NamedTextColor.YELLOW : NamedTextColor.RED);
        player.sendMessage(Component.text("Ping: ", NamedTextColor.GRAY)
                .append(Component.text(ping + "ms", color)));
    }

    private static boolean isOnCooldown(ConcurrentHashMap<UUID, Long> map, UUID id, long cooldownMs) {
        Long last = map.get(id);
        return last != null && (System.currentTimeMillis() - last) < cooldownMs;
    }
}
