package dev.piscalemc;

import dev.piscalemc.api.DeltaBridge;
import dev.piscalemc.command.PiScaleCommand;
import dev.piscalemc.config.ProfileManager;
import dev.piscalemc.entity.EntityOptimizer;
import dev.piscalemc.essentials.EssentialsCommands;
import dev.piscalemc.essentials.HomeStore;
import dev.piscalemc.essentials.ServerPolishListener;
import dev.piscalemc.essentials.TpaManager;
import dev.piscalemc.governor.TpsGovernor;
import dev.piscalemc.hub.HubCommands;
import dev.piscalemc.hub.HubPortalListener;
import dev.piscalemc.hub.LastLocationStore;
import dev.piscalemc.hub.SafeRtpService;
import dev.piscalemc.maintenance.IdleMaintenanceScheduler;
import dev.piscalemc.scheduler.PlatformScheduler;
import dev.piscalemc.telemetry.PiTelemetryCollector;
import org.bukkit.command.PluginCommand;
import org.bukkit.configuration.file.FileConfiguration;
import org.bukkit.plugin.Plugin;
import org.bukkit.plugin.java.JavaPlugin;

import java.lang.reflect.Method;
import java.nio.file.Path;

/**
 * Main entrypoint for PiScaleMC (Paper + Folia 1.21.x).
 *
 * <p>Optionally hooks {@code dev.piscalemc.delta.DeltaTrackerBootstrap} via
 * {@link DeltaBridge} so the core plugin can also compile and run cleanly
 * standalone if the delta module is omitted.</p>
 */
public final class PiScalePlugin extends JavaPlugin {

    private static final String DELTA_BOOTSTRAP_CLASS = "dev.piscalemc.delta.DeltaTrackerBootstrap";

    private ProfileManager profileManager;
    private PlatformScheduler platformScheduler;
    private DeltaBridge deltaBridge = DeltaBridge.noop();
    private TpsGovernor governor;
    private EntityOptimizer entityOptimizer;
    private PiTelemetryCollector telemetryCollector;
    private IdleMaintenanceScheduler idleMaintenance;
    private LastLocationStore lastLocationStore;
    private SafeRtpService rtpService;
    private HubPortalListener hubPortalListener;
    private HomeStore homeStore;
    private TpaManager tpaManager;
    private EssentialsCommands essentialsCommands;
    private ServerPolishListener serverPolishListener;

    @Override
    public void onEnable() {
        saveDefaultConfig();
        FileConfiguration config = getConfig();

        this.platformScheduler = new PlatformScheduler(this);
        this.profileManager = new ProfileManager();
        this.profileManager.loadFromBukkitConfig(config);

        this.deltaBridge = initializeOptionalDeltaModule(config);
        this.governor = new TpsGovernor(profileManager, platformScheduler, getLogger());
        this.entityOptimizer = new EntityOptimizer(profileManager);
        this.idleMaintenance = new IdleMaintenanceScheduler(
                profileManager,
                platformScheduler,
                deltaBridge,
                getLogger(),
                config.getBoolean("idle-maintenance.chunky-auto-pause", false)
        );
        this.telemetryCollector = buildTelemetryCollector(config);

        Path locationsFile = getDataFolder().toPath().resolve(
                config.getString("hub.locations-file", "player-locations.json")
        );
        this.lastLocationStore = new LastLocationStore(locationsFile, getLogger());
        int loadedLocations = this.lastLocationStore.load();
        this.rtpService = new SafeRtpService(
                platformScheduler,
                getLogger(),
                config.getString("hub.survival-world", "world"),
                config.getInt("hub.rtp.min-radius", 150),
                config.getInt("hub.rtp.max-radius", 2500),
                config.getInt("hub.rtp.cooldown-seconds", 60),
                config.getInt("hub.rtp.max-attempts", 12)
        );
        this.hubPortalListener = new HubPortalListener(
                lastLocationStore,
                rtpService,
                getLogger(),
                config.getBoolean("hub.enabled", true),
                config.getString("hub.world", "world_hub"),
                config.getString("hub.survival-world", "world"),
                config.getBoolean("hub.nether-portal-returns", true)
        );

        getServer().getPluginManager().registerEvents(entityOptimizer, this);
        getServer().getPluginManager().registerEvents(idleMaintenance, this);
        getServer().getPluginManager().registerEvents(hubPortalListener, this);

        HubCommands hubCommands = new HubCommands(hubPortalListener, lastLocationStore, rtpService);
        for (String hubCmdName : new String[]{"hub", "back", "rtp"}) {
            PluginCommand hubCmd = getCommand(hubCmdName);
            if (hubCmd != null) {
                hubCmd.setExecutor(hubCommands);
            }
        }

        Path homesFile = getDataFolder().toPath().resolve(
                config.getString("essentials.homes-file", "homes.json")
        );
        this.homeStore = new HomeStore(homesFile, config.getInt("essentials.max-homes", 3), getLogger());
        int loadedHomes = this.homeStore.load();
        this.tpaManager = new TpaManager(config.getInt("essentials.tpa-expire-seconds", 60));
        String serverName = config.getString("essentials.server-name", "play.chez.games");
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
        getServer().getPluginManager().registerEvents(serverPolishListener, this);
        for (String essCmdName : new String[]{"sethome", "home", "delhome", "homes", "tpa", "tpaccept", "tpdeny", "rules", "ping"}) {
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
                    this::reloadPluginConfig
            );
            cmd.setExecutor(handler);
            cmd.setTabCompleter(handler);
        }

        governor.start();
        idleMaintenance.start();
        telemetryCollector.start();
        serverPolishListener.start();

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
        if (homeStore != null) {
            homeStore.setMaxHomes(config.getInt("essentials.max-homes", 3));
        }
        if (tpaManager != null) {
            tpaManager.setExpireSeconds(config.getInt("essentials.tpa-expire-seconds", 60));
        }
        String serverName = config.getString("essentials.server-name", "play.chez.games");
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
