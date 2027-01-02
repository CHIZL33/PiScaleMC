package dev.piscalemc;

import dev.piscalemc.api.DeltaBridge;
import dev.piscalemc.command.PiScaleCommand;
import dev.piscalemc.config.ProfileManager;
import dev.piscalemc.culprit.ChunkCulpritTracker;
import dev.piscalemc.entity.EntityOptimizer;
import dev.piscalemc.essentials.EssentialsCommands;
import dev.piscalemc.essentials.HomeStore;
import dev.piscalemc.essentials.ServerPolishListener;
import dev.piscalemc.essentials.TpaManager;
import dev.piscalemc.governor.TpsGovernor;
import dev.piscalemc.hub.HubCommands;
import dev.piscalemc.hub.HubNpcManager;
import dev.piscalemc.hub.HubPortalListener;
import dev.piscalemc.hub.HubProtectionListener;
import dev.piscalemc.hub.LastLocationStore;
import dev.piscalemc.hub.OriginsChatHelper;
import dev.piscalemc.hub.SafeRtpService;
import dev.piscalemc.hub.StarterHubIsland;
import dev.piscalemc.maintenance.IdleMaintenanceScheduler;
import dev.piscalemc.scheduler.PlatformScheduler;
import dev.piscalemc.telemetry.PiTelemetryCollector;
import org.bukkit.command.PluginCommand;
import org.bukkit.configuration.file.FileConfiguration;
import org.bukkit.plugin.Plugin;
import org.bukkit.plugin.java.JavaPlugin;

import java.lang.reflect.Method;
import java.nio.file.Path;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;

/**
 * Main entrypoint for PiScaleMC (Paper + Folia 1.21.x).
 *
 * <p>Optionally hooks {@code dev.piscalemc.delta.DeltaTrackerBootstrap} via
 * {@link DeltaBridge} so the core plugin can also compile and run cleanly
 * standalone if the delta module is omitted.</p>
 */
public final class PiScalePlugin extends JavaPlugin {

    private static final String DELTA_BOOTSTRAP_CLASS = "dev.piscalemc.delta.DeltaTrackerBootstrap";
    private static final List<String> CONFLICTING_ESSENTIALS_PLUGINS = List.of("Essentials", "EssentialsX", "CMI");

    /**
     * Pure helper returning the first enabled conflicting essentials plugin
     * ({@code Essentials}, {@code EssentialsX}, or {@code CMI}), or {@code null}.
     */
    public static String detectConflictingEssentialsPlugin(Set<String> enabledPluginNames) {
        if (enabledPluginNames == null || enabledPluginNames.isEmpty()) {
            return null;
        }
        for (String name : enabledPluginNames) {
            if (name == null) {
                continue;
            }
            String lower = name.trim().toLowerCase(Locale.ROOT);
            for (String conflict : CONFLICTING_ESSENTIALS_PLUGINS) {
                if (lower.equals(conflict.toLowerCase(Locale.ROOT))) {
                    return name;
                }
            }
        }
        return null;
    }

    /**
     * Pure helper deciding which PiScaleMC player commands to register when
     * respecting {@code modules.essentials}, {@code modules.hub}, and any
     * conflicting EssentialsX/CMI plugin.
     */
    public static List<String> resolveCommandsToRegister(
            boolean essentialsModuleEnabled,
            boolean hubModuleEnabled,
            String conflictingPlugin
    ) {
        boolean yieldConflicts = conflictingPlugin != null;
        java.util.ArrayList<String> cmds = new java.util.ArrayList<>();
        if (hubModuleEnabled) {
            cmds.add("hub");
            cmds.add("tutorial");
            if (!yieldConflicts) {
                cmds.add("back");
                cmds.add("rtp");
            }
        }
        if (essentialsModuleEnabled && !yieldConflicts) {
            cmds.addAll(List.of("sethome", "home", "delhome", "homes", "tpa", "tpaccept", "tpdeny", "rules", "ping"));
        }
        return cmds;
    }

    /**
     * Guard ensuring {@code dev.piscalemc.beta.*} stays strictly disabled
     * unless {@code modules.beta_experiments: true} is explicitly configured.
     */
    public static boolean isBetaExperimentsAllowed(boolean configuredFlag) {
        return configuredFlag;
    }

