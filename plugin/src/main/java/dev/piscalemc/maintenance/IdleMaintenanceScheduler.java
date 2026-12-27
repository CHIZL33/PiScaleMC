package dev.piscalemc.maintenance;

import dev.piscalemc.api.DeltaBridge;
import dev.piscalemc.config.ProfileConfig;
import dev.piscalemc.config.ProfileManager;
import dev.piscalemc.scheduler.PlatformScheduler;
import org.bukkit.Bukkit;
import org.bukkit.event.EventHandler;
import org.bukkit.event.Listener;
import org.bukkit.event.player.PlayerJoinEvent;
import org.bukkit.event.player.PlayerQuitEvent;

import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicLong;
import java.util.concurrent.atomic.AtomicReference;
import java.util.logging.Logger;

/**
 * Detects when the server has 0 online players and runs coalesced background
 * maintenance (delta manifest flush, optional GC hint) after a configurable
 * idle grace period. Immediately pauses when any player joins.
 */
public final class IdleMaintenanceScheduler implements Listener {

    private final ProfileManager profileManager;
    private final PlatformScheduler scheduler;
    private final DeltaBridge deltaBridge;
    private final Logger logger;
    private volatile boolean chunkyAutoPauseEnabled;
    private volatile int safeRestartAfterHours;
    private final long serverStartEpochMs = System.currentTimeMillis();

    private final AtomicBoolean idleActive = new AtomicBoolean(false);
    private final AtomicBoolean restartTriggered = new AtomicBoolean(false);
    private final AtomicLong lastZeroPlayersEpochMs = new AtomicLong(System.currentTimeMillis());
    private final AtomicLong lastPeriodicFlushMs = new AtomicLong(System.currentTimeMillis());
    private final AtomicReference<PlatformScheduler.CancellableTask> taskRef =
            new AtomicReference<>(PlatformScheduler.CancellableTask.NOOP);

    public IdleMaintenanceScheduler(
            ProfileManager profileManager,
            PlatformScheduler scheduler,
            DeltaBridge deltaBridge,
            Logger logger
    ) {
        this(profileManager, scheduler, deltaBridge, logger, false, 0);
    }

    public IdleMaintenanceScheduler(
            ProfileManager profileManager,
            PlatformScheduler scheduler,
            DeltaBridge deltaBridge,
            Logger logger,
            boolean chunkyAutoPauseEnabled
    ) {
        this(profileManager, scheduler, deltaBridge, logger, chunkyAutoPauseEnabled, 0);
    }

    public IdleMaintenanceScheduler(
            ProfileManager profileManager,
            PlatformScheduler scheduler,
            DeltaBridge deltaBridge,
            Logger logger,
            boolean chunkyAutoPauseEnabled,
            int safeRestartAfterHours
    ) {
        this.profileManager = profileManager;
        this.scheduler = scheduler;
        this.deltaBridge = deltaBridge;
        this.logger = logger;
        this.chunkyAutoPauseEnabled = chunkyAutoPauseEnabled;
        this.safeRestartAfterHours = Math.max(0, safeRestartAfterHours);
    }

    public void setChunkyAutoPauseEnabled(boolean enabled) {
        this.chunkyAutoPauseEnabled = enabled;
    }

    public boolean isChunkyAutoPauseEnabled() {
        return chunkyAutoPauseEnabled;
    }

    public void setSafeRestartAfterHours(int hours) {
        this.safeRestartAfterHours = Math.max(0, hours);
    }

    public int getSafeRestartAfterHours() {
        return safeRestartAfterHours;
    }

    /**
     * Pure helper deciding whether an opt-in safe idle restart should trigger.
     *
     * @param uptimeMs       milliseconds since server/plugin started
     * @param onlinePlayers  current online player count
     * @param thresholdHours configured {@code idle-maintenance.safe-restart-after-hours} (0 = disabled)
     */
    public static boolean shouldSafeRestart(long uptimeMs, int onlinePlayers, int thresholdHours) {
        if (thresholdHours <= 0 || onlinePlayers > 0 || uptimeMs < 0L) {
            return false;
        }
        long thresholdMs = thresholdHours * 3_600_000L;
        return uptimeMs >= thresholdMs;
    }

    /**
     * Pure helper deciding which Chunky console command (if any) should be dispatched
     * when idle maintenance transitions state.
     *
     * @param featureEnabled whether {@code idle-maintenance.chunky-auto-pause} is enabled
     * @param chunkyPresent  whether the {@code Chunky} plugin is installed and enabled
     * @param enteringIdle   {@code true} when transitioning to idle, {@code false} when a player joins
     * @return {@code "chunky continue"}, {@code "chunky pause"}, or {@code null} if gated off
     */
    public static String resolveChunkyCommand(boolean featureEnabled, boolean chunkyPresent, boolean enteringIdle) {
        if (!featureEnabled || !chunkyPresent) {
            return null;
        }
        return enteringIdle ? "chunky continue" : "chunky pause";
    }

