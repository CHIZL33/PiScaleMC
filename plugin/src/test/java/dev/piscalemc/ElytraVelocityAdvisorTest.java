package dev.piscalemc.beta;

import dev.piscalemc.beta.ElytraVelocityAdvisor.VelocityAdvice;
import dev.piscalemc.beta.ThermalPredictor.ThermalAdvice;
import dev.piscalemc.beta.ThermalPredictor.ThermalState;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class ElytraVelocityAdvisorTest {

    @Test
    void normalSpeedAndCoolThermalsKeepFullViewDistance() {
        ElytraVelocityAdvisor advisor = new ElytraVelocityAdvisor();
        ThermalAdvice cool = new ThermalAdvice(ThermalState.COOL, 52.0, 0.0, null, 5);

        VelocityAdvice advice = advisor.evaluate(5.6, 8, cool);
        assertEquals(8, advice.effectiveViewDistance());
        assertFalse(advice.prioritizeForwardPrefetch());
        assertFalse(advice.throttleFireworkBoost());
    }

    @Test
    void cruiseAndFastElytraEnableForwardPrefetchAndScaleViewDistance() {
        ElytraVelocityAdvisor advisor = new ElytraVelocityAdvisor();

        VelocityAdvice cruise = advisor.evaluate(22.0, 8, null);
        assertEquals(8, cruise.effectiveViewDistance());
        assertTrue(cruise.prioritizeForwardPrefetch());
        assertFalse(cruise.throttleFireworkBoost());

        VelocityAdvice fast = advisor.evaluate(36.0, 8, null);
        assertEquals(7, fast.effectiveViewDistance());
        assertTrue(fast.prioritizeForwardPrefetch());
        assertFalse(fast.throttleFireworkBoost());
    }

    @Test
    void supersonicBurstThrottlesFireworkAndCombinesWithThermalPenalty() {
        ElytraVelocityAdvisor advisor = new ElytraVelocityAdvisor();
        ThermalAdvice preThrottle = new ThermalAdvice(ThermalState.PRE_THROTTLE, 70.0, 0.4, 25.0, 6);
        ThermalAdvice throttling = new ThermalAdvice(ThermalState.THROTTLING, 81.0, 0.2, 0.0, 6);

        VelocityAdvice pre = advisor.evaluate(50.0, 8, preThrottle);
        assertEquals(5, pre.effectiveViewDistance());
        assertTrue(pre.prioritizeForwardPrefetch());
        assertTrue(pre.throttleFireworkBoost());

        // Never drops below configured floor (minViewDistance == 3).
        VelocityAdvice clamped = advisor.evaluate(55.0, 5, throttling);
        assertEquals(3, clamped.effectiveViewDistance());
        assertTrue(clamped.throttleFireworkBoost());
    }

    @Test
    void convertsPerTickVelocityToBlocksPerSecondSafely() {
        assertEquals(40.0, ElytraVelocityAdvisor.horizontalSpeedBps(1.2, 1.6), 0.001);
        assertEquals(0.0, ElytraVelocityAdvisor.horizontalSpeedBps(Double.NaN, 1.0), 0.001);
    }
}