    private boolean tpsGovernorEnabled;
    private boolean entityOptimizerEnabled;
    private boolean chunkCulpritIsolationEnabled;
    private boolean idleMaintenanceEnabled;
    private boolean deltaTrackerEnabled;
    private boolean essentialsEnabled;
    private boolean hubEnabled;
    private boolean betaExperimentsEnabled;

    private ProfileManager profileManager;
    private PlatformScheduler platformScheduler;
    private DeltaBridge deltaBridge = DeltaBridge.noop();
    private TpsGovernor governor;
    private ChunkCulpritTracker culpritTracker;
    private EntityOptimizer entityOptimizer;
    private PiTelemetryCollector telemetryCollector;
    private IdleMaintenanceScheduler idleMaintenance;
    private LastLocationStore lastLocationStore;
    private SafeRtpService rtpService;
    private HubPortalListener hubPortalListener;
    private HubProtectionListener hubProtectionListener;
    private HubNpcManager hubNpcManager;
    private HubCommands hubCommands;
    private HomeStore homeStore;
    private TpaManager tpaManager;
    private EssentialsCommands essentialsCommands;
    private ServerPolishListener serverPolishListener;

    @Override
    public void onEnable() {
        saveDefaultConfig();
        FileConfiguration config = getConfig();

        this.tpsGovernorEnabled = config.getBoolean("modules.tps_governor", true);
        this.entityOptimizerEnabled = config.getBoolean("modules.entity_optimizer", true);
        this.chunkCulpritIsolationEnabled = config.getBoolean("modules.chunk_culprit_isolation", true);
        this.idleMaintenanceEnabled = config.getBoolean("modules.idle_maintenance", true);
        this.deltaTrackerEnabled = config.getBoolean("modules.delta_tracker", true);
        this.essentialsEnabled = config.getBoolean("modules.essentials", true);
        this.hubEnabled = config.getBoolean("modules.hub", true);
        this.betaExperimentsEnabled = isBetaExperimentsAllowed(config.getBoolean("modules.beta_experiments", false));

        if (this.betaExperimentsEnabled) {
            getLogger().info("Experimental beta module flag (modules.beta_experiments) is ENABLED.");
        }

        Set<String> enabledPlugins = new LinkedHashSet<>();
        for (Plugin p : getServer().getPluginManager().getPlugins()) {
            if (p != null && p.isEnabled()) {
                enabledPlugins.add(p.getName());
            }
        }
        String conflict = detectConflictingEssentialsPlugin(enabledPlugins);
        if (conflict != null) {
            getLogger().warning("Detected " + conflict
                    + " — yielding /home, /tpa, /rtp, and /back commands to avoid collisions.");
        }
        List<String> registerCmds = resolveCommandsToRegister(this.essentialsEnabled, this.hubEnabled, conflict);

        this.platformScheduler = new PlatformScheduler(this);
        this.profileManager = new ProfileManager();
        this.profileManager.loadFromBukkitConfig(config);

        this.deltaBridge = this.deltaTrackerEnabled
                ? initializeOptionalDeltaModule(config)
                : DeltaBridge.noop();
        if (!this.deltaTrackerEnabled) {
            getLogger().info("Module 'delta_tracker' disabled by config.");
        }

        this.governor = new TpsGovernor(profileManager, platformScheduler, getLogger());
        this.culpritTracker = new ChunkCulpritTracker(
                this.chunkCulpritIsolationEnabled,
                config.getInt("culprit.hot-entity-threshold", ChunkCulpritTracker.DEFAULT_HOT_ENTITY_THRESHOLD),
                config.getInt("culprit.villager-weight", ChunkCulpritTracker.DEFAULT_VILLAGER_WEIGHT)
        );
        this.entityOptimizer = new EntityOptimizer(profileManager, culpritTracker);
        this.idleMaintenance = new IdleMaintenanceScheduler(
                profileManager,
                platformScheduler,
                deltaBridge,
                getLogger(),
                config.getBoolean("idle-maintenance.chunky-auto-pause", false),
                config.getInt("idle-maintenance.safe-restart-after-hours", 0)
        );
        this.telemetryCollector = buildTelemetryCollector(config);

        Path locationsFile = getDataFolder().toPath().resolve(
                config.getString("hub.locations-file", "player-locations.json")
        );
        this.lastLocationStore = new LastLocationStore(locationsFile, getLogger());
        int loadedLocations = this.hubEnabled ? this.lastLocationStore.load() : 0;
        this.rtpService = new SafeRtpService(
                platformScheduler,
                getLogger(),
                config.getString("hub.survival-world", "world"),
                config.getInt("hub.rtp.min-radius", 150),
                config.getInt("hub.rtp.max-radius", 2500),
                config.getInt("hub.rtp.cooldown-seconds", 60),
                config.getInt("hub.rtp.max-attempts", 12)
        );
        String serverName = config.getString("essentials.server-name", "play.example.com");
        boolean hubRuntimeEnabled = this.hubEnabled && config.getBoolean("hub.enabled", true);
        String hubWorldName = config.getString("hub.world", "world_hub");
        boolean hubAutoCreate = config.getBoolean("hub.auto-create-island", true);
        boolean hubProtect = config.getBoolean("hub.protect-hub", true);
        String hubSpawnMode = config.getString("hub.spawn-on-join", "always");
        boolean hubTutorialEnabled = config.getBoolean("hub.tutorial-enabled", true);
        double hubVoidRescueY = config.getDouble("hub.void-rescue-y", HubProtectionListener.DEFAULT_VOID_RESCUE_Y);
        this.hubPortalListener = new HubPortalListener(
                lastLocationStore,
                rtpService,
                getLogger(),
                hubRuntimeEnabled,
                hubWorldName,
                config.getString("hub.survival-world", "world"),
                config.getBoolean("hub.nether-portal-returns", true)
        );
        this.hubProtectionListener = new HubProtectionListener(
                hubPortalListener,
                hubRuntimeEnabled,
                hubProtect,
                hubWorldName,
                hubSpawnMode,
                serverName,
                hubTutorialEnabled,
                hubVoidRescueY
        );
        if (hubRuntimeEnabled) {
            org.bukkit.World hubWorld = StarterHubIsland.ensureHubWorld(
                    hubWorldName,
                    serverName,
                    getDataFolder().toPath(),
                    hubAutoCreate,
                    platformScheduler.isFolia(),
                    getLogger()
            );
            if (hubWorld != null && !platformScheduler.isFolia() && config.getBoolean("hub.spawn-override.enabled", false)) {
                double sx = config.getDouble("hub.spawn-override.x", 0.5);
                double sy = config.getDouble("hub.spawn-override.y", 36.0);
                double sz = config.getDouble("hub.spawn-override.z", 0.5);
                float syaw = (float) config.getDouble("hub.spawn-override.yaw", 180.0);
                float spitch = (float) config.getDouble("hub.spawn-override.pitch", 0.0);
                hubWorld.setSpawnLocation(new org.bukkit.Location(hubWorld, sx, sy, sz, syaw, spitch));
                getLogger().info("Applied hub.spawn-override at (" + sx + ", " + sy + ", " + sz + ").");
            }
        }
        this.hubNpcManager = new HubNpcManager(getLogger());
        if (hubRuntimeEnabled) {
            this.hubNpcManager.loadAndSpawn(
                    true,
                    hubWorldName,
                    config.getConfigurationSection("hub.npcs"),
                    platformScheduler.isFolia()
            );
        }

        if (this.entityOptimizerEnabled) {
            getServer().getPluginManager().registerEvents(entityOptimizer, this);
        } else {
            getLogger().info("Module 'entity_optimizer' disabled by config.");
        }
        if (this.idleMaintenanceEnabled) {
            getServer().getPluginManager().registerEvents(idleMaintenance, this);
        } else {
            getLogger().info("Module 'idle_maintenance' disabled by config.");
        }
        if (this.hubEnabled) {
            getServer().getPluginManager().registerEvents(hubPortalListener, this);
            getServer().getPluginManager().registerEvents(hubProtectionListener, this);
            getServer().getPluginManager().registerEvents(hubNpcManager, this);
        } else {
            getLogger().info("Module 'hub' disabled by config.");
        }

        this.hubCommands = new HubCommands(hubPortalListener, lastLocationStore, rtpService, serverName);
        for (String hubCmdName : new String[]{"hub", "back", "rtp", "tutorial"}) {
            if (!registerCmds.contains(hubCmdName)) {
                continue;
            }
            PluginCommand hubCmd = getCommand(hubCmdName);
            if (hubCmd != null) {
                hubCmd.setExecutor(hubCommands);
            }
        }
        OriginsChatHelper originsChat = new OriginsChatHelper();
        for (String oCmdName : new String[]{"origins", "pickorigin"}) {
            PluginCommand oCmd = getCommand(oCmdName);
            if (oCmd != null) {
                oCmd.setExecutor(originsChat);
                oCmd.setTabCompleter(originsChat);
            }
        }

        Path homesFile = getDataFolder().toPath().resolve(
                config.getString("essentials.homes-file", "homes.json")
        );
        this.homeStore = new HomeStore(homesFile, config.getInt("essentials.max-homes", 3), getLogger());
        int loadedHomes = (this.essentialsEnabled && conflict == null) ? this.homeStore.load() : 0;
        this.tpaManager = new TpaManager(config.getInt("essentials.tpa-expire-seconds", 60));
        this.essentialsCommands = new EssentialsCommands(
                homeStore,
                tpaManager,
                platformScheduler,
                serverName,
                config.getStringList("essentials.rules")
        );
        this.serverPolishListener = new ServerPolishListener(
                platformScheduler,
                governor,
                tpaManager,
                serverName,
                config.getBoolean("essentials.styled-join-quit", true),
                config.getBoolean("essentials.tablist-enabled", true)
        );
        if (this.essentialsEnabled) {
            getServer().getPluginManager().registerEvents(serverPolishListener, this);
        } else {
            getLogger().info("Module 'essentials' disabled by config.");
        }
        for (String essCmdName : new String[]{"sethome", "home", "delhome", "homes", "tpa", "tpaccept", "tpdeny", "rules", "ping"}) {
            if (!registerCmds.contains(essCmdName)) {
                continue;
            }
            PluginCommand essCmd = getCommand(essCmdName);
            if (essCmd != null) {
                essCmd.setExecutor(essentialsCommands);
            }
        }

        PluginCommand cmd = getCommand("piscalemc");
        if (cmd != null) {
            PiScaleCommand handler = new PiScaleCommand(
                    profileManager,
                    platformScheduler,
                    governor,
                    entityOptimizer,
                    telemetryCollector,
                    idleMaintenance,
                    deltaBridge,
                    culpritTracker,
                    this::reloadPluginConfig
            );
            cmd.setExecutor(handler);
            cmd.setTabCompleter(handler);
        }

        if (this.tpsGovernorEnabled) {
            governor.start();
        } else {
            getLogger().info("Module 'tps_governor' disabled by config.");
        }
        if (this.idleMaintenanceEnabled) {
            idleMaintenance.start();
        }
        telemetryCollector.start();
        if (this.essentialsEnabled) {
            serverPolishListener.start();
        }

        getLogger().info("PiScaleMC enabled on " + platformScheduler.getPlatformName()
                + " | active-profile=" + profileManager.getActiveProfileName()
                + " | hub=" + (hubPortalListener.isEnabled() ? hubPortalListener.getHubWorldName() : "disabled")
                + " (savedLocs=" + loadedLocations + ", homes=" + loadedHomes + ")"
                + " | " + deltaBridge.getStatusSummary());
    }

