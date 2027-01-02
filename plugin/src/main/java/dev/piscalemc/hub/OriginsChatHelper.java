package dev.piscalemc.hub;

import net.kyori.adventure.text.Component;
import net.kyori.adventure.text.event.ClickEvent;
import net.kyori.adventure.text.format.NamedTextColor;
import net.kyori.adventure.text.format.TextDecoration;
import org.bukkit.Bukkit;
import org.bukkit.Sound;
import org.bukkit.command.Command;
import org.bukkit.command.CommandExecutor;
import org.bukkit.command.CommandSender;
import org.bukkit.command.TabCompleter;
import org.bukkit.entity.Player;

import java.util.ArrayList;
import java.util.Collection;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/**
 * Clean, zero-font-glyph chat browser and picker for Origins-Reborn so both
 * Java and Bedrock/mobile players can read every Origin clearly and pick one
 * right through chat without broken custom-font chest GUIs.
 */
public final class OriginsChatHelper implements CommandExecutor, TabCompleter {

    public record OriginInfo(
            String id,
            String displayName,
            int impact,
            String summary,
            String pros,
            String cons
    ) {
    }

    private static final Map<String, OriginInfo> ORIGINS = new LinkedHashMap<>();

    static {
        add("human", "Human", 0,
                "Classic Minecraft — no buffs or downsides.",
                "Normal health, normal food, works everywhere.",
                "No special powers.");
        add("avian", "Avian", 1,
                "Fast gliding birdfolk who love the sky.",
                "Feather falling (glide), faster speed, lay eggs on wake.",
                "Must sleep high up & can only eat vegetarian food.");
        add("arachnid", "Arachnid", 1,
                "Wall-climbing spider hunter.",
                "Climb any wall, trap mobs in cobwebs.",
                "3 fewer hearts & meat-only diet.");
        add("elytrian", "Elytrian", 1,
                "Born with natural Elytra wings.",
                "Permanent wings, high air-launch jump, extra aerial damage.",
                "Light armor only & hates low ceilings.");
        add("shulk", "Shulk", 1,
                "Armored shell fighter with extra storage.",
                "Built-in 9-slot shulker inventory, natural armor, strong hands.",
                "Cannot use shields & gets hungry faster.");
        add("feline", "Feline", 2,
                "Agile catfolk that creepers run from.",
                "No fall damage, super sprint-jump, creepers flee, night vision.",
                "9 hearts & can't mine plain stone easily without strength.");
        add("enderian", "Enderian", 2,
                "Ender-born teleporter with long reach.",
                "Throw free ender pearls anytime & reach blocks/mobs farther.",
                "Water hurts you & hates pumpkins.");
        add("blazeborn", "Blazeborn", 3,
                "Fire-immune Nether warrior.",
                "Immune to fire/lava, stronger while burning, immune to poison.",
                "Spawns in Nether, water & snowballs hurt you.");
        add("merling", "Merling", 3,
                "Fast underwater swimmer with water breathing.",
                "Breathe underwater, see clearly, swim super fast, mine fast wet.",
                "Can't breathe on land for long without water/conduit.");
        add("phantom", "Phantom", 3,
                "Ghostly shape-shifter who walks through walls.",
                "Toggle Phantom form to phase through solid blocks & go invisible.",
                "Burns in daylight, 3 fewer hearts, drains hunger faster.");
    }

    private static void add(String id, String name, int impact, String summary, String pros, String cons) {
        ORIGINS.put(id, new OriginInfo(id, name, impact, summary, pros, cons));
    }

    /**
     * Pure static parser returning a validated origin id (or {@code null}).
     */
    public static String parseOriginChoice(String raw, Collection<String> validIds) {
        if (raw == null || raw.isBlank() || validIds == null || validIds.isEmpty()) {
            return null;
        }
        String normalized = raw.trim().toLowerCase(Locale.ROOT);
        if (normalized.startsWith("origins:")) {
            normalized = normalized.substring("origins:".length());
        }
        for (String id : validIds) {
            if (id != null && id.equalsIgnoreCase(normalized)) {
                return id.toLowerCase(Locale.ROOT);
            }
        }
        return null;
    }

    public static List<String> getOriginIds() {
        return List.copyOf(ORIGINS.keySet());
    }

    public static OriginInfo getOriginInfo(String id) {
        String match = parseOriginChoice(id, ORIGINS.keySet());
        return match != null ? ORIGINS.get(match) : null;
    }

    public static boolean isOriginsPluginEnabled() {
        var plugin = Bukkit.getPluginManager().getPlugin("Origins-Reborn");
        return plugin != null && plugin.isEnabled();
    }

    @Override
    public boolean onCommand(CommandSender sender, Command command, String label, String[] args) {
        if (!(sender instanceof Player player)) {
            sender.sendMessage("[PiScaleMC] /" + label + " can only be used in-game.");
            return true;
        }
        if (!isOriginsPluginEnabled()) {
            player.sendMessage(Component.text("[PiScaleMC] Origins-Reborn is not currently enabled on this server.", NamedTextColor.RED));
            return true;
        }

        String cmd = command.getName().toLowerCase(Locale.ROOT);
        if (cmd.equals("pickorigin")) {
            if (args.length < 1) {
                player.sendMessage(Component.text("Usage: /pickorigin <name>  — type /origins to see all choices!", NamedTextColor.YELLOW));
                return true;
            }
            handlePick(player, args[0]);
            return true;
        }

        // /origins [name]
        if (args.length >= 1) {
            handleDetail(player, args[0]);
        } else {
            sendOriginList(player);
        }
        return true;
    }

