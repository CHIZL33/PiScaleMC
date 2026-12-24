package dev.piscalemc.hub;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.AtomicMoveNotSupportedException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.util.Map;
import java.util.Objects;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.logging.Logger;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Thread-safe, atomic JSON persistence store tracking each player's last
 * survival location so hub Nether portals and {@code /back} return them
 * right where they left off.
 *
 * <p>Zero external dependencies and Folia-safe ({@link ConcurrentHashMap}).</p>
 */
public final class LastLocationStore {

    public record SavedLocation(
            String world,
            double x,
            double y,
            double z,
            float yaw,
            float pitch,
            long updatedEpochMs
    ) {
        public SavedLocation {
            Objects.requireNonNull(world, "world");
            if (world.isBlank() || world.contains("..") || world.indexOf('\0') >= 0) {
                throw new IllegalArgumentException("Invalid world name: " + world);
            }
            if (!Double.isFinite(x) || !Double.isFinite(y) || !Double.isFinite(z)
                    || !Float.isFinite(yaw) || !Float.isFinite(pitch)) {
                throw new IllegalArgumentException("SavedLocation coordinates must be finite");
            }
        }
    }

    private static final Pattern ENTRY_PATTERN = Pattern.compile(
            "\"([0-9a-fA-F\\-]{36})\"\\s*:\\s*\\{([^}]*)}"
    );
    private static final Pattern STRING_FIELD = Pattern.compile(
            "\"([a-zA-Z_]+)\"\\s*:\\s*\"((?:\\\\.|[^\"])*)\""
    );
    private static final Pattern NUMBER_FIELD = Pattern.compile(
            "\"([a-zA-Z_]+)\"\\s*:\\s*(-?\\d+(?:\\.\\d+)?(?:[eE][+-]?\\d+)?)"
    );

    private final Path filePath;
    private final Logger logger;
    private final ConcurrentHashMap<UUID, SavedLocation> locations = new ConcurrentHashMap<>();
    private final AtomicBoolean dirty = new AtomicBoolean(false);

    public LastLocationStore(Path filePath, Logger logger) {
        this.filePath = Objects.requireNonNull(filePath, "filePath");
        this.logger = logger != null ? logger : Logger.getLogger("PiScaleMC-Hub");
    }

    public void put(UUID playerId, SavedLocation location) {
        if (playerId == null || location == null) {
            return;
        }
        locations.put(playerId, location);
        dirty.set(true);
    }

    public SavedLocation get(UUID playerId) {
        return playerId == null ? null : locations.get(playerId);
    }

    public SavedLocation remove(UUID playerId) {
        if (playerId == null) {
            return null;
        }
        SavedLocation removed = locations.remove(playerId);
        if (removed != null) {
            dirty.set(true);
        }
        return removed;
    }

    public int size() {
        return locations.size();
    }

    public boolean isDirty() {
        return dirty.get();
    }

    public int load() {
        if (!Files.isRegularFile(filePath)) {
            return 0;
        }
        try {
            String raw = Files.readString(filePath, StandardCharsets.UTF_8);
            Map<UUID, SavedLocation> parsed = fromJson(raw);
            locations.clear();
            locations.putAll(parsed);
            dirty.set(false);
            return parsed.size();
        } catch (IOException ex) {
            logger.warning("Failed to load player locations from " + filePath + ": " + ex.getMessage());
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
            String json = toJson(locations);
            Files.writeString(tmp, json, StandardCharsets.UTF_8);
            try {
                Files.move(tmp, filePath, StandardCopyOption.REPLACE_EXISTING, StandardCopyOption.ATOMIC_MOVE);
            } catch (AtomicMoveNotSupportedException ignored) {
                Files.move(tmp, filePath, StandardCopyOption.REPLACE_EXISTING);
            }
            dirty.set(false);
            return true;
        } catch (IOException ex) {
            logger.warning("Failed to save player locations to " + filePath + ": " + ex.getMessage());
            return false;
        }
    }

    public static String toJson(Map<UUID, SavedLocation> map) {
        StringBuilder sb = new StringBuilder(Math.max(64, map.size() * 140));
        sb.append("{\n");
        int count = 0;
        int total = map.size();
        for (Map.Entry<UUID, SavedLocation> entry : map.entrySet()) {
            SavedLocation loc = entry.getValue();
            sb.append("  \"").append(entry.getKey()).append("\": {");
            sb.append("\"world\": \"").append(escapeJson(loc.world())).append("\", ");
            sb.append("\"x\": ").append(loc.x()).append(", ");
            sb.append("\"y\": ").append(loc.y()).append(", ");
            sb.append("\"z\": ").append(loc.z()).append(", ");
            sb.append("\"yaw\": ").append(loc.yaw()).append(", ");
            sb.append("\"pitch\": ").append(loc.pitch()).append(", ");
            sb.append("\"updated\": ").append(loc.updatedEpochMs());
            sb.append('}');
            count++;
            sb.append(count < total ? ",\n" : "\n");
        }
        sb.append("}\n");
        return sb.toString();
    }

    public static Map<UUID, SavedLocation> fromJson(String json) {
        Map<UUID, SavedLocation> out = new ConcurrentHashMap<>();
        if (json == null || json.isBlank()) {
            return out;
        }
        Matcher entryMatcher = ENTRY_PATTERN.matcher(json);
        while (entryMatcher.find()) {
            String uuidStr = entryMatcher.group(1);
            String body = entryMatcher.group(2);
            try {
                UUID id = UUID.fromString(uuidStr);
                String world = null;
                double x = 0.0;
                double y = 64.0;
                double z = 0.0;
                float yaw = 0.0f;
                float pitch = 0.0f;
                long updated = 0L;

                Matcher sm = STRING_FIELD.matcher(body);
                while (sm.find()) {
                    if ("world".equals(sm.group(1))) {
                        world = unescapeJson(sm.group(2));
                    }
                }
                Matcher nm = NUMBER_FIELD.matcher(body);
                while (nm.find()) {
                    String key = nm.group(1);
                    String val = nm.group(2);
                    switch (key) {
                        case "x" -> x = Double.parseDouble(val);
                        case "y" -> y = Double.parseDouble(val);
                        case "z" -> z = Double.parseDouble(val);
                        case "yaw" -> yaw = Float.parseFloat(val);
                        case "pitch" -> pitch = Float.parseFloat(val);
                        case "updated" -> updated = Long.parseLong(val);
                        default -> {}
                    }
                }
                if (world != null && !world.isBlank()) {
                    out.put(id, new SavedLocation(world, x, y, z, yaw, pitch, updated));
                }
            } catch (IllegalArgumentException ignored) {
                // Skip malformed entry rather than failing the whole store.
            }
        }
        return out;
    }

    private static String escapeJson(String input) {
        if (input == null) {
            return "";
        }
        return input.replace("\\", "\\\\").replace("\"", "\\\"");
    }

    private static String unescapeJson(String input) {
        if (input == null) {
            return "";
        }
        return input.replace("\\\"", "\"").replace("\\\\", "\\");
    }
}
