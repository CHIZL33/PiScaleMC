package dev.piscalemc.scheduler;

import io.papermc.paper.threadedregions.scheduler.AsyncScheduler;
import io.papermc.paper.threadedregions.scheduler.GlobalRegionScheduler;
import io.papermc.paper.threadedregions.scheduler.RegionScheduler;
import io.papermc.paper.threadedregions.scheduler.ScheduledTask;
import org.bukkit.Bukkit;
import org.bukkit.Location;
import org.bukkit.entity.Entity;
import org.bukkit.plugin.Plugin;

import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.TimeUnit;
import java.util.function.Consumer;

/**
 * Folia-safe and Paper 1.21.x compatible scheduler abstraction.
 *
 * <p>Uses Paper's modern region/global/async/entity schedulers exclusively so
 * the same JAR runs unchanged on both multi-threaded Folia and single-threaded
 * Paper without ever touching the deprecated {@code BukkitScheduler}.</p>
 *
 * <p>One-shot tasks are not retained in the tracking set after completion to
 * prevent unbounded memory growth on long-running servers.</p>
 */
public final class PlatformScheduler {

    private final Plugin plugin;
    private final boolean folia;
    private final GlobalRegionScheduler globalScheduler;
    private final RegionScheduler regionScheduler;
    private final AsyncScheduler asyncScheduler;
    private final Set<ScheduledTask> repeatingTasks = ConcurrentHashMap.newKeySet();

    public PlatformScheduler(Plugin plugin) {
        this.plugin = plugin;
        this.folia = detectFolia();
        this.globalScheduler = Bukkit.getGlobalRegionScheduler();
        this.regionScheduler = Bukkit.getRegionScheduler();
        this.asyncScheduler = Bukkit.getAsyncScheduler();
    }

    public boolean isFolia() {
        return folia;
    }

    public String getPlatformName() {
        return folia ? "Folia" : "Paper";
    }

    /**
     * Runs a task once on the global region thread (or main thread on Paper).
     */
    public CancellableTask runGlobal(Runnable task) {
        ScheduledTask scheduled = globalScheduler.run(plugin, t -> safeRun(task));
        return wrapOneShot(scheduled);
    }

    /**
     * Runs a repeating task on the global region thread (or main thread on Paper).
     */
    public CancellableTask runGlobalAtFixedRate(Runnable task, long initialDelayTicks, long periodTicks) {
        long delay = Math.max(1L, initialDelayTicks);
        long period = Math.max(1L, periodTicks);
        ScheduledTask scheduled = globalScheduler.runAtFixedRate(
                plugin,
                t -> safeRun(task),
                delay,
                period
        );
        return trackRepeating(scheduled);
    }

    /**
     * Runs a task on the region thread owning {@code location}.
     */
    public CancellableTask runAtLocation(Location location, Runnable task) {
        ScheduledTask scheduled = regionScheduler.run(plugin, location, t -> safeRun(task));
        return wrapOneShot(scheduled);
    }

    /**
     * Runs a task on the thread owning {@code entity}, skipping execution if the entity retired.
     */
    public CancellableTask runForEntity(Entity entity, Consumer<Entity> task) {
        ScheduledTask scheduled = entity.getScheduler().run(
                plugin,
                t -> {
                    if (entity.isValid()) {
                        task.accept(entity);
                    }
                },
                null
        );
        return wrapOneShot(scheduled);
    }

    /**
     * Runs a non-blocking task once on the async scheduler pool.
     */
    public CancellableTask runAsync(Runnable task) {
        ScheduledTask scheduled = asyncScheduler.runNow(plugin, t -> safeRun(task));
        return wrapOneShot(scheduled);
    }

    /**
     * Runs a repeating non-blocking task on the async scheduler pool.
     */
    public CancellableTask runAsyncAtFixedRate(Runnable task, long initialDelay, long period, TimeUnit unit) {
        long safeInitial = Math.max(0L, initialDelay);
        long safePeriod = Math.max(1L, period);
        ScheduledTask scheduled = asyncScheduler.runAtFixedRate(
                plugin,
                t -> safeRun(task),
                safeInitial,
                safePeriod,
                unit
        );
        return trackRepeating(scheduled);
    }

    /**
     * Cancels all tasks scheduled by this wrapper. Called during plugin disable.
     */
    public void cancelAll() {
        for (ScheduledTask task : repeatingTasks) {
            try {
                task.cancel();
            } catch (Throwable ignored) {
                // Task may already have finished or been cancelled.
            }
        }
        repeatingTasks.clear();
        try {
            globalScheduler.cancelTasks(plugin);
            asyncScheduler.cancelTasks(plugin);
        } catch (Throwable ignored) {
            // Safe shutdown guard.
        }
    }

    private CancellableTask wrapOneShot(ScheduledTask task) {
        if (task == null) {
            return CancellableTask.NOOP;
        }
        return () -> {
            try {
                task.cancel();
            } catch (Throwable ignored) {
                // Already completed or cancelled.
            }
        };
    }

    private CancellableTask trackRepeating(ScheduledTask task) {
        if (task == null) {
            return CancellableTask.NOOP;
        }
        repeatingTasks.add(task);
        return () -> {
            repeatingTasks.remove(task);
            try {
                task.cancel();
            } catch (Throwable ignored) {
                // Already cancelled or finished.
            }
        };
    }

    private void safeRun(Runnable task) {
        try {
            task.run();
        } catch (Throwable t) {
            plugin.getLogger().warning("Scheduled task error: " + t.getMessage());
        }
    }

    private static boolean detectFolia() {
        try {
            Class.forName("io.papermc.paper.threadedregions.RegionizedServer");
            return true;
        } catch (ClassNotFoundException ignored) {
            return false;
        }
    }

    @FunctionalInterface
    public interface CancellableTask {
        CancellableTask NOOP = () -> {};

        void cancel();
    }
}
