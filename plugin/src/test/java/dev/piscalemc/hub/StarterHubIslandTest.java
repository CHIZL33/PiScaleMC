package dev.piscalemc.hub;

import org.junit.jupiter.api.Test;

import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class StarterHubIslandTest {

    @Test
    void shouldLoadHubWorldLoadsDownloadedMapsEvenWhenAutoCreateDisabled() {
        assertTrue(StarterHubIsland.shouldLoadHubWorld(true, false, true, false));
        assertTrue(StarterHubIsland.shouldLoadHubWorld(true, true, false, false));
        assertFalse(StarterHubIsland.shouldLoadHubWorld(true, false, false, false));
        assertFalse(StarterHubIsland.shouldLoadHubWorld(false, true, true, false));
        assertFalse(StarterHubIsland.shouldLoadHubWorld(true, true, true, true));
    }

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
    void computeVoidRescueYClampsSafelyBelowDownloadedMapSpawn() {
        assertEquals(0.0, HubProtectionListener.computeVoidRescueY(0.0, 64.0));
        assertEquals(39.0, HubProtectionListener.computeVoidRescueY(60.0, 64.0));
        assertEquals(35.0, HubProtectionListener.computeVoidRescueY(35.0, 101.0));
    }

    @Test
    void shouldRescueFromVoidOnlyInsideProtectedHubWorld() {
        assertTrue(HubProtectionListener.shouldRescueFromVoid(true, true, "world_hub", "world_hub", -5.0, 0.0));
        assertFalse(HubProtectionListener.shouldRescueFromVoid(true, true, "world_hub", "world_hub", 58.0, 0.0));
        assertFalse(HubProtectionListener.shouldRescueFromVoid(true, true, "world", "world_hub", -20.0, 0.0));
        assertFalse(HubProtectionListener.shouldRescueFromVoid(false, true, "world_hub", "world_hub", -20.0, 0.0));
        assertFalse(HubProtectionListener.shouldRescueFromVoid(true, false, "world_hub", "world_hub", -20.0, 0.0));
    }

    @Test
    void buildTutorialLinesIncludesCoreCommandsAndServerName() {
        List<String> lines = HubTutorial.buildTutorialLines("play.example.com");
        assertTrue(lines.size() >= 5);
        String joined = String.join("\n", lines);
        assertTrue(joined.contains("play.example.com"));
        assertTrue(joined.contains("/rtp"));
        assertTrue(joined.contains("/sethome"));
        assertTrue(joined.contains("/tpa"));
        assertTrue(joined.contains("/hub"));
        assertTrue(joined.contains("/tutorial"));
    }

    @Test
    void hubNpcManagerParsesTagsAndProfessionsSafely() {
        assertEquals("wild", HubNpcManager.findNpcId(List.of("other", "piscalemc_hub_npc:wild")));
        assertEquals(null, HubNpcManager.findNpcId(List.of("unrelated")));
        assertEquals("CARTOGRAPHER", HubNpcManager.normalizeProfessionKey("cartographer"));
        assertEquals("TOOLSMITH", HubNpcManager.normalizeProfessionKey("smith"));
        assertEquals("LIBRARIAN", HubNpcManager.normalizeProfessionKey("UNKNOWN"));
    }

    @Test
    void resolveWorldGameModeProtectsHubAndRestoresSurvival() {
        assertEquals(org.bukkit.GameMode.ADVENTURE, HubProtectionListener.resolveWorldGameMode(true, false, true));
        assertEquals(org.bukkit.GameMode.SURVIVAL, HubProtectionListener.resolveWorldGameMode(true, false, false));
        assertEquals(null, HubProtectionListener.resolveWorldGameMode(true, true, true));
        assertEquals(null, HubProtectionListener.resolveWorldGameMode(false, false, true));
    }

    @Test
    void originsChatHelperValidatesChoicesSafely() {
        assertEquals("phantom", OriginsChatHelper.parseOriginChoice("Phantom", OriginsChatHelper.getOriginIds()));
        assertEquals("avian", OriginsChatHelper.parseOriginChoice("origins:avian", OriginsChatHelper.getOriginIds()));
        assertEquals(null, OriginsChatHelper.parseOriginChoice("dragon", OriginsChatHelper.getOriginIds()));
        assertEquals(10, OriginsChatHelper.getOriginIds().size());
    }
}
