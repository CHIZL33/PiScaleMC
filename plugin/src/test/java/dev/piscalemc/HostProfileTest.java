package dev.piscalemc;

import dev.piscalemc.telemetry.HostProfile;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class HostProfileTest {

    @Test
    void classifiesRaspberryPi516Gb() {
        HostProfile profile = HostProfile.classify("Linux", "aarch64", 4, 16_000L);
        assertEquals(HostProfile.PI5_16GB, profile.id());
        assertTrue(profile.arm64());
        assertEquals("g1gc", profile.recommendedGc());
        assertTrue(profile.recommendedHeapMb() >= 8_192 && profile.recommendedHeapMb() <= 10_240);
        assertTrue(profile.summary().contains("pi5-16gb"));
    }

    @Test
    void classifiesLowRamSbc() {
        HostProfile profile = HostProfile.classify("Linux", "aarch64", 4, 4_096L);
        assertEquals(HostProfile.SBC_LOW_RAM, profile.id());
        assertTrue(profile.arm64());
        assertEquals("g1gc", profile.recommendedGc());
        assertTrue(profile.recommendedHeapMb() <= 2_500);
    }

    @Test
    void classifiesWindowsDesktopPc() {
        HostProfile profile = HostProfile.classify("Windows 11", "amd64", 8, 15_974L);
        assertEquals(HostProfile.DESKTOP_PC, profile.id());
        assertFalse(profile.arm64());
        assertEquals("g1gc", profile.recommendedGc());
        assertTrue(profile.recommendedHeapMb() >= 8_192 && profile.recommendedHeapMb() <= 10_240);
    }

    @Test
    void classifiesHighRamLinuxServerWithZgcRecommendation() {
        HostProfile profile = HostProfile.classify("Linux", "amd64", 16, 32_768L);
        assertEquals(HostProfile.LINUX_SERVER, profile.id());
        assertFalse(profile.arm64());
        assertEquals("zgc", profile.recommendedGc());
    }
}
