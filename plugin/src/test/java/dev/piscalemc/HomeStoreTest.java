package dev.piscalemc;

import dev.piscalemc.essentials.HomeStore;
import dev.piscalemc.essentials.HomeStore.SetHomeResult;
import dev.piscalemc.hub.LastLocationStore.SavedLocation;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

import java.nio.file.Path;
import java.util.List;
import java.util.UUID;
import java.util.logging.Logger;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

class HomeStoreTest {

    @Test
    void enforcesMaxHomesNormalizesNamesAndRoundTripsJson(@TempDir Path tempDir) {
        Path file = tempDir.resolve("homes.json");
        Logger logger = Logger.getLogger("test");
        UUID player = UUID.fromString("12345678-1234-1234-1234-1234567890ab");

        HomeStore store = new HomeStore(file, 2, logger);
        SavedLocation a = new SavedLocation("world", 10.5, 64.0, -20.5, 0.0f, 0.0f, 1000L);
        SavedLocation b = new SavedLocation("world", 50.0, 70.0, 60.0, 90.0f, -10.0f, 2000L);
        SavedLocation c = new SavedLocation("world_nether", -5.0, 65.0, 12.0, 180.0f, 0.0f, 3000L);

        assertEquals("home", HomeStore.normalizeName(null));
        assertEquals("my_base-1", HomeStore.normalizeName("  My_Base-1!  "));

        assertEquals(SetHomeResult.SAVED, store.setHome(player, null, a));
        assertEquals(SetHomeResult.SAVED, store.setHome(player, "Farm!", b));
        assertEquals(SetHomeResult.LIMIT_REACHED, store.setHome(player, "extra", c));
        // Updating existing home still succeeds at the cap.
        assertEquals(SetHomeResult.UPDATED, store.setHome(player, "HOME", c));

        assertEquals(List.of("farm", "home"), store.listHomes(player));
        assertTrue(store.save());

        HomeStore reloaded = new HomeStore(file, 2, logger);
        assertEquals(2, reloaded.load());
        assertEquals(c, reloaded.getHome(player, "home"));
        assertEquals(b, reloaded.getHome(player, "farm"));

        assertTrue(reloaded.deleteHome(player, "farm"));
        assertFalse(reloaded.deleteHome(player, "missing"));
        assertNull(reloaded.getHome(player, "farm"));
        assertEquals(1, reloaded.totalHomeCount());
    }
}
