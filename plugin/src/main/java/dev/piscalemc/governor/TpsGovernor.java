package dev.piscalemc.governor;

import dev.piscalemc.config.ProfileConfig;
import dev.piscalemc.config.ProfileManager;
import dev.piscalemc.scheduler.PlatformScheduler;
import org.bukkit.Bukkit;
import org.bukkit.Server;
import org.bukkit.World;

import java.lang.reflect.Method;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicReference;
import java.util.logging.Level;
import java.util.logging.Logger;

/**
 * Adaptive TPS/MSPT governor with hysteresis to prevent rapid view/simulation
 * distance flapping on constrained ARM64 CPUs (Raspberry Pi 5 4x Cortex-A76).
 *
 * <p>The core state machine ({@link GovernorEngine}) is pure Java and can be
 * tested independently without a running Minecraft server.</p>
 */
public final class TpsGovernor {

    public enum GovernorState {
        OPTIMAL,
        THROTTLED_LIGHT,
        THROTTLED_HEAVY,
        CRITICAL;

        public int severity() {
            return ordinal();
        }
    }

    public record Decision(
            GovernorState state,
            boolean stateChanged,
            GovernorState previousState,
            int targetViewDistance,
            int targetSimulationDistance,
            double lastTps,
            double lastMspt
    ) {}

    /**
     * Pure, thread-safe hysteresis engine for TPS/MSPT evaluation.
     */
    public static final class GovernorEngine {
        private ProfileConfig profile;
        private GovernorState state = GovernorState.OPTIMAL;
        private int consecutiveDegradeSamples = 0;
        private int consecutiveRecoverSamples = 0;
        private GovernorState pendingDegradeTarget = null;
        private int currentViewDistance;
        private int currentSimulationDistance;
        private double lastTps = 20.0;
        private double lastMspt = 0.0;

        public GovernorEngine(ProfileConfig initialProfile) {
            this.profile = initialProfile;
            this.currentViewDistance = initialProfile.maxViewDistance();
            this.currentSimulationDistance = initialProfile.maxSimulationDistance();
        }

        public synchronized void updateProfile(ProfileConfig newProfile) {
            this.profile = newProfile;
            this.currentViewDistance = computeTargetViewDistance(state, newProfile);
            this.currentSimulationDistance = computeTargetSimulationDistance(state, newProfile);
            this.consecutiveDegradeSamples = 0;
            this.consecutiveRecoverSamples = 0;
            this.pendingDegradeTarget = null;
        }

        /**
         * Evaluates a new TPS/MSPT sample and transitions state only when enough
         * consecutive samples agree (hysteresis).
         */
        public synchronized Decision evaluate(double tps, double mspt) {
            this.lastTps = Math.max(0.0, Math.min(20.0, tps));
            this.lastMspt = Math.max(0.0, mspt);

            GovernorState instant = classifySample(this.lastTps, this.lastMspt, profile);
            GovernorState previous = this.state;
            boolean changed = false;

            if (instant.severity() > state.severity()) {
                // Degrade path: require consecutive degraded samples.
                consecutiveRecoverSamples = 0;
                if (pendingDegradeTarget == null || instant.severity() >= pendingDegradeTarget.severity()) {
                    pendingDegradeTarget = instant;
                }
                consecutiveDegradeSamples++;
                if (consecutiveDegradeSamples >= profile.hysteresisDegradeSamples()) {
                    state = pendingDegradeTarget;
                    pendingDegradeTarget = null;
                    consecutiveDegradeSamples = 0;
                    changed = (state != previous);
                }
            } else if (isHealthyForRecovery(this.lastTps, this.lastMspt, profile)
                    && state != GovernorState.OPTIMAL) {
                // Recover path: step down one severity level at a time after sustained health.
                consecutiveDegradeSamples = 0;
                pendingDegradeTarget = null;
                consecutiveRecoverSamples++;
                if (consecutiveRecoverSamples >= profile.hysteresisRecoverSamples()) {
                    state = stepTowardOptimal(state);
                    consecutiveRecoverSamples = 0;
                    changed = true;
                }
            } else {
                // Inside hysteresis deadband: hold steady to prevent flapping.
                consecutiveDegradeSamples = 0;
                consecutiveRecoverSamples = 0;
                pendingDegradeTarget = null;
            }

            currentViewDistance = computeTargetViewDistance(state, profile);
            currentSimulationDistance = computeTargetSimulationDistance(state, profile);

            return new Decision(
                    state,
                    changed,
                    previous,
                    currentViewDistance,
                    currentSimulationDistance,
                    this.lastTps,
                    this.lastMspt
            );
        }