    @Override
    public void onDisable() {
        if (governor != null) {
            governor.stop();
        }
        if (idleMaintenance != null) {
            idleMaintenance.stop();
        }
        if (telemetryCollector != null) {
            try {
                telemetryCollector.collectAndWrite();
            } catch (Throwable ignored) {
                // Best-effort final snapshot.
            }
            telemetryCollector.stop();
        }
        if (deltaBridge != null) {
            try {
                deltaBridge.flush();
            } catch (Throwable t) {
                getLogger().warning("Failed to flush delta tracker on shutdown: " + t.getMessage());
            }
        }
        if (serverPolishListener != null) {
            serverPolishListener.stop();
        }
        if (lastLocationStore != null) {
            lastLocationStore.saveIfDirty();
        }
        if (homeStore != null) {
            homeStore.saveIfDirty();
        }
        if (platformScheduler != null) {
            platformScheduler.cancelAll();
        }
        getLogger().info("PiScaleMC disabled cleanly.");
    }

    private void reloadPluginConfig() {
        reloadConfig();
        FileConfiguration config = getConfig();
        profileManager.loadFromBukkitConfig(config);
        if (idleMaintenance != null) {
            idleMaintenance.setChunkyAutoPauseEnabled(
                    config.getBoolean("idle-maintenance.chunky-auto-pause", false)
            );
            idleMaintenance.setSafeRestartAfterHours(
                    config.getInt("idle-maintenance.safe-restart-after-hours", 0)
            );
        }
        if (culpritTracker != null) {
            culpritTracker.updateSettings(
                    config.getBoolean("modules.chunk_culprit_isolation", true),
                    config.getInt("culprit.hot-entity-threshold", ChunkCulpritTracker.DEFAULT_HOT_ENTITY_THRESHOLD),
                    config.getInt("culprit.villager-weight", ChunkCulpritTracker.DEFAULT_VILLAGER_WEIGHT)
            );
        }
        if (governor != null) {
            governor.start();
        }
        if (telemetryCollector != null) {
            telemetryCollector.stop();
            telemetryCollector = buildTelemetryCollector(config);
            telemetryCollector.start();
        }
        if (rtpService != null) {
            rtpService.updateSettings(
                    config.getString("hub.survival-world", "world"),
                    config.getInt("hub.rtp.min-radius", 150),
                    config.getInt("hub.rtp.max-radius", 2500),
                    config.getInt("hub.rtp.cooldown-seconds", 60),
                    config.getInt("hub.rtp.max-attempts", 12)
            );
        }
        if (hubPortalListener != null) {
            hubPortalListener.updateSettings(
                    config.getBoolean("hub.enabled", true),
                    config.getString("hub.world", "world_hub"),
                    config.getString("hub.survival-world", "world"),
                    config.getBoolean("hub.nether-portal-returns", true)
            );
        }
        String serverName = config.getString("essentials.server-name", "play.example.com");
        if (hubProtectionListener != null) {
            hubProtectionListener.updateSettings(
                    config.getBoolean("hub.enabled", true),
                    config.getBoolean("hub.protect-hub", true),
                    config.getString("hub.world", "world_hub"),
                    config.getString("hub.spawn-on-join", "always"),
                    serverName,
                    config.getBoolean("hub.tutorial-enabled", true),
                    config.getDouble("hub.void-rescue-y", HubProtectionListener.DEFAULT_VOID_RESCUE_Y)
            );
        }
        if (hubCommands != null) {
            hubCommands.setServerName(serverName);
        }
        if (hubNpcManager != null) {
            hubNpcManager.loadAndSpawn(
                    config.getBoolean("hub.enabled", true),
                    config.getString("hub.world", "world_hub"),
                    config.getConfigurationSection("hub.npcs"),
                    platformScheduler.isFolia()
            );
        }
        if (homeStore != null) {
            homeStore.setMaxHomes(config.getInt("essentials.max-homes", 3));
        }
        if (tpaManager != null) {
            tpaManager.setExpireSeconds(config.getInt("essentials.tpa-expire-seconds", 60));
        }
        if (essentialsCommands != null) {
            essentialsCommands.updateSettings(serverName, config.getStringList("essentials.rules"));
        }
        if (serverPolishListener != null) {
            serverPolishListener.updateSettings(
                    serverName,
                    config.getBoolean("essentials.styled-join-quit", true),
                    config.getBoolean("essentials.tablist-enabled", true)
            );
            serverPolishListener.start();
        }
    }

