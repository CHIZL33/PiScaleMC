package dev.piscalemc.hub;

import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class StarterHubIslandTest {

    @Test
    void shouldBuildIslandRespectsAllGuards() {
        assertTrue(StarterHubIsland.shouldBuildIsland(true, true, false, false, false));
        assertFalse(StarterHubIsland.shouldBuildIsland(false, true, false, false, false));
        assertFalse(StarterHubIsland.shouldBuildIsland(true, false, false, false, false));
        assertFalse(StarterHubIsland.shouldBuildIsland(true, true, true, false, false));
        assertFalse(StarterHubIsland.shouldBuildIsland(true, true, false, true, false));
        assertFalse(StarterHubIsland.shouldBuildIsland(true, true, false, false, true));
    }

    @Test
    void islandSurfaceDepthTapersFromCenterToRim() {
        int center = StarterHubIsland.islandSurfaceDepth(0, 0, StarterHubIsland.ISLAND_RADIUS);
        int mid = StarterHubIsland.islandSurfaceDepth(8, 0, StarterHubIsland.ISLAND_RADIUS);
        int rim = StarterHubIsland.islandSurfaceDepth(17, 0, StarterHubIsland.ISLAND_RADIUS);
        int outside = StarterHubIsland.islandSurfaceDepth(18, 0, StarterHubIsland.ISLAND_RADIUS);

        assertTrue(center >= 10, "Center should have deep floating underside");
        assertTrue(center > mid, "Center should be deeper than mid radius");
        assertTrue(mid > rim, "Mid radius should be deeper than rim");
        assertTrue(rim >= 1, "Rim should still be solid");
        assertEquals(0, outside, "Outside radius must be empty void");
    }

    @Test
    void shouldSpawnInHubHandlesAllModes() {
        assertTrue(HubProtectionListener.shouldSpawnInHub("always", true));
        assertTrue(HubProtectionListener.shouldSpawnInHub("always", false));
        assertTrue(HubProtectionListener.shouldSpawnInHub("first", false));
        assertFalse(HubProtectionListener.shouldSpawnInHub("first", true));
        assertFalse(HubProtectionListener.shouldSpawnInHub("never", false));
        assertFalse(HubProtectionListener.shouldSpawnInHub("never", true));
        assertFalse(HubProtectionListener.shouldSpawnInHub(null, false));
    }

    @Test
    void shouldRescueFromVoidOnlyInsideProtectedHubWorld() {
        assertTrue(HubProtectionListener.shouldRescueFromVoid(true, true, "world_hub", "world_hub", 59.0));
        assertFalse(HubProtectionListener.shouldRescueFromVoid(true, true, "world_hub", "world_hub", 85.0));
        assertFalse(HubProtectionListener.shouldRescueFromVoid(true, true, "world", "world_hub", 10.0));
        assertFalse(HubProtectionListener.shouldRescueFromVoid(false, true, "world_hub", "world_hub", 10.0));
        assertFalse(HubProtectionListener.shouldRescueFromVoid(true, false, "world_hub", "world_hub", 10.0));
    }
}
