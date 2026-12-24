package dev.piscalemc;

import dev.piscalemc.maintenance.IdleMaintenanceScheduler;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;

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
}