    private PiTelemetryCollector buildTelemetryCollector(FileConfiguration config) {
        return new PiTelemetryCollector(
                getDataFolder().toPath(),
                profileManager,
                platformScheduler,
                governor,
                entityOptimizer,
                deltaBridge,
                getLogger(),
                config.getBoolean("telemetry.enabled", true),
                config.getInt("telemetry.sample-interval-seconds", 10),
                config.getString("telemetry.output-file", "telemetry.json"),
                config.getString("telemetry.disk-device-filter", "mmcblk0"),
                config.getBoolean("telemetry.check-vcgencmd", true),
                config.getBoolean("telemetry.http-metrics.enabled", false),
                config.getString("telemetry.http-metrics.host", "127.0.0.1"),
                config.getInt("telemetry.http-metrics.port", 9108)
        );
    }

    /**
     * Soft-loads the optional {@code dev.piscalemc.delta.DeltaTrackerBootstrap}.
     * Falls back to {@link DeltaBridge#noop()} if absent or disabled.
     */
    private DeltaBridge initializeOptionalDeltaModule(FileConfiguration config) {
        if (!config.getBoolean("delta.enabled", true)) {
            getLogger().info("Delta chunk tracking disabled by config.");
            return DeltaBridge.noop();
        }
        String manifestDirName = config.getString("delta.manifest-dir", "delta-manifests");
        Path manifestDir = getDataFolder().toPath().resolve(manifestDirName);
        try {
            Class<?> bootstrapClass = Class.forName(DELTA_BOOTSTRAP_CLASS);
            Object instance = null;

            // Primary factory exposed by dev.piscalemc.delta.DeltaTrackerBootstrap:
            //   static DeltaTrackerBootstrap start(Plugin, Path manifestDir)
            try {
                Method start = bootstrapClass.getMethod("start", Plugin.class, Path.class);
                instance = start.invoke(null, this, manifestDir);
            } catch (NoSuchMethodException ignored) {
                try {
                    Method install = bootstrapClass.getMethod("install", JavaPlugin.class, Path.class);
                    instance = install.invoke(null, this, manifestDir);
                } catch (NoSuchMethodException ignored2) {
                    instance = bootstrapClass.getDeclaredConstructor().newInstance();
                }
            }

            if (instance instanceof DeltaBridge bridge) {
                getLogger().info("Hooked delta chunk tracker (" + DELTA_BOOTSTRAP_CLASS + ").");
                return bridge;
            }
            if (instance != null) {
                getLogger().info("Loaded " + DELTA_BOOTSTRAP_CLASS + " via reflective DeltaBridge adapter.");
                return new ReflectiveDeltaBridge(instance);
            }
        } catch (ClassNotFoundException ignored) {
            getLogger().info("Delta module not present on classpath; running in standalone mode.");
        } catch (Throwable t) {
            getLogger().warning("Failed to initialize delta module (" + t.getMessage() + "); using no-op bridge.");
        }
        return DeltaBridge.noop();
    }

