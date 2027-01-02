package dev.piscalemc.hub;

import net.kyori.adventure.text.Component;
import net.kyori.adventure.text.event.ClickEvent;
import net.kyori.adventure.text.format.NamedTextColor;
import net.kyori.adventure.text.format.TextDecoration;
import net.kyori.adventure.title.Title;
import org.bukkit.Sound;
import org.bukkit.entity.Player;

import java.time.Duration;
import java.util.List;

/**
 * Polished, mobile/Bedrock-friendly login welcome banner, title, action bar,
 * and interactive guided tutorial for PiScaleMC servers.
 */
public final class HubTutorial {

    private HubTutorial() {
    }

    /**
     * Pure static helper returning plain-text tutorial steps for unit testing
     * and compact mobile readability.
     */
    public static List<String> buildTutorialLines(String serverName) {
        String name = sanitizeServerName(serverName);
        return List.of(
                "Welcome to " + name + " — Quick Starter Guide",
                "1. Play Survival: Type /rtp for a safe wild spot (or step into the Hub Portal).",
                "2. Save Your Base: Type /sethome at your house, then /home anytime.",
                "3. Play With Friends: Type /tpa <friend> to teleport (/tpaccept to accept).",
                "4. Lobby & Return: Type /hub to visit the island and /back to return.",
                "Tip: Type /tutorial anytime to see this guide again, or /rules."
        );
    }

    /**
     * Sends a welcoming title, gentle chime, action-bar quick tip, and either
     * the full starter tutorial (first join) or a crisp welcome-back card.
     */
    public static void sendJoinWelcome(
            Player player,
            String serverName,
            boolean isFirstJoin,
            boolean tutorialEnabled
    ) {
        if (player == null) {
            return;
        }
        String name = sanitizeServerName(serverName);

        Title.Times times = Title.Times.times(
                Duration.ofMillis(500),
                Duration.ofMillis(3500),
                Duration.ofMillis(1000)
        );
        Component titleText = Component.text(name, NamedTextColor.AQUA, TextDecoration.BOLD);
        Component subtitleText = isFirstJoin
                ? Component.text("Welcome! Type /rtp to start Survival!", NamedTextColor.GREEN)
                : Component.text("Welcome back! Type /back or /rtp to play", NamedTextColor.GREEN);
        player.showTitle(Title.title(titleText, subtitleText, times));

        try {
            player.playSound(player.getLocation(), Sound.ENTITY_EXPERIENCE_ORB_PICKUP, 0.7f, 1.15f);
        } catch (Throwable ignored) {
            // Best-effort audio cue.
        }

        player.sendActionBar(
                Component.text("/rtp Survival", NamedTextColor.GREEN, TextDecoration.BOLD)
                        .append(Component.text("  |  ", NamedTextColor.DARK_GRAY))
                        .append(Component.text("/sethome", NamedTextColor.YELLOW))
                        .append(Component.text("  |  ", NamedTextColor.DARK_GRAY))
                        .append(Component.text("/tpa <friend>", NamedTextColor.AQUA))
                        .append(Component.text("  |  ", NamedTextColor.DARK_GRAY))
                        .append(Component.text("/tutorial", NamedTextColor.WHITE))
        );

        if (!tutorialEnabled) {
            return;
        }
        if (isFirstJoin) {
            sendFullTutorial(player, name, false);
        } else {
            sendCompactWelcomeBack(player, name);
        }
    }

