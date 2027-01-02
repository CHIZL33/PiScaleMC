package dev.piscalemc.hub;

import net.kyori.adventure.text.Component;
import net.kyori.adventure.text.format.NamedTextColor;
import net.kyori.adventure.text.format.TextDecoration;
import org.bukkit.Bukkit;
import org.bukkit.Location;
import org.bukkit.Sound;
import org.bukkit.World;
import org.bukkit.configuration.ConfigurationSection;
import org.bukkit.entity.Entity;
import org.bukkit.entity.EntityType;
import org.bukkit.entity.Player;
import org.bukkit.entity.Villager;
import org.bukkit.event.EventHandler;
import org.bukkit.event.EventPriority;
import org.bukkit.event.Listener;
import org.bukkit.event.entity.EntityDamageByEntityEvent;
import org.bukkit.event.player.PlayerInteractAtEntityEvent;
import org.bukkit.event.player.PlayerInteractEntityEvent;
import org.bukkit.inventory.EquipmentSlot;

import java.util.ArrayList;
import java.util.Collection;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;
import java.util.logging.Logger;

/**
 * Spawns immortal, stationary, command-executing Hub NPCs onto lobby podiums.
 * Supports both right-click (interact) and left-click (punch) so both Java and
 * Bedrock/mobile players can activate NPCs effortlessly.
 */
public final class HubNpcManager implements Listener {

    public static final String NPC_TAG_PREFIX = "piscalemc_hub_npc:";
    public static final long INTERACT_COOLDOWN_MS = 500L;

    public record NpcDef(
            String id,
            String name,
            String command,
            double x,
            double y,
            double z,
            float yaw,
            Villager.Profession profession
    ) {
    }

    private final Logger logger;
    private final Map<String, NpcDef> npcsById = new ConcurrentHashMap<>();
    private final Map<UUID, Long> lastInteractMs = new ConcurrentHashMap<>();
    private volatile String hubWorldName = "world_hub";
    private volatile boolean enabled = true;

    public HubNpcManager(Logger logger) {
        this.logger = logger;
    }

    /**
     * Pure static helper extracting the NPC id from an entity's scoreboard tags.
     */
    public static String findNpcId(Collection<String> tags) {
        if (tags == null || tags.isEmpty()) {
            return null;
        }
        for (String tag : tags) {
            if (tag != null && tag.startsWith(NPC_TAG_PREFIX)) {
                String id = tag.substring(NPC_TAG_PREFIX.length()).trim();
                if (!id.isEmpty()) {
                    return id;
                }
            }
        }
        return null;
    }

    /**
     * Pure static normalizer turning a config profession string into a canonical key.
     */
    public static String normalizeProfessionKey(String raw) {
        if (raw == null || raw.isBlank()) {
            return "LIBRARIAN";
        }
        return switch (raw.trim().toUpperCase(Locale.ROOT)) {
            case "CARTOGRAPHER" -> "CARTOGRAPHER";
            case "LIBRARIAN" -> "LIBRARIAN";
            case "CLERIC" -> "CLERIC";
            case "MASON" -> "MASON";
            case "ARMORER" -> "ARMORER";
            case "FLETCHER" -> "FLETCHER";
            case "FARMER" -> "FARMER";
            case "SMITH", "TOOLSMITH" -> "TOOLSMITH";
            case "WEAPONSMITH" -> "WEAPONSMITH";
            default -> "LIBRARIAN";
        };
    }

    /**
     * Parser turning a config profession string into a safe Villager profession.
     */
    public static Villager.Profession parseProfession(String raw) {
        return switch (normalizeProfessionKey(raw)) {
            case "CARTOGRAPHER" -> Villager.Profession.CARTOGRAPHER;
            case "CLERIC" -> Villager.Profession.CLERIC;
            case "MASON" -> Villager.Profession.MASON;
            case "ARMORER" -> Villager.Profession.ARMORER;
            case "FLETCHER" -> Villager.Profession.FLETCHER;
            case "FARMER" -> Villager.Profession.FARMER;
            case "TOOLSMITH" -> Villager.Profession.TOOLSMITH;
            case "WEAPONSMITH" -> Villager.Profession.WEAPONSMITH;
            default -> Villager.Profession.LIBRARIAN;
        };
    }

