package dev.piscalemc.beta;

/**
 * Predictive thermal-throttle guard for Raspberry Pi 5 / passive SBCs.
 *
 * <p>Maintains a fixed-size rolling ring buffer of {@code (epochSec, tempC)}
 * samples and runs ordinary least-squares (OLS) linear regression to detect
 * rapid heating ramps and trigger {@link ThermalState#PRE_THROTTLE}
 * <em>before</em> the CPU hits the hardware throttle cliff (default 80.0°C).</p>
 *
 * <p>Pure Java and thread-safe with zero Bukkit dependencies.</p>
 */
public final class ThermalPredictor {

    public static final double DEFAULT_THROTTLE_TEMP_C = 80.0;
    public static final double DEFAULT_WARM_TEMP_C = 68.0;
    public static final double DEFAULT_MIN_PRE_THROTTLE_SLOPE_C_PER_SEC = 0.05;
    public static final double DEFAULT_LEAD_WINDOW_SEC = 45.0;
    public static final int DEFAULT_CAPACITY = 24;
    public static final int DEFAULT_MIN_SAMPLES = 4;

    public enum ThermalState {
        COOL,
        WARM,
        PRE_THROTTLE,
        THROTTLING
    }

    public record ThermalAdvice(
            ThermalState state,
            double currentTempC,
            double slopeCPerSec,
            Double secondsToThrottle,
            int sampleCount
    ) {
        public boolean shouldShedLoad() {
            return state == ThermalState.PRE_THROTTLE || state == ThermalState.THROTTLING;
        }
    }

    private final double[] timestamps;
    private final double[] temps;
    private final int capacity;
    private final int minSamples;
    private final double throttleTempC;
    private final double warmTempC;
    private final double minPreThrottleSlope;
    private final double leadWindowSec;

    private int head = 0;
    private int count = 0;

    public ThermalPredictor() {
        this(
                DEFAULT_CAPACITY,
                DEFAULT_MIN_SAMPLES,
                DEFAULT_THROTTLE_TEMP_C,
                DEFAULT_WARM_TEMP_C,
                DEFAULT_MIN_PRE_THROTTLE_SLOPE_C_PER_SEC,
                DEFAULT_LEAD_WINDOW_SEC
        );
    }

    public ThermalPredictor(
            int capacity,
            int minSamples,
            double throttleTempC,
            double warmTempC,
            double minPreThrottleSlope,
            double leadWindowSec
    ) {
        this.capacity = Math.max(2, capacity);
        this.minSamples = Math.max(2, Math.min(this.capacity, minSamples));
        this.throttleTempC = throttleTempC;
        this.warmTempC = warmTempC;
        this.minPreThrottleSlope = Math.max(0.0, minPreThrottleSlope);
        this.leadWindowSec = Math.max(1.0, leadWindowSec);
        this.timestamps = new double[this.capacity];
        this.temps = new double[this.capacity];
    }

    /**
     * Records a new temperature reading and returns updated thermal advice.
     */
    public synchronized ThermalAdvice record(double epochSec, double tempC) {
        if (!Double.isFinite(epochSec) || !Double.isFinite(tempC)) {
            return evaluate();
        }
        timestamps[head] = epochSec;
        temps[head] = tempC;
        head = (head + 1) % capacity;
        if (count < capacity) {
            count++;
        }
        return evaluate();
    }

    /**
     * Evaluates the current rolling window via OLS linear regression.
     */
    public synchronized ThermalAdvice evaluate() {
        if (count == 0) {
            return new ThermalAdvice(ThermalState.COOL, 0.0, 0.0, null, 0);
        }

        int latestIdx = (head - 1 + capacity) % capacity;
        double currentTemp = temps[latestIdx];

        if (currentTemp >= throttleTempC) {
            double slope = count >= minSamples ? computeOlsSlope() : 0.0;
            return new ThermalAdvice(ThermalState.THROTTLING, currentTemp, slope, 0.0, count);
        }

        if (count < minSamples) {
            ThermalState early = currentTemp >= warmTempC ? ThermalState.WARM : ThermalState.COOL;
            return new ThermalAdvice(early, currentTemp, 0.0, null, count);
        }

        double slope = computeOlsSlope();
        Double secondsToThrottle = slope > 0.001
                ? (throttleTempC - currentTemp) / slope
                : null;

        ThermalState state;
        if (slope > minPreThrottleSlope
                && secondsToThrottle != null
                && secondsToThrottle <= leadWindowSec) {
            state = ThermalState.PRE_THROTTLE;
        } else if (currentTemp >= warmTempC) {
            state = ThermalState.WARM;
        } else {
            state = ThermalState.COOL;
        }

        return new ThermalAdvice(state, currentTemp, slope, secondsToThrottle, count);
    }

    public synchronized void clear() {
        head = 0;
        count = 0;
    }

    /**
     * Ordinary least-squares slope (dTemp / dTime) shifted relative to the
     * oldest sample timestamp for floating-point stability.
     */
    private double computeOlsSlope() {
        int start = (head - count + capacity) % capacity;
        double t0 = timestamps[start];

        double sumX = 0.0;
        double sumY = 0.0;
        for (int i = 0; i < count; i++) {
            int idx = (start + i) % capacity;
            sumX += (timestamps[idx] - t0);
            sumY += temps[idx];
        }
        double meanX = sumX / count;
        double meanY = sumY / count;

        double num = 0.0;
        double den = 0.0;
        for (int i = 0; i < count; i++) {
            int idx = (start + i) % capacity;
            double dx = (timestamps[idx] - t0) - meanX;
            double dy = temps[idx] - meanY;
            num += dx * dy;
            den += dx * dx;
        }
        return den <= 1e-12 ? 0.0 : (num / den);
    }
}