    private void sendOriginList(Player player) {
        Component bar = Component.text("----------------------------------------", NamedTextColor.DARK_GRAY);
        player.sendMessage(bar);
        player.sendMessage(Component.text("  Choose Your Origin ", NamedTextColor.AQUA, TextDecoration.BOLD)
                .append(Component.text("(Easy Chat Menu)", NamedTextColor.GRAY)));
        for (OriginInfo info : ORIGINS.values()) {
            NamedTextColor impColor = switch (info.impact()) {
                case 0 -> NamedTextColor.GRAY;
                case 1 -> NamedTextColor.GREEN;
                case 2 -> NamedTextColor.YELLOW;
                default -> NamedTextColor.RED;
            };
            String stars = "*".repeat(Math.max(0, info.impact()));
            Component pickBtn = Component.text("[Pick]", NamedTextColor.GREEN, TextDecoration.BOLD)
                    .clickEvent(ClickEvent.runCommand("/pickorigin " + info.id()));
            Component infoBtn = Component.text("[" + info.displayName() + "]", impColor, TextDecoration.BOLD)
                    .clickEvent(ClickEvent.runCommand("/origins " + info.id()));
            player.sendMessage(
                    Component.text("  ")
                            .append(infoBtn)
                            .append(stars.isEmpty() ? Component.empty() : Component.text(" " + stars, impColor))
                            .append(Component.text(" - " + info.summary() + " ", NamedTextColor.WHITE))
                            .append(pickBtn)
            );
        }
        player.sendMessage(Component.text("  Type ", NamedTextColor.GRAY)
                .append(Component.text("/origins <name>", NamedTextColor.YELLOW))
                .append(Component.text(" for full pros/cons, or ", NamedTextColor.GRAY))
                .append(Component.text("/pickorigin <name>", NamedTextColor.GREEN))
                .append(Component.text(" to switch!", NamedTextColor.GRAY)));
        player.sendMessage(bar);
    }

    private void handleDetail(Player player, String rawName) {
        OriginInfo info = getOriginInfo(rawName);
        if (info == null) {
            player.sendMessage(Component.text("Unknown origin '" + rawName + "'. Type /origins to see the list!", NamedTextColor.RED));
            return;
        }
        Component bar = Component.text("----------------------------------------", NamedTextColor.DARK_GRAY);
        player.sendMessage(bar);
        player.sendMessage(Component.text("  " + info.displayName(), NamedTextColor.AQUA, TextDecoration.BOLD)
                .append(Component.text("  (Impact: " + info.impact() + "/3)", NamedTextColor.GRAY)));
        player.sendMessage(Component.text("  " + info.summary(), NamedTextColor.WHITE));
        player.sendMessage(Component.text("  + Pros: ", NamedTextColor.GREEN, TextDecoration.BOLD)
                .append(Component.text(info.pros(), NamedTextColor.GRAY)));
        player.sendMessage(Component.text("  - Cons: ", NamedTextColor.RED, TextDecoration.BOLD)
                .append(Component.text(info.cons(), NamedTextColor.GRAY)));
        player.sendMessage(Component.text("  Command: ", NamedTextColor.YELLOW)
                .append(Component.text("/pickorigin " + info.id(), NamedTextColor.GREEN, TextDecoration.BOLD)
                        .clickEvent(ClickEvent.runCommand("/pickorigin " + info.id()))));
        player.sendMessage(bar);
    }

    private void handlePick(Player player, String rawName) {
        OriginInfo info = getOriginInfo(rawName);
        if (info == null) {
            player.sendMessage(Component.text("Unknown origin '" + rawName + "'. Type /origins to see all choices!", NamedTextColor.RED));
            return;
        }
        String consoleCmd = "origin set " + player.getName() + " origin " + info.id();
        boolean ok = Bukkit.dispatchCommand(Bukkit.getConsoleSender(), consoleCmd);
        if (ok) {
            try {
                player.playSound(player.getLocation(), Sound.ENTITY_PLAYER_LEVELUP, 0.8f, 1.2f);
            } catch (Throwable ignored) {
                // Best-effort audio cue.
            }
            player.sendMessage(Component.text("[Origins] ", NamedTextColor.AQUA, TextDecoration.BOLD)
                    .append(Component.text("You are now ", NamedTextColor.WHITE))
                    .append(Component.text(info.displayName() + "!", NamedTextColor.GREEN, TextDecoration.BOLD)));
            player.sendMessage(Component.text("  + " + info.pros(), NamedTextColor.GRAY));
            player.sendMessage(Component.text("  - " + info.cons(), NamedTextColor.GRAY));
        } else {
            player.sendMessage(Component.text("[Origins] Could not set origin '" + info.displayName()
                    + "'. Ask an admin to check console.", NamedTextColor.RED));
        }
    }

    @Override
    public List<String> onTabComplete(CommandSender sender, Command command, String alias, String[] args) {
        if (args.length != 1) {
            return List.of();
        }
        String prefix = args[0].toLowerCase(Locale.ROOT);
        List<String> matches = new ArrayList<>();
        for (String id : ORIGINS.keySet()) {
            if (id.startsWith(prefix)) {
                matches.add(id);
            }
        }
        return matches;
    }
}
