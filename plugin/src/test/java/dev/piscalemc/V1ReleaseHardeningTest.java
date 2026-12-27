package dev.piscalemc;

import dev.piscalemc.telemetry.PiTelemetryCollector;
import org.junit.jupiter.api.Test;

import java.util.List;
import java.util.Set;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

class V1ReleaseHardeningTest {

    @Test
    void detectsEssentialsAndCmiConflictsCaseInsensitively() {
        assertNull(PiScalePlugin.detectConflictingEssentialsPlugin(Set.of()));
        assertNull(PiScalePlugin.detectConflictingEssentialsPlugin(Set.of("LuckPerms", "Chunky", "Geyser-Spigot")));
        assertEquals("Essentials", PiScalePlugin.detectConflictingEssentialsPlugin(Set.of("LuckPerms", "Essentials")));
        assertEquals("EssentialsX", PiScalePlugin.detectConflictingEssentialsPlugin(Set.of("EssentialsX")));
        assertEquals("cmi", PiScalePlugin.detectConflictingEssentialsPlugin(Set.of("cmi")));
    }

    @Test
    void yieldsConflictingCommandsAndRespectsModuleToggles() {
        List<String> allEnabledNoConflict = PiScalePlugin.resolveCommandsToRegister(true, true, null);
        assertTrue(allEnabledNoConflict.contains("hub"));
        assertTrue(allEnabledNoConflict.contains("rtp"));
        assertTrue(allEnabledNoConflict.contains("home"));
        assertTrue(allEnabledNoConflict.contains("tpa"));

        List<String> yielded = PiScalePlugin.resolveCommandsToRegister(true, true, "EssentialsX");
        assertTrue(yielded.contains("hub"));
        assertFalse(yielded.contains("rtp"));
        assertFalse(yielded.contains("back"));
        assertFalse(yielded.contains("home"));
        assertFalse(yielded.contains("tpa"));

        List<String> essentialsOnly = PiScalePlugin.resolveCommandsToRegister(true, false, null);
        assertFalse(essentialsOnly.contains("hub"));
        assertTrue(essentialsOnly.contains("home"));

        List<String> allDisabled = PiScalePlugin.resolveCommandsToRegister(false, false, null);
        assertTrue(allDisabled.isEmpty());
    }

    @Test
    void betaExperimentsRequireExplicitOptIn() {
        assertFalse(PiScalePlugin.isBetaExperimentsAllowed(false));
        assertTrue(PiScalePlugin.isBetaExperimentsAllowed(true));
    }

    @Test
    void telemetryModeDescribesPiLinuxAndNonPiFallbackCleanly() {
        assertEquals("pi5-full (thermal+vcgencmd)",
                PiTelemetryCollector.describeTelemetryMode("Linux", true, true));
        assertEquals("linux-generic (thermal_zone0)",
                PiTelemetryCollector.describeTelemetryMode("Linux", true, false));
        assertEquals("linux-fallback (no thermal sensor)",
                PiTelemetryCollector.describeTelemetryMode("Linux", false, false));
        assertEquals("jvm-fallback (Windows 11)",
                PiTelemetryCollector.describeTelemetryMode("Windows 11", false, false));
        assertEquals("jvm-fallback (Mac OS X)",
                PiTelemetryCollector.describeTelemetryMode("Mac OS X", false, false));
    }
}
