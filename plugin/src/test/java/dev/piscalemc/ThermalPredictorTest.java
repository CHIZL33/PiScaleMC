package dev.piscalemc.beta;

import dev.piscalemc.beta.ThermalPredictor.ThermalAdvice;
import dev.piscalemc.beta.ThermalPredictor.ThermalState;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

class ThermalPredictorTest {

    @Test
    void respectsMinimumSampleGuardBeforePredicting() {
        ThermalPredictor predictor = new ThermalPredictor();
        assertEquals(ThermalState.COOL, predictor.record(0.0, 50.0).state());
        assertEquals(ThermalState.COOL, predictor.record(5.0, 58.0).state());
        ThermalAdvice third = predictor.record(10.0, 66.0);
        // Only 3 samples recorded (< default minSamples=4): no premature PRE_THROTTLE.
        assertEquals(ThermalState.COOL, third.state());
        assertNull(third.secondsToThrottle());
        assertEquals(3, third.sampleCount());
    }

    @Test
    void staysCoolDuringSteadyTemperature() {
        ThermalPredictor predictor = new ThermalPredictor();
        ThermalAdvice advice = null;
        for (int i = 0; i < 6; i++) {
            advice = predictor.record(i * 5.0, 52.0);
        }
        assertNotNull(advice);
        assertEquals(ThermalState.COOL, advice.state());
        assertFalse(advice.shouldShedLoad());
        assertEquals(0.0, advice.slopeCPerSec(), 1e-6);
        assertNull(advice.secondsToThrottle());
    }

    @Test
    void triggersPreThrottleProactivelyDuringRapidHeatingRamp() {
        ThermalPredictor predictor = new ThermalPredictor();
        // Heating at +0.5 °C/s: 60 -> 62.5 -> 65 -> 67.5 -> 70 (still 10°C below 80°C cliff!)
        ThermalAdvice advice = null;
        for (int i = 0; i < 5; i++) {
            advice = predictor.record(i * 5.0, 60.0 + i * 2.5);
        }
        assertNotNull(advice);
        assertEquals(ThermalState.PRE_THROTTLE, advice.state());
        assertTrue(advice.shouldShedLoad());
        assertEquals(0.5, advice.slopeCPerSec(), 0.001);
        assertNotNull(advice.secondsToThrottle());
        assertEquals(20.0, advice.secondsToThrottle(), 0.1);
    }

    @Test
    void coolingTrendReturnsWarmNotPreThrottle() {
        ThermalPredictor predictor = new ThermalPredictor();
        ThermalAdvice advice = null;
        // Cooling from 76°C down to 70°C at -0.3 °C/s
        for (int i = 0; i < 5; i++) {
            advice = predictor.record(i * 5.0, 76.0 - i * 1.5);
        }
        assertNotNull(advice);
        assertEquals(ThermalState.WARM, advice.state());
        assertFalse(advice.shouldShedLoad());
        assertEquals(-0.3, advice.slopeCPerSec(), 0.001);
        assertNull(advice.secondsToThrottle());
    }

    @Test
    void triggersThrottlingAtOrAboveCliff() {
        ThermalPredictor predictor = new ThermalPredictor();
        ThermalAdvice advice = predictor.record(0.0, 81.2);
        assertEquals(ThermalState.THROTTLING, advice.state());
        assertTrue(advice.shouldShedLoad());
        assertEquals(0.0, advice.secondsToThrottle(), 1e-6);
    }
}