        public synchronized GovernorState getState() {
            return state;
        }

        public synchronized int getCurrentViewDistance() {
            return currentViewDistance;
        }

        public synchronized int getCurrentSimulationDistance() {
            return currentSimulationDistance;
        }

        public synchronized double getLastTps() {
            return lastTps;
        }

        public synchronized double getLastMspt() {
            return lastMspt;
        }

        private static GovernorState classifySample(double tps, double mspt, ProfileConfig p) {
            if (tps <= p.criticalTps() || mspt >= p.criticalMspt()) {
                return GovernorState.CRITICAL;
            }
            if (tps <= p.heavyThrottleTps() || mspt >= p.heavyThrottleMspt()) {
                return GovernorState.THROTTLED_HEAVY;
            }
            if (tps <= p.lightThrottleTps() || mspt >= p.lightThrottleMspt()) {
                return GovernorState.THROTTLED_LIGHT;
            }
            return GovernorState.OPTIMAL;
        }

        private static boolean isHealthyForRecovery(double tps, double mspt, ProfileConfig p) {
            return tps >= p.recoverTps() && mspt <= p.recoverMspt();
        }

        private static GovernorState stepTowardOptimal(GovernorState current) {
            return switch (current) {
                case CRITICAL -> GovernorState.THROTTLED_HEAVY;
                case THROTTLED_HEAVY -> GovernorState.THROTTLED_LIGHT;
                case THROTTLED_LIGHT, OPTIMAL -> GovernorState.OPTIMAL;
            };
        }

        private static int computeTargetViewDistance(GovernorState state, ProfileConfig p) {
            int min = p.minViewDistance();
            int max = p.maxViewDistance();
            int span = max - min;
            return switch (state) {
                case OPTIMAL -> max;
                case THROTTLED_LIGHT -> Math.max(min, max - Math.max(1, span / 3));
                case THROTTLED_HEAVY -> Math.max(min, min + Math.max(0, span / 3));
                case CRITICAL -> min;
            };
        }

        private static int computeTargetSimulationDistance(GovernorState state, ProfileConfig p) {
            int min = p.minSimulationDistance();
            int max = p.maxSimulationDistance();
            int span = max - min;
            return switch (state) {
                case OPTIMAL -> max;
                case THROTTLED_LIGHT -> Math.max(min, max - Math.max(1, span / 3));
                case THROTTLED_HEAVY -> Math.max(min, min + Math.max(0, span / 3));
                case CRITICAL -> min;
            };
        }
    }

    private final ProfileManager profileManager;
    private final PlatformScheduler scheduler;
    private final Logger logger;
    private final GovernorEngine engine;
    private final AtomicReference<PlatformScheduler.CancellableTask> taskRef =
            new AtomicReference<>(PlatformScheduler.CancellableTask.NOOP);
    private final AtomicBoolean warnedUnsupportedDistanceApi = new AtomicBoolean(false);
    private final AtomicBoolean reflectionLookupDone = new AtomicBoolean(false);
    private volatile Method cachedGetTpsMethod;

    public TpsGovernor(ProfileManager profileManager, PlatformScheduler scheduler, Logger logger) {
        this.profileManager = profileManager;
        this.scheduler = scheduler;
        this.logger = logger;
        this.engine = new GovernorEngine(profileManager.getActiveProfile());
        this.profileManager.addChangeListener(this::onProfileChanged);
    }

