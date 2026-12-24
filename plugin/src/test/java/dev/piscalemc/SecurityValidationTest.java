package dev.piscalemc;

import dev.piscalemc.essentials.HomeStore;
import dev.piscalemc.hub.LastLocationStore.SavedLocation;
import dev.piscalemc.telemetry.PiTelemetryCollector;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

class SecurityValidationTest {

    @Test
    void rejectsNonFiniteAndTraversalSavedLocations() {
        assertThrows(IllegalArgumentException.class,
                () -> new SavedLocation("world", Double.NaN, 64.0, 0.0, 0.0f, 0.0f, 1L));
        assertThrows(IllegalArgumentException.class,
                () -> new SavedLocation("world", 0.0, Double.POSITIVE_INFINITY, 0.0, 0.0f, 0.0f, 1L));
        assertThrows(IllegalArgumentException.class,
                () -> new SavedLocation("world", 0.0, 64.0, 0.0, Float.NaN, 0.0f, 1L));
        assertThrows(IllegalArgumentException.class,
                () -> new SavedLocation("../world", 0.0, 64.0, 0.0, 0.0f, 0.0f, 1L));
        assertThrows(IllegalArgumentException.class,
                () -> new SavedLocation("world\0evil", 0.0, 64.0, 0.0, 0.0f, 0.0f, 1L));
    }

    @Test
    void sanitizesOversizedAndControlCharHomeNames() {
        assertEquals("", HomeStore.normalizeName("!!!\n\r\t$$$"));
        String longName = HomeStore.normalizeName("a".repeat(60));
        assertTrue(longName.length() <= 24);
        assertEquals("safe_name-9", HomeStore.normalizeName("../Safe_Name-9\u0007"));
    }

    @Test
    void enforcesLoopbackBindingForTelemetryHttp() {
        assertEquals("127.0.0.1", PiTelemetryCollector.enforceLoopbackHost("0.0.0.0"));
        assertEquals("127.0.0.1", PiTelemetryCollector.enforceLoopbackHost("::"));
        assertEquals("127.0.0.1", PiTelemetryCollector.enforceLoopbackHost("192.168.1.50"));
        assertEquals("127.0.0.1", PiTelemetryCollector.enforceLoopbackHost(null));
        assertEquals("127.0.0.1", PiTelemetryCollector.enforceLoopbackHost("127.0.0.1"));
        assertEquals("localhost", PiTelemetryCollector.enforceLoopbackHost("localhost"));
        assertEquals("::1", PiTelemetryCollector.enforceLoopbackHost("::1"));
    }
}
