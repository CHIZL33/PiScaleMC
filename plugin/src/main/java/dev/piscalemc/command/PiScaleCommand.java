package dev.piscalemc.command;

import dev.piscalemc.api.DeltaBridge;
import dev.piscalemc.config.ProfileManager;
import dev.piscalemc.culprit.ChunkCulpritTracker;
import dev.piscalemc.entity.EntityOptimizer;
import dev.piscalemc.governor.TpsGovernor;
import dev.piscalemc.maintenance.IdleMaintenanceScheduler;
import dev.piscalemc.scheduler.PlatformScheduler;
import dev.piscalemc.telemetry.PiTelemetryCollector;
import org.bukkit.command.Command;
import org.bukkit.command.CommandSender;
import org.bukkit.command.TabExecutor;

import java.util.List;
import java.util.Locale;

/**
 * Administrative CLI for PiScaleMC:
 * {@code /piscalemc status|profile <name>|telemetry|gc|reload|flush}.
 */
public final class PiScaleCommand implements TabExecutor {

    private static final List<String> SUBCOMMANDS =
            List.of("status", "top", "profile", "telemetry", "gc", "reload", "flush");

    private final ProfileManager profileManager;
    private final PlatformScheduler scheduler;
    private final TpsGovernor governor;
    private final EntityOptimizer entityOptimizer;
    private final PiTelemetryCollector telemetryCollector;
    private final IdleMaintenanceScheduler idleMaintenance;
    private final DeltaBridge deltaBridge;
    private final ChunkCulpritTracker culpritTracker;
    private final Runnable reloadCallback;

    public PiScaleCommand(
            ProfileManager profileManager,
            PlatformScheduler scheduler,
            TpsGovernor governor,
            EntityOptimizer entityOptimizer,
            PiTelemetryCollector telemetryCollector,
            IdleMaintenanceScheduler idleMaintenance,
            DeltaBridge deltaBridge,
            ChunkCulpritTracker culpritTracker,
            Runnable reloadCallback
    ) {
        this.profileManager = profileManager;
        this.scheduler = scheduler;
        this.governor = governor;
        this.entityOptimizer = entityOptimizer;
        this.telemetryCollector = telemetryCollector;
        this.idleMaintenance = idleMaintenance;
        this.deltaBridge = deltaBridge;
        this.culpritTracker = culpritTracker;
        this.reloadCallback = reloadCallback;
    }

    @Override
    public boolean onCommand(CommandSender sender, Command command, String label, String[] args) {
        if (!sender.hasPermission("piscalemc.admin")) {
            sender.sendMessage("[PiScaleMC] You do not have permission (piscalemc.admin).");
            return true;
        }
        if (args.length == 0) {
            sendStatus(sender);
            return true;
        }

        String sub = args[0].toLowerCase(Locale.ROOT);
        switch (sub) {
            case "status" -> sendStatus(sender);
            case "top" -> sendTopCulprits(sender);
            case "profile" -> handleProfile(sender, args);
            case "telemetry" -> sendTelemetry(sender);
            case "gc" -> handleGc(sender);
            case "reload" -> handleReload(sender);
            case "flush" -> handleFlush(sender);
            default -> sender.sendMessage(
                    "[PiScaleMC] Usage: /" + label + " <status|top|profile <vanilla-faithful|extreme>|telemetry|gc|reload|flush>"
            );
        }
        return true;
    }

    @Override
    public List<String> onTabComplete(CommandSender sender, Command command, String alias, String[] args) {
        if (!sender.hasPermission("piscalemc.admin")) {
            return List.of();
        }
        if (args.length == 1) {
            String prefix = args[0].toLowerCase(Locale.ROOT);
            return SUBCOMMANDS.stream().filter(s -> s.startsWith(prefix)).toList();
        }
        if (args.length == 2 && "profile".equalsIgnoreCase(args[0])) {
            String prefix = args[1].toLowerCase(Locale.ROOT);
            return profileManager.getAvailableProfiles().stream()
                    .filter(p -> p.startsWith(prefix))
                    .toList();
        }
        return List.of();
    }

    private void sendStatus(CommandSender sender) {
        TpsGovernor.GovernorEngine eng = governor.getEngine();
        PiTelemetryCollector.Snapshot snap = telemetryCollector.getLastSnapshot();
        sender.sendMessage("=== PiScaleMC Status ===");
        sender.sendMessage("Platform: " + scheduler.getPlatformName()
                + " | Profile: " + profileManager.getActiveProfileName()
                + " | State: " + eng.getState());
        if (snap.hostProfile() != null) {
            sender.sendMessage("HostProfile: " + snap.hostProfile().summary());
        }
        sender.sendMessage(String.format("TPS: %.2f | MSPT: %.2fms | View: %d | Sim: %d",
                eng.getLastTps(), eng.getLastMspt(),
                eng.getCurrentViewDistance(), eng.getCurrentSimulationDistance()));
        sender.sendMessage("Entities: suppressed=" + entityOptimizer.getSuppressedSpawns()
                + ", itemHints=" + entityOptimizer.getMergedItemHints()
                + ", aiThrottled=" + entityOptimizer.getAiThrottledEntities());
        sender.sendMessage("IdleMaintenance: " + idleMaintenance.isIdleMaintenanceActive()
                + " (chunkyAutoPause=" + idleMaintenance.isChunkyAutoPauseEnabled() + ")"
                + " | " + deltaBridge.getStatusSummary());
    }

