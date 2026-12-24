package dev.piscalemc;

import dev.piscalemc.config.ProfileConfig;
import dev.piscalemc.governor.TpsGovernor.Decision;
import dev.piscalemc.governor.TpsGovernor.GovernorEngine;
import dev.piscalemc.governor.TpsGovernor.GovernorState;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class TpsGovernorTest {

    @Test
    void hysteresisPreventsSingleSpikeFlapping() {
        ProfileConfig profile = ProfileConfig.defaultVanillaFaithful();
        GovernorEngine engine = new GovernorEngine(profile);

        assertEquals(GovernorState.OPTIMAL, engine.getState());
        assertEquals(profile.maxViewDistance(), engine.getCurrentViewDistance());

        // Single brief dip should NOT trigger throttling (hysteresisDegradeSamples == 3).
        Decision d1 = engine.evaluate(17.5, 44.0);
        assertEquals(GovernorState.OPTIMAL, d1.state());
        assertFalse(d1.stateChanged());

        // Recovery sample resets the degrade counter.
        Decision d2 = engine.evaluate(20.0, 28.0);
        assertEquals(GovernorState.OPTIMAL, d2.state());
        assertFalse(d2.stateChanged());

        // Another single dip still does not flap.
        Decision d3 = engine.evaluate(17.0, 45.0);
        assertEquals(GovernorState.OPTIMAL, d3.state());
        assertFalse(d3.stateChanged());
    }

    @Test
    void transitionsToCriticalAndRecoversOneStepAtATime() {
        ProfileConfig profile = ProfileConfig.defaultVanillaFaithful();
        GovernorEngine engine = new GovernorEngine(profile);

        // 3 consecutive critical samples -> CRITICAL.
        assertFalse(engine.evaluate(13.0, 68.0).stateChanged());
        assertFalse(engine.evaluate(12.5, 70.0).stateChanged());
        Decision critical = engine.evaluate(12.0, 72.0);
        assertTrue(critical.stateChanged());
        assertEquals(GovernorState.CRITICAL, critical.state());
        assertEquals(profile.minViewDistance(), critical.targetViewDistance());
        assertEquals(profile.minSimulationDistance(), critical.targetSimulationDistance());

        // Deadband sample (healthy-ish TPS but MSPT above recoverMspt=36) must hold steady.
        for (int i = 0; i < 10; i++) {
            Decision deadband = engine.evaluate(19.5, 39.0);
            assertEquals(GovernorState.CRITICAL, deadband.state());
            assertFalse(deadband.stateChanged());
        }

        // 6 consecutive healthy samples -> step up from CRITICAL to THROTTLED_HEAVY.
        for (int i = 0; i < 5; i++) {
            assertFalse(engine.evaluate(20.0, 25.0).stateChanged());
        }
        Decision recovered = engine.evaluate(20.0, 25.0);
        assertTrue(recovered.stateChanged());
        assertEquals(GovernorState.CRITICAL, recovered.previousState());
        assertEquals(GovernorState.THROTTLED_HEAVY, recovered.state());
    }

    @Test
    void profileSwitchClampsDistancesSafely() {
        GovernorEngine engine = new GovernorEngine(ProfileConfig.defaultVanillaFaithful());
        ProfileConfig extreme = ProfileConfig.defaultExtreme();

        engine.updateProfile(extreme);
        assertEquals(extreme.maxViewDistance(), engine.getCurrentViewDistance());
        assertEquals(extreme.maxSimulationDistance(), engine.getCurrentSimulationDistance());
    }
}
