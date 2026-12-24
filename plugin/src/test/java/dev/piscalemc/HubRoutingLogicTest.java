package dev.piscalemc;

import dev.piscalemc.hub.HubPortalListener;
import dev.piscalemc.hub.HubPortalListener.RouteAction;
import dev.piscalemc.hub.SafeRtpService;
import org.junit.jupiter.api.Test;

import java.util.Random;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

class HubRoutingLogicTest {

    @Test
    void portalReturnsSavedPlayerOrRtpsFirstTimePlayer() {
        assertEquals(
                RouteAction.RETURN_SAVED,
                HubPortalListener.decidePortalAction(true, true, "world_hub", "world_hub", true, true)
        );
        assertEquals(
                RouteAction.RTP_NEW,
                HubPortalListener.decidePortalAction(true, true, "world_hub", "world_hub", true, false)
        );
        // Outside hub or non-nether portal or disabled -> IGNORE.
        assertEquals(
                RouteAction.IGNORE,
                HubPortalListener.decidePortalAction(true, true, "world", "world_hub", true, true)
        );
        assertEquals(
                RouteAction.IGNORE,
                HubPortalListener.decidePortalAction(true, true, "world_hub", "world_hub", false, true)
        );
        assertEquals(
                RouteAction.IGNORE,
                HubPortalListener.decidePortalAction(false, true, "world_hub", "world_hub", true, true)
        );
        assertEquals(
                RouteAction.IGNORE,
                HubPortalListener.decidePortalAction(true, false, "world_hub", "world_hub", true, true)
        );
    }

    @Test
    void rtpCoordsStayWithinConfiguredRing() {
        Random rng = new Random(42L);
        int minR = 150;
        int maxR = 2500;
        for (int i = 0; i < 500; i++) {
            int[] c = SafeRtpService.pickCandidateCoords(100, -200, minR, maxR, rng);
            double dx = c[0] - 100;
            double dz = c[1] + 200;
            double dist = Math.hypot(dx, dz);
            assertTrue(dist >= minR - 1.5 && dist <= maxR + 1.5,
                    "RTP distance out of ring: " + dist);
        }
    }

    @Test
    void rtpCooldownCalculatesRemainingSecondsCleanly() {
        long now = 100_000L;
        assertEquals(0L, SafeRtpService.remainingCooldownSeconds(0L, 60, now));
        assertEquals(60L, SafeRtpService.remainingCooldownSeconds(now, 60, now));
        assertEquals(15L, SafeRtpService.remainingCooldownSeconds(now - 45_000L, 60, now));
        assertEquals(0L, SafeRtpService.remainingCooldownSeconds(now - 60_000L, 60, now));
        assertEquals(0L, SafeRtpService.remainingCooldownSeconds(now - 10_000L, 0, now));
    }
}
