package dev.piscalemc;

import dev.piscalemc.config.ProfileConfig;
import dev.piscalemc.config.ProfileManager;
import org.junit.jupiter.api.Test;

import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class ProfileConfigTest {

    @Test
    void defaultsLoadVanillaFaithfulAndExtreme() {
        ProfileManager manager = new ProfileManager();
        assertEquals("vanilla-faithful", manager.getActiveProfileName());
        assertTrue(manager.getAvailableProfiles().contains("vanilla-faithful"));
        assertTrue(manager.getAvailableProfiles().contains("extreme"));

        assertTrue(manager.getActiveProfile().protectNamedEntities());
        assertTrue(manager.getActiveProfile().protectTradingVillagers());
        assertTrue(manager.getProfile("extreme").entityCapPerChunk()
                < manager.getProfile("vanilla-faithful").entityCapPerChunk());
    }

    @Test
    void switchProfileWorksCaseInsensitivelyAndRejectsUnknown() {
        ProfileManager manager = new ProfileManager();
        assertTrue(manager.switchProfile("EXTREME"));
        assertEquals("extreme", manager.getActiveProfileName());
        assertFalse(manager.switchProfile("nonexistent-profile"));
        assertEquals("extreme", manager.getActiveProfileName());
    }

    @Test
    void loadFromMapsAppliesOverridesAndClampsInvalidBounds() {
        ProfileManager manager = new ProfileManager();
        Map<String, Map<String, Object>> raw = Map.of(
                "vanilla-faithful", Map.of(
                        "description", "Custom SMP",
                        "governor", Map.of(
                                "min-view-distance", 1,
                                "max-view-distance", 99,
                                "hysteresis-degrade-samples", 5
                        ),
                        "entities", Map.of(
                                "cap-per-chunk", 48
                        )
                )
        );
        manager.loadFromMaps(raw, "vanilla-faithful");
        ProfileConfig loaded = manager.getActiveProfile();

        assertEquals("Custom SMP", loaded.description());
        assertEquals(2, loaded.minViewDistance());
        assertEquals(32, loaded.maxViewDistance());
        assertEquals(5, loaded.hysteresisDegradeSamples());
        assertEquals(48, loaded.entityCapPerChunk());
    }
}