    private void sendTopCulprits(CommandSender sender) {
        if (culpritTracker == null || !culpritTracker.isEnabled()) {
            sender.sendMessage("[PiScaleMC] Chunk culprit isolation is disabled in config.yml.");
            return;
        }
        List<ChunkCulpritTracker.ChunkHeat> top = culpritTracker.topCulprits(5);
        if (top.isEmpty()) {
            sender.sendMessage("[PiScaleMC] No hot chunks detected — all regions healthy!");
            return;
        }
        sender.sendMessage("=== PiScaleMC Top Lag Culprits ===");
        for (int i = 0; i < top.size(); i++) {
            sender.sendMessage((i + 1) + ". " + top.get(i).formatPlainEnglish());
        }
    }

    private void handleProfile(CommandSender sender, String[] args) {
        if (args.length < 2) {
            sender.sendMessage("[PiScaleMC] Active profile: " + profileManager.getActiveProfileName()
                    + " (available: " + String.join(", ", profileManager.getAvailableProfiles()) + ")");
            return;
        }
        String target = args[1];
        if (profileManager.switchProfile(target)) {
            sender.sendMessage("[PiScaleMC] Switched active profile to '"
                    + profileManager.getActiveProfileName() + "'.");
        } else {
            sender.sendMessage("[PiScaleMC] Unknown profile '" + target
                    + "'. Available: " + String.join(", ", profileManager.getAvailableProfiles()));
        }
    }

    private void sendTelemetry(CommandSender sender) {
        PiTelemetryCollector.Snapshot s = telemetryCollector.getLastSnapshot();
        sender.sendMessage("=== PiScaleMC Telemetry ===");
        sender.sendMessage("Host: " + s.osName() + " (" + s.osArch() + ") | Temp: "
                + (s.cpuTempCelsius() != null ? String.format("%.1f°C", s.cpuTempCelsius()) : "n/a"));
        sender.sendMessage(String.format("RAM: %d / %d MB (%.1f%%) | JVM: %d / %d MB",
                s.memInfo().usedKb() / 1024L,
                s.memInfo().totalKb() / 1024L,
                s.memInfo().usedPercent(),
                s.jvmUsedMb(),
                s.jvmMaxMb()));
        sender.sendMessage(String.format("LoadAvg: %.2f / %.2f / %.2f | Players: %d | DirtyChunks: %d",
                s.loadAvg().load1m(), s.loadAvg().load5m(), s.loadAvg().load15m(),
                s.onlinePlayers(), s.dirtyChunks()));
        if (s.diskStats() != null) {
            sender.sendMessage(String.format("Disk (%s): read=%.1f MB, write=%.1f MB, ioTime=%d ms",
                    s.diskStats().device(), s.diskStats().readMb(),
                    s.diskStats().writeMb(), s.diskStats().ioTimeMs()));
        }
        if (s.throttleStatus() != null) {
            sender.sendMessage("Pi Throttle: " + s.throttleStatus().rawHex()
                    + " (underVoltNow=" + s.throttleStatus().underVoltageNow()
                    + ", throttledNow=" + s.throttleStatus().throttledNow() + ")");
        }
    }

    private void handleGc(CommandSender sender) {
        sender.sendMessage("[PiScaleMC] Requesting JVM garbage collection hint...");
        scheduler.runAsync(() -> {
            long beforeMb = (Runtime.getRuntime().totalMemory() - Runtime.getRuntime().freeMemory()) / (1024L * 1024L);
            System.gc();
            long afterMb = (Runtime.getRuntime().totalMemory() - Runtime.getRuntime().freeMemory()) / (1024L * 1024L);
            sender.sendMessage("[PiScaleMC] GC hint completed (" + beforeMb + " MB -> " + afterMb + " MB used).");
        });
    }

    private void handleReload(CommandSender sender) {
        reloadCallback.run();
        sender.sendMessage("[PiScaleMC] Configuration reloaded. Active profile: "
                + profileManager.getActiveProfileName());
    }

    private void handleFlush(CommandSender sender) {
        sender.sendMessage("[PiScaleMC] Flushing dirty-chunk manifest and telemetry snapshot...");
        scheduler.runAsync(() -> {
            deltaBridge.flush();
            telemetryCollector.collectAndWrite();
            sender.sendMessage("[PiScaleMC] Flush complete (" + deltaBridge.getStatusSummary() + ").");
        });
    }
}
