package dev.piscalemc.beta;

import dev.piscalemc.beta.ThermalPredictor.ThermalAdvice;
import dev.piscalemc.beta.ThermalPredictor.ThermalState;

/**
 * Pure-Java velocity-adaptive elytra advisor for Folia / Pi 5 servers.
 *
 * <p>Combines a player's horizontal flight speed (blocks/sec) with optional
 * {@link ThermalPredictor.ThermalAdvice} to recommend an effective view
 * distance, forward-cone async chunk prefetching, and gentle firework-boost
 * throttling before microSD random I/O or thermals spike.</p>
 */
public final class ElytraVelocityAdvisor {

    public static final int DEFAULT_MIN_VIEW_DISTANCE = 3;
    public static final double DEFAULT_CRUISE_SPEED_BPS = 18.0;
    public static final double DEFAULT_FAST_SPEED_BPS = 32.0;
    public static final double DEFAULT_SUPERSONIC_SPEED_BPS = 45.0;

    public record VelocityAdvice(
            int effectiveViewDistance,
            boolean prioritizeForwardPrefetch,
            boolean throttleFireworkBoost,
            String reason
    ) {}

    private final int minViewDistance;
    private final double cruiseSpeedBps;
    private final double fastSpeedBps;
    private final double supersonicSpeedBps;

    public ElytraVelocityAdvisor() {
        this(
                DEFAULT_MIN_VIEW_DISTANCE,
                DEFAULT_CRUISE_SPEED_BPS,
                DEFAULT_FAST_SPEED_BPS,
                DEFAULT_SUPERSONIC_SPEED_BPS
        );
    }

    public ElytraVelocityAdvisor(
            int minViewDistance,
            double cruiseSpeedBps,
            double fastSpeedBps,
            double supersonicSpeedBps
    ) {
        this.minViewDistance = Math.max(2, minViewDistance);
        this.cruiseSpeedBps = Math.max(1.0, cruiseSpeedBps);
        this.fastSpeedBps = Math.max(this.cruiseSpeedBps + 1.0, fastSpeedBps);
        this.supersonicSpeedBps = Math.max(this.fastSpeedBps + 1.0, supersonicSpeedBps);
    }

    /**
     * Converts per-tick horizontal velocity components (blocks/tick) to blocks/sec.
     */
    public static double horizontalSpeedBps(double velocityXPerTick, double velocityZPerTick) {
        if (!Double.isFinite(velocityXPerTick) || !Double.isFinite(velocityZPerTick)) {
            return 0.0;
        }
        return Math.hypot(velocityXPerTick, velocityZPerTick) * 20.0;
    }

    /**
     * Evaluates recommended view distance, prefetch, and boost-throttling advice.
     */
    public VelocityAdvice evaluate(
            double horizontalSpeedBps,
            int baseViewDistance,
            ThermalAdvice thermalAdvice
    ) {
        int safeBase = Math.max(minViewDistance, baseViewDistance);
        double speed = Double.isFinite(horizontalSpeedBps) ? Math.max(0.0, horizontalSpeedBps) : 0.0;

        int viewPenalty = 0;
        boolean forwardPrefetch = false;
        boolean throttleBoost = false;
        StringBuilder reason = new StringBuilder(64);

        if (speed >= supersonicSpeedBps) {
            viewPenalty += 2;
            forwardPrefetch = true;
            throttleBoost = true;
            reason.append("supersonic-elytra");
        } else if (speed >= fastSpeedBps) {
            viewPenalty += 1;
            forwardPrefetch = true;
            reason.append("fast-elytra");
        } else if (speed >= cruiseSpeedBps) {
            forwardPrefetch = true;
            reason.append("cruise-elytra");
        } else {
            reason.append("normal-speed");
        }

        if (thermalAdvice != null) {
            ThermalState ts = thermalAdvice.state();
            if (ts == ThermalState.THROTTLING) {
                viewPenalty += 2;
                if (speed >= cruiseSpeedBps) {
                    throttleBoost = true;
                }
                reason.append("+thermal-throttling");
            } else if (ts == ThermalState.PRE_THROTTLE) {
                viewPenalty += 1;
                if (speed >= fastSpeedBps) {
                    throttleBoost = true;
                }
                reason.append("+pre-throttle");
            }
        }

        int effectiveView = Math.max(minViewDistance, safeBase - viewPenalty);
        return new VelocityAdvice(effectiveView, forwardPrefetch, throttleBoost, reason.toString());
    }
}
