package dev.piscalemc.config;

import java.util.Map;
import java.util.Objects;

/**
 * Immutable configuration snapshot for a single PiScaleMC scaling profile
 * (e.g. {@code vanilla-faithful} or {@code extreme}).
 *
 * <p>Kept free of Bukkit types so it can be unit-tested cleanly on any JDK.</p>
 */
public record ProfileConfig(
        String name,
        String description,
        boolean governorEnabled,
        int sampleIntervalSeconds,
        double targetTps,
        double lightThrottleTps,
        double heavyThrottleTps,
        double criticalTps,
        double recoverTps,
        double lightThrottleMspt,
        double heavyThrottleMspt,
        double criticalMspt,
        double recoverMspt,
        int hysteresisDegradeSamples,
        int hysteresisRecoverSamples,
        int minViewDistance,
        int maxViewDistance,
        int minSimulationDistance,
        int maxSimulationDistance,
        int entityCapPerChunk,
        double itemMergeRadiusHint,
        boolean itemMergeOnSpawn,
        int distantAiRangeBlocks,
        boolean protectNamedEntities,
        boolean protectTamedEntities,
        boolean protectBossEntities,
        boolean protectTradingVillagers,
        boolean optimizeHopperHint,
        int idleDelaySeconds,
        int flushIntervalSeconds,
        boolean aggressiveGcOnIdle
) {
    public ProfileConfig {
        Objects.requireNonNull(name, "name");
        Objects.requireNonNull(description, "description");
        sampleIntervalSeconds = Math.max(1, sampleIntervalSeconds);
        hysteresisDegradeSamples = Math.max(1, hysteresisDegradeSamples);
        hysteresisRecoverSamples = Math.max(1, hysteresisRecoverSamples);
        minViewDistance = clamp(minViewDistance, 2, 32);
        maxViewDistance = clamp(maxViewDistance, minViewDistance, 32);
        minSimulationDistance = clamp(minSimulationDistance, 2, 32);
        maxSimulationDistance = clamp(maxSimulationDistance, minSimulationDistance, 32);
        entityCapPerChunk = Math.max(4, entityCapPerChunk);
        itemMergeRadiusHint = Math.max(0.5, itemMergeRadiusHint);
        distantAiRangeBlocks = Math.max(8, distantAiRangeBlocks);
        idleDelaySeconds = Math.max(10, idleDelaySeconds);
        flushIntervalSeconds = Math.max(10, flushIntervalSeconds);
    }

    public static ProfileConfig defaultVanillaFaithful() {
        return new ProfileConfig(
                "vanilla-faithful",
                "Balanced 25-35 player profile preserving redstone, farms, and villager mechanics.",
                true,
                5,
                20.0,
                18.5,
                16.5,
                14.0,
                19.2,
                42.0,
                50.0,
                60.0,
                36.0,
                3,
                6,
                5,
                8,
                4,
                6,
                32,
                3.5,
                false,
                48,
                true,
                true,
                true,
                true,
                false,
                180,
                120,
                false
        );
    }

    public static ProfileConfig defaultExtreme() {
        return new ProfileConfig(
                "extreme",
                "Aggressive 40-50+ player scaling profile trading distant fidelity for smooth ticks.",
                true,
                3,
                20.0,
                19.0,
                17.5,
                15.0,
                19.5,
                36.0,
                44.0,
                52.0,
                32.0,
                2,
                8,
                4,
                6,
                2,
                4,
                16,
                6.0,
                true,
                32,
                true,
                true,
                true,
                true,
                true,
                90,
                240,
                true
        );
    }

    /**
     * Builds a {@link ProfileConfig} from a nested map (e.g. flattened YAML sections),
     * falling back to {@code base} for any missing or malformed values.
     */
    @SuppressWarnings("unchecked")
    public static ProfileConfig fromMap(String name, Map<String, Object> raw, ProfileConfig base) {
        if (raw == null || raw.isEmpty()) {
            return base;
        }
        Map<String, Object> gov = asSubMap(raw.get("governor"));
        Map<String, Object> ent = asSubMap(raw.get("entities"));
        Map<String, Object> mnt = asSubMap(raw.get("maintenance"));

        return new ProfileConfig(
                name,
                getString(raw, "description", base.description()),
                getBoolean(gov, "enabled", base.governorEnabled()),
                getInt(gov, "sample-interval-seconds", base.sampleIntervalSeconds()),
                getDouble(gov, "target-tps", base.targetTps()),
                getDouble(gov, "light-throttle-tps", base.lightThrottleTps()),
                getDouble(gov, "heavy-throttle-tps", base.heavyThrottleTps()),
                getDouble(gov, "critical-tps", base.criticalTps()),
                getDouble(gov, "recover-tps", base.recoverTps()),
                getDouble(gov, "light-throttle-mspt", base.lightThrottleMspt()),
                getDouble(gov, "heavy-throttle-mspt", base.heavyThrottleMspt()),
                getDouble(gov, "critical-mspt", base.criticalMspt()),
                getDouble(gov, "recover-mspt", base.recoverMspt()),
                getInt(gov, "hysteresis-degrade-samples", base.hysteresisDegradeSamples()),
                getInt(gov, "hysteresis-recover-samples", base.hysteresisRecoverSamples()),
                getInt(gov, "min-view-distance", base.minViewDistance()),
                getInt(gov, "max-view-distance", base.maxViewDistance()),
                getInt(gov, "min-simulation-distance", base.minSimulationDistance()),
                getInt(gov, "max-simulation-distance", base.maxSimulationDistance()),
                getInt(ent, "cap-per-chunk", base.entityCapPerChunk()),
                getDouble(ent, "item-merge-radius-hint", base.itemMergeRadiusHint()),
                getBoolean(ent, "item-merge-on-spawn", base.itemMergeOnSpawn()),
                getInt(ent, "distant-ai-range-blocks", base.distantAiRangeBlocks()),
                getBoolean(ent, "protect-named-entities", base.protectNamedEntities()),
                getBoolean(ent, "protect-tamed-entities", base.protectTamedEntities()),
                getBoolean(ent, "protect-boss-entities", base.protectBossEntities()),
                getBoolean(ent, "protect-trading-villagers", base.protectTradingVillagers()),
                getBoolean(ent, "optimize-hopper-hint", base.optimizeHopperHint()),
                getInt(mnt, "idle-delay-seconds", base.idleDelaySeconds()),
                getInt(mnt, "flush-interval-seconds", base.flushIntervalSeconds()),
                getBoolean(mnt, "aggressive-gc-on-idle", base.aggressiveGcOnIdle())
        );
    }

    @SuppressWarnings("unchecked")
    private static Map<String, Object> asSubMap(Object value) {
        if (value instanceof Map<?, ?> map) {
            return (Map<String, Object>) map;
        }
        return Map.of();
    }

    private static String getString(Map<String, Object> map, String key, String fallback) {
        Object value = map.get(key);
        return value instanceof String s && !s.isBlank() ? s : fallback;
    }

    private static boolean getBoolean(Map<String, Object> map, String key, boolean fallback) {
        Object value = map.get(key);
        if (value instanceof Boolean b) {
            return b;
        }
        if (value instanceof String s) {
            if ("true".equalsIgnoreCase(s)) return true;
            if ("false".equalsIgnoreCase(s)) return false;
        }
        return fallback;
    }

    private static int getInt(Map<String, Object> map, String key, int fallback) {
        Object value = map.get(key);
        if (value instanceof Number n) {
            return n.intValue();
        }
        if (value instanceof String s) {
            try {
                return Integer.parseInt(s.trim());
            } catch (NumberFormatException ignored) {
                return fallback;
            }
        }
        return fallback;
    }

    private static double getDouble(Map<String, Object> map, String key, double fallback) {
        Object value = map.get(key);
        if (value instanceof Number n) {
            return n.doubleValue();
        }
        if (value instanceof String s) {
            try {
                return Double.parseDouble(s.trim());
            } catch (NumberFormatException ignored) {
                return fallback;
            }
        }
        return fallback;
    }

    private static int clamp(int value, int min, int max) {
        return Math.max(min, Math.min(max, value));
    }
}
