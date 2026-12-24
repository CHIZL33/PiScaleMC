package dev.piscalemc.essentials;

import dev.piscalemc.hub.LastLocationStore.SavedLocation;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.AtomicMoveNotSupportedException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.logging.Logger;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Thread-safe, atomic JSON persistence store for player homes.
 *
 * <p>Reuses {@link SavedLocation} and has zero external dependencies.</p>
 */
public final class HomeStore {

    public static final String DEFAULT_HOME = "home";
    private static final int MAX_NAME_LEN = 24;

    public enum SetHomeResult {
        SAVED,
        UPDATED,
        LIMIT_REACHED,
        INVALID_NAME
    }

    private static final Pattern PLAYER_BLOCK = Pattern.compile(
            "\"([0-9a-fA-F\\-]{36})\"\\s*:\\s*\\{((?:[^{}]|\\{[^}]*})*)}"
    );
    private static final Pattern HOME_ENTRY = Pattern.compile(
            "\"([a-z0-9_\\-]{1,24})\"\\s*:\\s*\\{([^}]*)}"
    );
    private static final Pattern STRING_FIELD = Pattern.compile(
            "\"([a-zA-Z_]+)\"\\s*:\\s*\"((?:\\\\.|[^\"])*)\""
    );
    private static final Pattern NUMBER_FIELD = Pattern.compile(
            "\"([a-zA-Z_]+)\"\\s*:\\s*(-?\\d+(?:\\.\\d+)?(?:[eE][+-]?\\d+)?)"
    );

    private final Path filePath;
    private final Logger logger;
    private final ConcurrentHashMap<UUID, ConcurrentHashMap<String, SavedLocation>> homes =
            new ConcurrentHashMap<>();
    private final AtomicBoolean dirty = new AtomicBoolean(false);
    private volatile int maxHomes;

    public HomeStore(Path filePath, int maxHomes, Logger logger) {
        this.filePath = Objects.requireNonNull(filePath, "filePath");
        this.maxHomes = Math.max(1, maxHomes);
        this.logger = logger != null ? logger : Logger.getLogger("PiScaleMC-Essentials");
    }

    public void setMaxHomes(int maxHomes) {
        this.maxHomes = Math.max(1, maxHomes);
    }

    public int getMaxHomes() {
        return maxHomes;
    }

    public boolean isDirty() {
        return dirty.get();
    }

    public static String normalizeName(String raw) {
        if (raw == null || raw.isBlank()) {
            return DEFAULT_HOME;
        }
        String cleaned = raw.trim().toLowerCase(Locale.ROOT).replaceAll("[^a-z0-9_\\-]", "");
        if (cleaned.isEmpty()) {
            return "";
        }
        return cleaned.length() > MAX_NAME_LEN ? cleaned.substring(0, MAX_NAME_LEN) : cleaned;
    }

    public SetHomeResult setHome(UUID playerId, String rawName, SavedLocation location) {
        if (playerId == null || location == null) {
            return SetHomeResult.INVALID_NAME;
        }
        String name = normalizeName(rawName);
        if (name.isEmpty()) {
            return SetHomeResult.INVALID_NAME;
        }
        ConcurrentHashMap<String, SavedLocation> playerHomes =
                homes.computeIfAbsent(playerId, id -> new ConcurrentHashMap<>());
        synchronized (playerHomes) {
            boolean existed = playerHomes.containsKey(name);
            if (!existed && playerHomes.size() >= maxHomes) {
                return SetHomeResult.LIMIT_REACHED;
            }
            playerHomes.put(name, location);
            dirty.set(true);
            return existed ? SetHomeResult.UPDATED : SetHomeResult.SAVED;
        }
    }

    public SavedLocation getHome(UUID playerId, String rawName) {
        if (playerId == null) {
            return null;
        }
        ConcurrentHashMap<String, SavedLocation> playerHomes = homes.get(playerId);
        if (playerHomes == null) {
            return null;
        }
        String name = normalizeName(rawName);
        return name.isEmpty() ? null : playerHomes.get(name);
    }

    public boolean deleteHome(UUID playerId, String rawName) {
        if (playerId == null) {
            return false;
        }
        ConcurrentHashMap<String, SavedLocation> playerHomes = homes.get(playerId);
        if (playerHomes == null) {
            return false;
        }
        String name = normalizeName(rawName);
        if (name.isEmpty()) {
            return false;
        }
        SavedLocation removed = playerHomes.remove(name);
        if (removed != null) {
            dirty.set(true);
            return true;
        }
        return false;
    }

    public List<String> listHomes(UUID playerId) {
        if (playerId == null) {
            return List.of();
        }
        ConcurrentHashMap<String, SavedLocation> playerHomes = homes.get(playerId);
        if (playerHomes == null || playerHomes.isEmpty()) {
            return List.of();
        }
        List<String> names = new ArrayList<>(playerHomes.keySet());
        Collections.sort(names);
        return names;
    }

    public int totalHomeCount() {
        int total = 0;
        for (Map<String, SavedLocation> m : homes.values()) {
            total += m.size();
        }
        return total;
    }