    public void start() {
        stop();
        ProfileConfig profile = profileManager.getActiveProfile();
        if (!profile.governorEnabled()) {
            logger.info("TPS Governor is disabled in profile '" + profile.name() + "'.");
            return;
        }
        long intervalTicks = profile.sampleIntervalSeconds() * 20L;
        PlatformScheduler.CancellableTask task = scheduler.runGlobalAtFixedRate(
                this::tick,
                intervalTicks,
                intervalTicks
        );
        taskRef.set(task);
        logger.info("TPS Governor started (" + profile.name() + ", interval="
                + profile.sampleIntervalSeconds() + "s, view=" + profile.minViewDistance()
                + "-" + profile.maxViewDistance() + ", sim=" + profile.minSimulationDistance()
                + "-" + profile.maxSimulationDistance() + ").");
    }

    public void stop() {
        taskRef.getAndSet(PlatformScheduler.CancellableTask.NOOP).cancel();
    }

    private void onProfileChanged(ProfileConfig newProfile) {
        engine.updateProfile(newProfile);
        applyWorldDistances(engine.getCurrentViewDistance(), engine.getCurrentSimulationDistance());
        if (taskRef.get() != PlatformScheduler.CancellableTask.NOOP) {
            start();
        }
    }

    private void tick() {
        double tps = readServerTps();
        double mspt = readServerMspt();
        Decision decision = engine.evaluate(tps, mspt);
        if (decision.stateChanged()) {
            if (logger.isLoggable(Level.INFO)) {
                logger.info(String.format(
                        "Governor state %s -> %s (TPS=%.2f, MSPT=%.2fms, view=%d, sim=%d, profile=%s)",
                        decision.previousState(),
                        decision.state(),
                        decision.lastTps(),
                        decision.lastMspt(),
                        decision.targetViewDistance(),
                        decision.targetSimulationDistance(),
                        profileManager.getActiveProfileName()
                ));
            }
            applyWorldDistances(decision.targetViewDistance(), decision.targetSimulationDistance());
        }
    }

    private void applyWorldDistances(int viewDistance, int simulationDistance) {
        if (warnedUnsupportedDistanceApi.get()) {
            return;
        }
        try {
            for (World world : Bukkit.getWorlds()) {
                world.setViewDistance(viewDistance);
                world.setSimulationDistance(simulationDistance);
            }
        } catch (UnsupportedOperationException ex) {
            if (warnedUnsupportedDistanceApi.compareAndSet(false, true)) {
                logger.info("Dynamic per-world view/simulation distance API is not supported on this "
                        + scheduler.getPlatformName() + " build; continuing telemetry-only governance.");
            }
        } catch (Throwable t) {
            logger.warning("Failed to apply world distance adjustment: " + t.getMessage());
        }
    }

    public GovernorEngine getEngine() {
        return engine;
    }

    public double readServerTps() {
        try {
            Server server = Bukkit.getServer();
            double[] tps = server.getTPS();
            if (tps != null && tps.length > 0 && Double.isFinite(tps[0])) {
                return Math.min(20.0, Math.max(0.0, tps[0]));
            }
        } catch (Throwable ignored) {
            // Fall through to cached reflection lookup on builds with differing APIs.
        }
        try {
            Server server = Bukkit.getServer();
            Method m = cachedGetTpsMethod;
            if (m == null && reflectionLookupDone.compareAndSet(false, true)) {
                m = server.getClass().getMethod("getTPS");
                cachedGetTpsMethod = m;
            }
            if (m != null) {
                Object result = m.invoke(server);
                if (result instanceof double[] arr && arr.length > 0 && Double.isFinite(arr[0])) {
                    return Math.min(20.0, Math.max(0.0, arr[0]));
                }
            }
        } catch (Throwable ignored) {
            // Graceful fallback when running on builds that do not expose global TPS.
        }
        return 20.0;
    }

    public double readServerMspt() {
        try {
            double mspt = Bukkit.getServer().getAverageTickTime();
            return Double.isFinite(mspt) ? Math.max(0.0, mspt) : 0.0;
        } catch (Throwable ignored) {
            return 0.0;
        }
    }
}