    public void start() {
        stop();
        PlatformScheduler.CancellableTask task = scheduler.runAsyncAtFixedRate(
                this::evaluateMaintenance,
                15L,
                15L,
                TimeUnit.SECONDS
        );
        taskRef.set(task);
    }

    public void stop() {
        taskRef.getAndSet(PlatformScheduler.CancellableTask.NOOP).cancel();
        if (idleActive.compareAndSet(true, false)) {
            deltaBridge.setIdleMaintenance(false);
        }
    }

    public boolean isIdleMaintenanceActive() {
        return idleActive.get();
    }

    @EventHandler
    public void onPlayerJoin(PlayerJoinEvent event) {
        if (idleActive.compareAndSet(true, false)) {
            deltaBridge.setIdleMaintenance(false);
            dispatchChunkyIfEnabled(false);
            logger.info("Player joined (" + event.getPlayer().getName() + "); pausing idle maintenance.");
        }
        lastZeroPlayersEpochMs.set(0L);
    }

    @EventHandler
    public void onPlayerQuit(PlayerQuitEvent event) {
        // PlayerQuitEvent fires while the quitting player may still appear in getOnlinePlayers().
        int remaining = Math.max(0, Bukkit.getOnlinePlayers().size() - 1);
        if (remaining == 0) {
            lastZeroPlayersEpochMs.compareAndSet(0L, System.currentTimeMillis());
        }
    }

    private void evaluateMaintenance() {
        ProfileConfig profile = profileManager.getActiveProfile();
        long now = System.currentTimeMillis();

        // Coalesced periodic manifest flush (reduces microSD write amplification).
        if (now - lastPeriodicFlushMs.get() >= profile.flushIntervalSeconds() * 1000L) {
            lastPeriodicFlushMs.set(now);
            deltaBridge.flush();
        }

        int online;
        try {
            online = Bukkit.getOnlinePlayers().size();
        } catch (Throwable ignored) {
            return;
        }

        if (online > 0) {
            lastZeroPlayersEpochMs.set(0L);
            if (idleActive.compareAndSet(true, false)) {
                deltaBridge.setIdleMaintenance(false);
                dispatchChunkyIfEnabled(false);
            }
            return;
        }

        long zeroSince = lastZeroPlayersEpochMs.get();
        if (zeroSince == 0L) {
            lastZeroPlayersEpochMs.compareAndSet(0L, now);
            return;
        }

        long idleMillis = now - zeroSince;
        if (idleMillis >= profile.idleDelaySeconds() * 1000L && idleActive.compareAndSet(false, true)) {
            deltaBridge.setIdleMaintenance(true);
            logger.info("Server idle for " + (idleMillis / 1000L)
                    + "s (0 players); running coalesced flush and idle maintenance.");
            deltaBridge.flush();
            dispatchChunkyIfEnabled(true);
            if (profile.aggressiveGcOnIdle()) {
                System.gc();
            }
        }

        if (idleActive.get()
                && shouldSafeRestart(now - serverStartEpochMs, online, safeRestartAfterHours)
                && restartTriggered.compareAndSet(false, true)) {
            logger.info("Safe idle restart triggered (uptime >= " + safeRestartAfterHours
                    + "h, 0 players online); flushing delta and shutting down cleanly for supervisor restart.");
            deltaBridge.flush();
            scheduler.runGlobal(Bukkit::shutdown);
        }
    }

    private void dispatchChunkyIfEnabled(boolean enteringIdle) {
        boolean chunkyPresent = false;
        try {
            chunkyPresent = Bukkit.getPluginManager().isPluginEnabled("Chunky");
        } catch (Throwable ignored) {
            return;
        }
        String command = resolveChunkyCommand(chunkyAutoPauseEnabled, chunkyPresent, enteringIdle);
        if (command == null) {
            return;
        }
        // Dispatch on the global region thread for Folia safety.
        scheduler.runGlobal(() -> {
            try {
                Bukkit.dispatchCommand(Bukkit.getConsoleSender(), command);
                logger.info("Dispatched Chunky idle hook: /" + command);
            } catch (Throwable t) {
                logger.warning("Failed to dispatch '/" + command + "': " + t.getMessage());
            }
        });
    }
}
