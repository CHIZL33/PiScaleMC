package dev.piscalemc;

import dev.piscalemc.maintenance.IdleMaintenanceScheduler;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

class IdleMaintenanceChunkyTest {

    @Test
    void returnsNullWhenFeatureDisabledByDefault() {
        assertNull(IdleMaintenanceScheduler.resolveChunkyCommand(false, true, true));
        assertNull(IdleMaintenanceScheduler.resolveChunkyCommand(false, true, false));
        assertNull(IdleMaintenanceScheduler.resolveChunkyCommand(false, false, true));
    }

    @Test
    void returnsNullWhenChunkyPluginAbsent() {
        assertNull(IdleMaintenanceScheduler.resolveChunkyCommand(true, false, true));
        assertNull(IdleMaintenanceScheduler.resolveChunkyCommand(true, false, false));
    }

    @Test
    void dispatchesContinueOnIdleAndPauseOnJoinWhenEnabledAndInstalled() {
        assertEquals("chunky continue", IdleMaintenanceScheduler.resolveChunkyCommand(true, true, true));
        assertEquals("chunky pause", IdleMaintenanceScheduler.resolveChunkyCommand(true, true, false));
    }

    @Test
    void safeIdleRestartRespectsOptInPlayersAndUptimeThreshold() {
        long twentyFourHoursMs = 24L * 3_600_000L;
        // Disabled by default (thresholdHours == 0).
        assertFalse(IdleMaintenanceScheduler.shouldSafeRestart(twentyFourHoursMs * 2, 0, 0));
        // Never restart while any player is online.
        assertFalse(IdleMaintenanceScheduler.shouldSafeRestart(twentyFourHoursMs * 2, 1, 24));
        // Not yet past threshold.
        assertFalse(IdleMaintenanceScheduler.shouldSafeRestart(twentyFourHoursMs - 1_000L, 0, 24));
        // Triggers cleanly when threshold > 0, uptime >= threshold, and 0 players online.
        assertTrue(IdleMaintenanceScheduler.shouldSafeRestart(twentyFourHoursMs, 0, 24));
    }
}