    /**
     * Sends the full 4-step interactive tutorial card (used on first join and /tutorial).
     */
    public static void sendFullTutorial(Player player, String serverName, boolean playSound) {
        if (player == null) {
            return;
        }
        String name = sanitizeServerName(serverName);
        if (playSound) {
            try {
                player.playSound(player.getLocation(), Sound.BLOCK_NOTE_BLOCK_CHIME, 0.7f, 1.2f);
            } catch (Throwable ignored) {
                // Best-effort audio cue.
            }
        }

        Component bar = Component.text("----------------------------------------", NamedTextColor.DARK_GRAY);
        player.sendMessage(bar);
        player.sendMessage(
                Component.text("  " + name + " ", NamedTextColor.AQUA, TextDecoration.BOLD)
                        .append(Component.text("Starter Guide", NamedTextColor.GOLD, TextDecoration.BOLD))
        );
        player.sendMessage(
                Component.text("  1. Start Survival: ", NamedTextColor.WHITE, TextDecoration.BOLD)
                        .append(clickableCommand("/rtp", NamedTextColor.GREEN, true))
                        .append(Component.text(" (random safe spot) or use the Hub Portal.", NamedTextColor.GRAY))
        );
        player.sendMessage(
                Component.text("  2. Save Your Base: ", NamedTextColor.WHITE, TextDecoration.BOLD)
                        .append(clickableCommand("/sethome", NamedTextColor.YELLOW, false))
                        .append(Component.text(" at your house, then ", NamedTextColor.GRAY))
                        .append(clickableCommand("/home", NamedTextColor.YELLOW, true))
                        .append(Component.text(".", NamedTextColor.GRAY))
        );
        player.sendMessage(
                Component.text("  3. Join Friends: ", NamedTextColor.WHITE, TextDecoration.BOLD)
                        .append(clickableCommand("/tpa ", NamedTextColor.AQUA, false))
                        .append(Component.text("<name> to teleport (", NamedTextColor.GRAY))
                        .append(clickableCommand("/tpaccept", NamedTextColor.AQUA, true))
                        .append(Component.text(").", NamedTextColor.GRAY))
        );
        player.sendMessage(
                Component.text("  4. Lobby & Back: ", NamedTextColor.WHITE, TextDecoration.BOLD)
                        .append(clickableCommand("/hub", NamedTextColor.LIGHT_PURPLE, true))
                        .append(Component.text(" returns here; ", NamedTextColor.GRAY))
                        .append(clickableCommand("/back", NamedTextColor.LIGHT_PURPLE, true))
                        .append(Component.text(" resumes survival.", NamedTextColor.GRAY))
        );
        player.sendMessage(
                Component.text("  Tip: ", NamedTextColor.GOLD)
                        .append(clickableCommand("/tutorial", NamedTextColor.WHITE, true))
                        .append(Component.text(" replays this  |  ", NamedTextColor.GRAY))
                        .append(clickableCommand("/origins", NamedTextColor.AQUA, true))
                        .append(Component.text("  |  ", NamedTextColor.GRAY))
                        .append(clickableCommand("/rules", NamedTextColor.GREEN, true))
        );
        player.sendMessage(bar);
    }

    private static void sendCompactWelcomeBack(Player player, String serverName) {
        player.sendMessage(
                Component.text("[" + serverName + "] ", NamedTextColor.AQUA, TextDecoration.BOLD)
                        .append(Component.text("You're on the Hub Island! ", NamedTextColor.WHITE))
                        .append(clickableCommand("/back", NamedTextColor.GREEN, true))
                        .append(Component.text(" to resume, ", NamedTextColor.GRAY))
                        .append(clickableCommand("/rtp", NamedTextColor.GREEN, true))
                        .append(Component.text(" for wild, or ", NamedTextColor.GRAY))
                        .append(clickableCommand("/tutorial", NamedTextColor.YELLOW, true))
                        .append(Component.text(" for tips.", NamedTextColor.GRAY))
        );
    }

    private static Component clickableCommand(String cmd, NamedTextColor color, boolean runDirectly) {
        Component comp = Component.text(cmd.trim(), color, TextDecoration.BOLD);
        return comp.clickEvent(runDirectly ? ClickEvent.runCommand(cmd) : ClickEvent.suggestCommand(cmd));
    }

    private static String sanitizeServerName(String serverName) {
        return (serverName == null || serverName.isBlank()) ? "play.example.com" : serverName.trim();
    }
}