    private static final class ReflectiveDeltaBridge implements DeltaBridge {
        private final Object target;
        private final Method markDirtyMethod;
        private final Method getDirtyCountMethod;
        private final Method flushMethod;
        private final Method setIdleMethod;

        ReflectiveDeltaBridge(Object target) {
            this.target = target;
            this.markDirtyMethod = findMethod(target.getClass(), "markDirty",
                    String.class, int.class, int.class, String.class);
            this.getDirtyCountMethod = findMethod(target.getClass(), "getDirtyCount");
            this.flushMethod = findMethod(target.getClass(), "flush");
            this.setIdleMethod = findMethod(target.getClass(), "setIdleMaintenance", boolean.class);
        }

        private static Method findMethod(Class<?> type, String name, Class<?>... params) {
            try {
                return type.getMethod(name, params);
            } catch (NoSuchMethodException ignored) {
                return null;
            }
        }

        @Override
        public void markDirty(String worldName, int chunkX, int chunkZ, String reason) {
            if (markDirtyMethod != null) {
                try {
                    markDirtyMethod.invoke(target, worldName, chunkX, chunkZ, reason);
                } catch (Throwable ignored) {
                    // Never crash tick thread on optional module error.
                }
            }
        }

        @Override
        public int getDirtyCount() {
            if (getDirtyCountMethod != null) {
                try {
                    Object val = getDirtyCountMethod.invoke(target);
                    if (val instanceof Number n) {
                        return n.intValue();
                    }
                } catch (Throwable ignored) {
                    return 0;
                }
            }
            return 0;
        }

        @Override
        public void flush() {
            if (flushMethod != null) {
                try {
                    flushMethod.invoke(target);
                } catch (Throwable ignored) {
                    // Best effort.
                }
            }
        }

        @Override
        public void setIdleMaintenance(boolean idle) {
            if (setIdleMethod != null) {
                try {
                    setIdleMethod.invoke(target, idle);
                } catch (Throwable ignored) {
                    // Best effort.
                }
            }
        }
    }
}