    /**
     * Loads NPC definitions from {@code hub.npcs} in {@codeconfig.yml} and spawns them
     * cleanly in the hub world (removing any previous PiScaleMC hub NPCs first).
     */
    public int loadAndSpawn(
            boolean hubEnabled,
            String hubWorldName,
            ConfigurationSection npcsSection,
            boolean isFolia
    ) {
        this.enabled = hubEnabled;
        this.hubWorldName = (hubWorldName == null || hubWorldName.isBlank()) ? "world_hub" : hubWorldName.trim();
        this.npcsById.clear();

        if (!hubEnabled || npcsSection == null) {
            return 0;
        }

        List<NpcDef> defs = new ArrayList<>();
        for (String key : npcsSection.getKeys(false)) {
            ConfigurationSection sec = npcsSection.getConfigurationSection(key);
            if (sec == null) {
                continue;
            }
            String id = key.trim().toLowerCase(Locale.ROOT);
            String name = sec.getString("name", id);
            String command = sec.getString("command", "").trim();
            if (command.startsWith("/")) {
                command = command.substring(1).trim();
            }
            if (command.isEmpty()) {
                continue;
            }
            double x = sec.getDouble("x", 0.5);
            double y = sec.getDouble("y", 36.0);
            double z = sec.getDouble("z", 0.5);
            float yaw = (float) sec.getDouble("yaw", 0.0);
            Villager.Profession prof = parseProfession(sec.getString("profession", "LIBRARIAN"));
            NpcDef def = new NpcDef(id, name, command, x, y, z, yaw, prof);
            defs.add(def);
            npcsById.put(id, def);
        }

        if (isFolia || defs.isEmpty()) {
            return defs.size();
        }

        World world = Bukkit.getWorld(this.hubWorldName);
        if (world == null) {
            logger.warning("Hub NPCs configured, but world '" + this.hubWorldName + "' is not loaded.");
            return 0;
        }

        // Remove any previously spawned PiScaleMC NPCs to prevent duplicates on restart/reload.
        for (Entity entity : world.getEntities()) {
            if (findNpcId(entity.getScoreboardTags()) != null) {
                entity.remove();
            }
        }

        int spawned = 0;
        for (NpcDef def : defs) {
            Location loc = new Location(world, def.x(), def.y(), def.z(), def.yaw(), 0.0f);
            world.getChunkAt(loc);
            Entity raw = world.spawnEntity(loc, EntityType.VILLAGER);
            if (raw instanceof Villager v) {
                v.setAI(false);
                v.setGravity(false);
                v.setInvulnerable(true);
                v.setSilent(true);
                v.setCollidable(false);
                v.setPersistent(true);
                v.setRemoveWhenFarAway(false);
                v.setProfession(def.profession());
                v.setVillagerLevel(5);
                v.customName(formatDisplayName(def.name(), def.command()));
                v.setCustomNameVisible(true);
                v.addScoreboardTag(NPC_TAG_PREFIX + def.id());
                v.teleport(loc);
                spawned++;
            } else {
                raw.remove();
            }
        }
        logger.info("Spawned " + spawned + " Hub NPC(s) in world '" + this.hubWorldName + "'.");
        return spawned;
    }

    private static Component formatDisplayName(String label, String command) {
        return Component.text(label, NamedTextColor.GOLD, TextDecoration.BOLD)
                .append(Component.text(" (/" + command + ")", NamedTextColor.AQUA));
    }

    private boolean tryTriggerNpc(Player player, Entity entity) {
        if (!enabled || player == null || entity == null) {
            return false;
        }
        if (entity.getWorld() == null || !entity.getWorld().getName().equalsIgnoreCase(hubWorldName)) {
            return false;
        }
        String npcId = findNpcId(entity.getScoreboardTags());
        if (npcId == null) {
            return false;
        }
        NpcDef def = npcsById.get(npcId);
        if (def == null) {
            return true;
        }
        long now = System.currentTimeMillis();
        Long prev = lastInteractMs.get(player.getUniqueId());
        if (prev != null && (now - prev) < INTERACT_COOLDOWN_MS) {
            return true;
        }
        lastInteractMs.put(player.getUniqueId(), now);

        try {
            player.playSound(player.getLocation(), Sound.UI_BUTTON_CLICK, 0.7f, 1.2f);
        } catch (Throwable ignored) {
            // Best-effort audio cue.
        }
        player.performCommand(def.command());
        return true;
    }

    @EventHandler(priority = EventPriority.HIGH)
    public void onPlayerInteractEntity(PlayerInteractEntityEvent event) {
        if (event.getHand() != EquipmentSlot.HAND) {
            return;
        }
        if (tryTriggerNpc(event.getPlayer(), event.getRightClicked())) {
            event.setCancelled(true);
        }
    }

    @EventHandler(priority = EventPriority.HIGH)
    public void onPlayerInteractAtEntity(PlayerInteractAtEntityEvent event) {
        if (event.getHand() != EquipmentSlot.HAND) {
            return;
        }
        if (tryTriggerNpc(event.getPlayer(), event.getRightClicked())) {
            event.setCancelled(true);
        }
    }

    @EventHandler(priority = EventPriority.HIGH)
    public void onEntityDamageByEntity(EntityDamageByEntityEvent event) {
        Entity victim = event.getEntity();
        if (victim.getWorld() == null || !victim.getWorld().getName().equalsIgnoreCase(hubWorldName)) {
            return;
        }
        if (findNpcId(victim.getScoreboardTags()) == null) {
            return;
        }
        event.setCancelled(true);
        if (event.getDamager() instanceof Player player) {
            tryTriggerNpc(player, victim);
        }
    }
}
