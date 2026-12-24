package dev.piscalemc;

import dev.piscalemc.hub.LastLocationStore;
import dev.piscalemc.hub.LastLocationStore.SavedLocation;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

import java.nio.file.Files;
import java.nio.file.Path;
import java.util.UUID;
import java.util.logging.Logger;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

class LastLocationStoreTest {

    @Test
    void atomicSaveAndReloadRoundTripsExactCoordinates(@TempDir Path tempDir) {
        Path file = tempDir.resolve("player-locations.json");
        Logger logger = Logger.getLogger("test");
        UUID p1 = UUID.fromString("11111111-2222-3333-4444-555555555555");
        UUID p2 = UUID.fromString("aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee");

        LastLocationStore store = new LastLocationStore(file, logger);
        assertFalse(store.isDirty());
        assertEquals(0, store.load());

        SavedLocation loc1 = new SavedLocation("world", 123.5, 64.0, -456.25, 90.0f, -15.5f, 1700000000000L);
        SavedLocation loc2 = new SavedLocation("world_nether", -42.0, 72.5, 88.75, -180.0f, 5.0f, 1700000005000L);
        store.put(p1, loc1);
        store.put(p2, loc2);
        assertTrue(store.isDirty());
        assertTrue(store.save());
        assertFalse(store.isDirty());
        assertTrue(Files.isRegularFile(file));
        assertFalse(Files.exists(tempDir.resolve("player-locations.json.tmp")));

        LastLocationStore reloaded = new LastLocationStore(file, logger);
        assertEquals(2, reloaded.load());
        assertEquals(loc1, reloaded.get(p1));
        assertEquals(loc2, reloaded.get(p2));

        assertNotNull(reloaded.remove(p1));
        assertNull(reloaded.get(p1));
        assertEquals(1, reloaded.size());
        assertTrue(reloaded.saveIfDirty());
        assertFalse(reloaded.saveIfDirty());
    }
}