    public int load() {
        if (!Files.isRegularFile(filePath)) {
            return 0;
        }
        try {
            String raw = Files.readString(filePath, StandardCharsets.UTF_8);
            Map<UUID, ConcurrentHashMap<String, SavedLocation>> parsed = fromJson(raw);
            homes.clear();
            homes.putAll(parsed);
            dirty.set(false);
            return totalHomeCount();
        } catch (IOException ex) {
            logger.warning("Failed to load homes from " + filePath + ": " + ex.getMessage());
            return 0;
        }
    }

    public boolean saveIfDirty() {
        if (!dirty.get()) {
            return false;
        }
        return save();
    }

    public boolean save() {
        try {
            Path parent = filePath.getParent();
            if (parent != null) {
                Files.createDirectories(parent);
            }
            Path tmp = filePath.resolveSibling(filePath.getFileName() + ".tmp");
            Files.writeString(tmp, toJson(homes), StandardCharsets.UTF_8);
            try {
                Files.move(tmp, filePath, StandardCopyOption.REPLACE_EXISTING, StandardCopyOption.ATOMIC_MOVE);
            } catch (AtomicMoveNotSupportedException ignored) {
                Files.move(tmp, filePath, StandardCopyOption.REPLACE_EXISTING);
            }
            dirty.set(false);
            return true;
        } catch (IOException ex) {
            logger.warning("Failed to save homes to " + filePath + ": " + ex.getMessage());
            return false;
        }
    }

    public static String toJson(Map<UUID, ? extends Map<String, SavedLocation>> all) {
        StringBuilder sb = new StringBuilder(Math.max(64, all.size() * 180));
        sb.append("{\n");
        int pIdx = 0;
        int pTotal = all.size();
        for (Map.Entry<UUID, ? extends Map<String, SavedLocation>> playerEntry : all.entrySet()) {
            sb.append("  \"").append(playerEntry.getKey()).append("\": {\n");
            Map<String, SavedLocation> ph = playerEntry.getValue();
            int hIdx = 0;
            int hTotal = ph.size();
            for (Map.Entry<String, SavedLocation> homeEntry : ph.entrySet()) {
                SavedLocation loc = homeEntry.getValue();
                sb.append("    \"").append(escapeJson(homeEntry.getKey())).append("\": {");
                sb.append("\"world\": \"").append(escapeJson(loc.world())).append("\", ");
                sb.append("\"x\": ").append(loc.x()).append(", ");
                sb.append("\"y\": ").append(loc.y()).append(", ");
                sb.append("\"z\": ").append(loc.z()).append(", ");
                sb.append("\"yaw\": ").append(loc.yaw()).append(", ");
                sb.append("\"pitch\": ").append(loc.pitch()).append(", ");
                sb.append("\"updated\": ").append(loc.updatedEpochMs());
                sb.append('}');
                hIdx++;
                sb.append(hIdx < hTotal ? ",\n" : "\n");
            }
            sb.append("  }");
            pIdx++;
            sb.append(pIdx < pTotal ? ",\n" : "\n");
        }
        sb.append("}\n");
        return sb.toString();
    }

    public static Map<UUID, ConcurrentHashMap<String, SavedLocation>> fromJson(String json) {
        Map<UUID, ConcurrentHashMap<String, SavedLocation>> out = new ConcurrentHashMap<>();
        if (json == null || json.isBlank()) {
            return out;
        }
        Matcher pm = PLAYER_BLOCK.matcher(json);
        while (pm.find()) {
            try {
                UUID id = UUID.fromString(pm.group(1));
                String body = pm.group(2);
                ConcurrentHashMap<String, SavedLocation> playerMap = new ConcurrentHashMap<>();
                Matcher hm = HOME_ENTRY.matcher(body);
                while (hm.find()) {
                    String name = normalizeName(hm.group(1));
                    String hb = hm.group(2);
                    String world = null;
                    double x = 0.0;
                    double y = 64.0;
                    double z = 0.0;
                    float yaw = 0.0f;
                    float pitch = 0.0f;
                    long updated = 0L;

                    Matcher sm = STRING_FIELD.matcher(hb);
                    while (sm.find()) {
                        if ("world".equals(sm.group(1))) {
                            world = unescapeJson(sm.group(2));
                        }
                    }
                    Matcher nm = NUMBER_FIELD.matcher(hb);
                    while (nm.find()) {
                        switch (nm.group(1)) {
                            case "x" -> x = Double.parseDouble(nm.group(2));
                            case "y" -> y = Double.parseDouble(nm.group(2));
                            case "z" -> z = Double.parseDouble(nm.group(2));
                            case "yaw" -> yaw = Float.parseFloat(nm.group(2));
                            case "pitch" -> pitch = Float.parseFloat(nm.group(2));
                            case "updated" -> updated = Long.parseLong(nm.group(2));
                            default -> {}
                        }
                    }
                    if (!name.isEmpty() && world != null && !world.isBlank()) {
                        playerMap.put(name, new SavedLocation(world, x, y, z, yaw, pitch, updated));
                    }
                }
                if (!playerMap.isEmpty()) {
                    out.put(id, playerMap);
                }
            } catch (IllegalArgumentException ignored) {
                // Skip malformed block safely.
            }
        }
        return out;
    }

    private static String escapeJson(String input) {
        if (input == null) return "";
        return input.replace("\\", "\\\\").replace("\"", "\\\"");
    }

    private static String unescapeJson(String input) {
        if (input == null) return "";
        return input.replace("\\\"", "\"").replace("\\\\", "\\");
    }
}
