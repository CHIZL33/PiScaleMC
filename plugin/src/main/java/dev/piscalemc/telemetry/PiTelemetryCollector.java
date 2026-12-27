package dev.piscalemc.telemetry;

import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;
import dev.piscalemc.api.DeltaBridge;
import dev.piscalemc.config.ProfileManager;
import dev.piscalemc.entity.EntityOptimizer;
import dev.piscalemc.governor.TpsGovernor;
import dev.piscalemc.scheduler.PlatformScheduler;
import org.bukkit.Bukkit;

import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.lang.management.ManagementFactory;
import java.lang.management.OperatingSystemMXBean;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.nio.file.AtomicMoveNotSupportedException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.time.Instant;
import java.util.Locale;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;
import java.util.logging.Logger;
import java.util.regex.Pattern;

/**
 * Collects Raspberry Pi 5 / Linux system metrics ({@code thermal_zone0},
 * {@code /proc/meminfo}, {@code /proc/loadavg}, {@code /proc/diskstats},
 * optional {@code vcgencmd get_throttled}) with graceful cross-platform
 * fallbacks for Windows/macOS/non-Pi development machines.
 *
 * <p>Writes an atomic rolling snapshot to {@code plugins/PiScaleMC/telemetry.json}
 * and optionally serves a lightweight loopback-bound {@code /metrics} HTTP endpoint.</p>
 */
public final class PiTelemetryCollector {

    public record MemInfo(
            long totalKb,
            long availableKb,
            long freeKb,
            long buffersKb,
            long cachedKb,
            long swapTotalKb,
            long swapFreeKb
    ) {
        public long usedKb() {
            return Math.max(0L, totalKb - availableKb);
        }

        public double usedPercent() {
            return totalKb <= 0 ? 0.0 : (usedKb() * 100.0) / totalKb;
        }
    }

    public record LoadAvg(double load1m, double load5m, double load15m) {}

    public record DiskStats(
            String device,
            long readsCompleted,
            long writesCompleted,
            long sectorsRead,
            long sectorsWritten,
            long ioTimeMs
    ) {
        public double readMb() {
            return (sectorsRead * 512.0) / (1024.0 * 1024.0);
        }

        public double writeMb() {
            return (sectorsWritten * 512.0) / (1024.0 * 1024.0);
        }
    }

    public record ThrottleStatus(
            String rawHex,
            boolean underVoltageNow,
            boolean armFreqCappedNow,
            boolean throttledNow,
            boolean underVoltageOccurred,
            boolean throttledOccurred
    ) {}

    public record Snapshot(
            String timestamp,
            String platform,
            String osName,
            String osArch,
            HostProfile hostProfile,
            String activeProfile,
            String governorState,
            int onlinePlayers,
            double tps,
            double mspt,
            int viewDistance,
            int simulationDistance,
            Double cpuTempCelsius,
            MemInfo memInfo,
            LoadAvg loadAvg,
            DiskStats diskStats,
            ThrottleStatus throttleStatus,
            long jvmUsedMb,
            long jvmMaxMb,
            long jvmTotalMb,
            int dirtyChunks,
            long suppressedSpawns,
            long mergedItemHints
    ) {}

    private static final Path THERMAL_PATH = Path.of("/sys/class/thermal/thermal_zone0/temp");
    private static final Path MEMINFO_PATH = Path.of("/proc/meminfo");
    private static final Path LOADAVG_PATH = Path.of("/proc/loadavg");
    private static final Path DISKSTATS_PATH = Path.of("/proc/diskstats");
    private static final Pattern LINE_SPLIT = Pattern.compile("\\R");
    private static final Pattern WS_SPLIT = Pattern.compile("\\s+");

    private final Path dataFolder;
    private final ProfileManager profileManager;
    private final PlatformScheduler scheduler;
    private final TpsGovernor governor;
    private final EntityOptimizer entityOptimizer;
    private final DeltaBridge deltaBridge;
    private final Logger logger;

    private final boolean enabled;
    private final int intervalSeconds;
    private final Path outputFile;
    private final String diskDeviceFilter;
    private final boolean checkVcgencmd;
    private final boolean httpEnabled;
    private final String httpHost;
    private final int httpPort;

    private final AtomicReference<Snapshot> lastSnapshot = new AtomicReference<>();
    private final AtomicReference<PlatformScheduler.CancellableTask> taskRef =
            new AtomicReference<>(PlatformScheduler.CancellableTask.NOOP);
    private final java.util.concurrent.atomic.AtomicBoolean loggedMode =
            new java.util.concurrent.atomic.AtomicBoolean(false);
    private volatile HostProfile cachedHostProfile;
    private volatile HttpServer httpServer;

    public PiTelemetryCollector(
            Path dataFolder,
            ProfileManager profileManager,
            PlatformScheduler scheduler,
            TpsGovernor governor,
            EntityOptimizer entityOptimizer,
            DeltaBridge deltaBridge,
            Logger logger,
            boolean enabled,
            int intervalSeconds,
            String outputFileName,
            String diskDeviceFilter,
            boolean checkVcgencmd,
            boolean httpEnabled,
            String httpHost,
            int httpPort
    ) {
        this.dataFolder = dataFolder;
        this.profileManager = profileManager;
        this.scheduler = scheduler;
        this.governor = governor;
        this.entityOptimizer = entityOptimizer;
        this.deltaBridge = deltaBridge;
        this.logger = logger;
        this.enabled = enabled;
        this.intervalSeconds = Math.max(2, intervalSeconds);
        this.outputFile = dataFolder.resolve(outputFileName == null || outputFileName.isBlank()
                ? "telemetry.json" : outputFileName);
        this.diskDeviceFilter = diskDeviceFilter == null ? "mmcblk0" : diskDeviceFilter;
        this.checkVcgencmd = checkVcgencmd;
        this.httpEnabled = httpEnabled;
        this.httpHost = (httpHost == null || httpHost.isBlank()) ? "127.0.0.1" : httpHost;
        this.httpPort = httpPort <= 0 ? 9108 : httpPort;
    }

    /**
     * Classifies the telemetry backend mode cleanly for logs without throwing
     * or spamming warnings on non-Pi / non-Linux hosts.
     */
    public static String describeTelemetryMode(String osName, boolean hasThermalFile, boolean hasVcgencmd) {
        String os = osName == null ? "" : osName.toLowerCase(Locale.ROOT);
        if (!os.contains("linux")) {
            return "jvm-fallback (" + (osName == null || osName.isBlank() ? "unknown" : osName) + ")";
        }
        if (hasThermalFile && hasVcgencmd) {
            return "pi5-full (thermal+vcgencmd)";
        }
        if (hasThermalFile) {
            return "linux-generic (thermal_zone0)";
        }
        return "linux-fallback (no thermal sensor)";
    }

    public void start() {
        stop();
        if (!enabled) {
            logger.info("PiTelemetryCollector is disabled.");
            return;
        }
        if (loggedMode.compareAndSet(false, true)) {
            boolean hasThermal = Files.isReadable(THERMAL_PATH);
            boolean hasVcgencmd = checkVcgencmd && Files.isExecutable(Path.of("/usr/bin/vcgencmd"));
            String mode = describeTelemetryMode(System.getProperty("os.name", "unknown"), hasThermal, hasVcgencmd);
            logger.info("Telemetry mode: " + mode + " (interval=" + intervalSeconds + "s).");
        }
        PlatformScheduler.CancellableTask task = scheduler.runAsyncAtFixedRate(
                this::collectAndWrite,
                2L,
                intervalSeconds,
                TimeUnit.SECONDS
        );
        taskRef.set(task);

        if (httpEnabled) {
            startHttpServer();
        }
    }

    public void stop() {
        taskRef.getAndSet(PlatformScheduler.CancellableTask.NOOP).cancel();
        HttpServer server = this.httpServer;
        if (server != null) {
            server.stop(0);
            this.httpServer = null;
        }
    }

    public Snapshot collectAndWrite() {
        Snapshot snapshot = collectSnapshot();
        lastSnapshot.set(snapshot);
        writeAtomicJson(outputFile, toJson(snapshot));
        return snapshot;
    }

    public Snapshot getLastSnapshot() {
        Snapshot current = lastSnapshot.get();
        return current != null ? current : collectSnapshot();
    }

    public Snapshot collectSnapshot() {
        Double cpuTemp = readCpuTempCelsius();
        MemInfo memInfo = readMemInfo();
        LoadAvg loadAvg = readLoadAvg();
        DiskStats diskStats = readDiskStats(diskDeviceFilter);
        ThrottleStatus throttle = checkVcgencmd ? readVcgencmdThrottled() : null;

        Runtime rt = Runtime.getRuntime();
        long jvmTotalMb = rt.totalMemory() / (1024L * 1024L);
        long jvmFreeMb = rt.freeMemory() / (1024L * 1024L);
        long jvmUsedMb = Math.max(0L, jvmTotalMb - jvmFreeMb);
        long jvmMaxMb = rt.maxMemory() / (1024L * 1024L);

        int online = 0;
        try {
            online = Bukkit.getOnlinePlayers().size();
        } catch (Throwable ignored) {
            // Safe fallback if queried outside live server.
        }

        HostProfile hostProfile = this.cachedHostProfile;
        if (hostProfile == null) {
            hostProfile = HostProfile.detect(memInfo.totalKb() / 1024L);
            this.cachedHostProfile = hostProfile;
        }

        return new Snapshot(
                Instant.now().toString(),
                scheduler.getPlatformName(),
                System.getProperty("os.name", "unknown"),
                System.getProperty("os.arch", "unknown"),
                hostProfile,
                profileManager.getActiveProfileName(),
                governor.getEngine().getState().name(),
                online,
                governor.getEngine().getLastTps(),
                governor.getEngine().getLastMspt(),
                governor.getEngine().getCurrentViewDistance(),
                governor.getEngine().getCurrentSimulationDistance(),
                cpuTemp,
                memInfo,
                loadAvg,
                diskStats,
                throttle,
                jvmUsedMb,
                jvmMaxMb,
                jvmTotalMb,
                deltaBridge.getDirtyCount(),
                entityOptimizer.getSuppressedSpawns(),
                entityOptimizer.getMergedItemHints()
        );
    }

    /**
     * Restricts the optional embedded HTTP {@code /metrics} server to loopback
     * addresses only so system telemetry is never accidentally exposed publicly.
     */
    public static String enforceLoopbackHost(String requestedHost) {
        if (requestedHost == null || requestedHost.isBlank()) {
            return "127.0.0.1";
        }
        String h = requestedHost.trim().toLowerCase(Locale.ROOT);
        if ("127.0.0.1".equals(h) || "localhost".equals(h) || "::1".equals(h)) {
            return h;
        }
        return "127.0.0.1";
    }

    private void startHttpServer() {
        String safeHost = enforceLoopbackHost(httpHost);
        if (!safeHost.equalsIgnoreCase(httpHost)) {
            logger.warning("Telemetry HTTP host '" + httpHost
                    + "' is non-loopback; forcing loopback binding to " + safeHost + " for security.");
        }
        try {
            HttpServer server = HttpServer.create(new InetSocketAddress(safeHost, httpPort), 0);
            server.createContext("/metrics", this::handleMetricsRequest);
            server.setExecutor(null);
            server.start();
            this.httpServer = server;
            logger.info("PiScaleMC telemetry endpoint listening on http://" + safeHost + ":" + httpPort + "/metrics");
        } catch (IOException ex) {
            logger.warning("Could not start telemetry HTTP server on " + safeHost + ":" + httpPort + ": " + ex.getMessage());
        }
    }

    private void handleMetricsRequest(HttpExchange exchange) throws IOException {
        if (!"GET".equalsIgnoreCase(exchange.getRequestMethod())) {
            exchange.sendResponseHeaders(405, -1);
            exchange.close();
            return;
        }
        byte[] body = toJson(getLastSnapshot()).getBytes(StandardCharsets.UTF_8);
        exchange.getResponseHeaders().set("Content-Type", "application/json; charset=utf-8");
        exchange.sendResponseHeaders(200, body.length);
        try (OutputStream os = exchange.getResponseBody()) {
            os.write(body);
        }
    }

    private void writeAtomicJson(Path target, String json) {
        try {
            Path parent = target.getParent();
            if (parent != null) {
                Files.createDirectories(parent);
            }
            Path tmp = target.resolveSibling(target.getFileName() + ".tmp");
            Files.writeString(tmp, json, StandardCharsets.UTF_8);
            try {
                Files.move(tmp, target, StandardCopyOption.REPLACE_EXISTING, StandardCopyOption.ATOMIC_MOVE);
            } catch (AtomicMoveNotSupportedException ignored) {
                Files.move(tmp, target, StandardCopyOption.REPLACE_EXISTING);
            }
        } catch (IOException ex) {
            logger.warning("Failed to write telemetry snapshot to " + target + ": " + ex.getMessage());
        }
    }

    // -------------------------------------------------------------------------
    // OS readers (graceful fallback on Windows / non-Pi Linux)
    // -------------------------------------------------------------------------

    private Double readCpuTempCelsius() {
        if (!Files.isReadable(THERMAL_PATH)) {
            return null;
        }
        try {
            return parseThermalMillidegrees(Files.readString(THERMAL_PATH, StandardCharsets.UTF_8));
        } catch (IOException ignored) {
            return null;
        }
    }

    private MemInfo readMemInfo() {
        if (Files.isReadable(MEMINFO_PATH)) {
            try {
                return parseMemInfo(Files.readString(MEMINFO_PATH, StandardCharsets.UTF_8));
            } catch (IOException ignored) {
                // Fall through to JVM fallback.
            }
        }
        Runtime rt = Runtime.getRuntime();
        long totalKb = rt.maxMemory() / 1024L;
        long freeKb = Math.max(0L, (rt.maxMemory() - (rt.totalMemory() - rt.freeMemory())) / 1024L);
        return new MemInfo(totalKb, freeKb, freeKb, 0L, 0L, 0L, 0L);
    }

    private LoadAvg readLoadAvg() {
        if (Files.isReadable(LOADAVG_PATH)) {
            try {
                return parseLoadAvg(Files.readString(LOADAVG_PATH, StandardCharsets.UTF_8));
            } catch (IOException ignored) {
                // Fall through to MXBean fallback.
            }
        }
        OperatingSystemMXBean osBean = ManagementFactory.getOperatingSystemMXBean();
        double sysLoad = osBean != null ? Math.max(0.0, osBean.getSystemLoadAverage()) : 0.0;
        return new LoadAvg(sysLoad, 0.0, 0.0);
    }

    private DiskStats readDiskStats(String deviceFilter) {
        if (!Files.isReadable(DISKSTATS_PATH)) {
            return null;
        }
        try {
            return parseDiskStats(Files.readString(DISKSTATS_PATH, StandardCharsets.UTF_8), deviceFilter);
        } catch (IOException ignored) {
            return null;
        }
    }

    private ThrottleStatus readVcgencmdThrottled() {
        String os = System.getProperty("os.name", "").toLowerCase(Locale.ROOT);
        if (!os.contains("linux")) {
            return null;
        }
        try {
            String bin = resolveVcgencmdBinary();
            Process proc = new ProcessBuilder(bin, "get_throttled")
                    .redirectErrorStream(true)
                    .start();
            if (!proc.waitFor(2, TimeUnit.SECONDS)) {
                proc.destroyForcibly();
                return null;
            }
            try (InputStream in = proc.getInputStream()) {
                String out = new String(in.readAllBytes(), StandardCharsets.UTF_8).trim();
                return parseVcgencmdThrottled(out);
            }
        } catch (Exception ignored) {
            return null;
        }
    }

    // -------------------------------------------------------------------------
    // Pure static parsers (unit-tested directly)
    // -------------------------------------------------------------------------

    public static Double parseThermalMillidegrees(String raw) {
        if (raw == null || raw.isBlank()) {
            return null;
        }
        try {
            double value = Double.parseDouble(raw.trim());
            return value > 1000.0 ? value / 1000.0 : value;
        } catch (NumberFormatException ignored) {
            return null;
        }
    }

    public static MemInfo parseMemInfo(String raw) {
        long total = 0L;
        long available = 0L;
        long free = 0L;
        long buffers = 0L;
        long cached = 0L;
        long swapTotal = 0L;
        long swapFree = 0L;

        if (raw != null) {
            for (String line : LINE_SPLIT.split(raw)) {
                String trimmed = line.trim();
                if (trimmed.isEmpty()) continue;
                int colon = trimmed.indexOf(':');
                if (colon <= 0) continue;
                String key = trimmed.substring(0, colon);
                String rest = trimmed.substring(colon + 1).trim();
                long kb = parseLeadingLong(rest);
                switch (key) {
                    case "MemTotal" -> total = kb;
                    case "MemAvailable" -> available = kb;
                    case "MemFree" -> free = kb;
                    case "Buffers" -> buffers = kb;
                    case "Cached" -> cached = kb;
                    case "SwapTotal" -> swapTotal = kb;
                    case "SwapFree" -> swapFree = kb;
                    default -> {}
                }
            }
        }
        if (available == 0L && free > 0L) {
            available = free + buffers + cached;
        }
        return new MemInfo(total, available, free, buffers, cached, swapTotal, swapFree);
    }

    public static LoadAvg parseLoadAvg(String raw) {
        if (raw == null || raw.isBlank()) {
            return new LoadAvg(0.0, 0.0, 0.0);
        }
        String[] parts = WS_SPLIT.split(raw.trim());
        double l1 = parts.length > 0 ? parseDoubleSafe(parts[0]) : 0.0;
        double l5 = parts.length > 1 ? parseDoubleSafe(parts[1]) : 0.0;
        double l15 = parts.length > 2 ? parseDoubleSafe(parts[2]) : 0.0;
        return new LoadAvg(l1, l5, l15);
    }

    private static String resolveVcgencmdBinary() {
        for (String candidate : new String[]{"/usr/bin/vcgencmd", "/opt/vc/bin/vcgencmd"}) {
            if (Files.isExecutable(Path.of(candidate))) {
                return candidate;
            }
        }
        return "vcgencmd";
    }

    public static DiskStats parseDiskStats(String raw, String deviceFilter) {
        if (raw == null || raw.isBlank()) {
            return null;
        }
        String filter = (deviceFilter == null || deviceFilter.isBlank()) ? "mmcblk0" : deviceFilter.trim();
        DiskStats fallback = null;
        for (String line : LINE_SPLIT.split(raw)) {
            String trimmed = line.trim();
            if (trimmed.isEmpty()) continue;
            String[] parts = WS_SPLIT.split(trimmed);
            // Standard /proc/diskstats format has >= 14 fields; index 2 is device name.
            if (parts.length < 14) continue;
            String dev = parts[2];
            if (dev.equals(filter)) {
                return new DiskStats(
                        dev,
                        parseLongSafe(parts[3]),
                        parseLongSafe(parts[7]),
                        parseLongSafe(parts[5]),
                        parseLongSafe(parts[9]),
                        parseLongSafe(parts[12])
                );
            }
            if (fallback == null && (dev.equals("mmcblk0") || dev.equals("nvme0n1") || dev.equals("sda") || dev.equals("vda"))) {
                fallback = new DiskStats(
                        dev,
                        parseLongSafe(parts[3]),
                        parseLongSafe(parts[7]),
                        parseLongSafe(parts[5]),
                        parseLongSafe(parts[9]),
                        parseLongSafe(parts[12])
                );
            }
        }
        return fallback;
    }

    public static ThrottleStatus parseVcgencmdThrottled(String raw) {
        if (raw == null || raw.isBlank()) {
            return null;
        }
        String value = raw.trim();
        int eq = value.indexOf('=');
        if (eq >= 0) {
            value = value.substring(eq + 1).trim();
        }
        if (value.startsWith("0x") || value.startsWith("0X")) {
            value = value.substring(2);
        }
        try {
            long bits = Long.parseUnsignedLong(value, 16);
            return new ThrottleStatus(
                    "0x" + Long.toHexString(bits),
                    (bits & (1L << 0)) != 0,
                    (bits & (1L << 1)) != 0,
                    (bits & (1L << 2)) != 0,
                    (bits & (1L << 16)) != 0,
                    (bits & (1L << 18)) != 0
            );
        } catch (NumberFormatException ignored) {
            return null;
        }
    }

    public static String toJson(Snapshot s) {
        StringBuilder sb = new StringBuilder(1024);
        sb.append("{\n");
        appendStr(sb, "timestamp", s.timestamp(), true);
        appendStr(sb, "platform", s.platform(), true);
        appendStr(sb, "os_name", s.osName(), true);
        appendStr(sb, "os_arch", s.osArch(), true);
        appendStr(sb, "host_profile", s.hostProfile() != null ? s.hostProfile().id() : "unknown", true);
        appendStr(sb, "host_profile_label", s.hostProfile() != null ? s.hostProfile().label() : "unknown", true);
        appendStr(sb, "active_profile", s.activeProfile(), true);
        appendStr(sb, "governor_state", s.governorState(), true);
        appendNum(sb, "online_players", s.onlinePlayers(), true);
        appendNum(sb, "tps", round2(s.tps()), true);
        appendNum(sb, "mspt", round2(s.mspt()), true);
        appendNum(sb, "view_distance", s.viewDistance(), true);
        appendNum(sb, "simulation_distance", s.simulationDistance(), true);
        if (s.cpuTempCelsius() != null) {
            appendNum(sb, "cpu_temp_c", round2(s.cpuTempCelsius()), true);
        } else {
            sb.append("  \"cpu_temp_c\": null,\n");
        }
        sb.append("  \"memory_kb\": {\n");
        sb.append("    \"total\": ").append(s.memInfo().totalKb()).append(",\n");
        sb.append("    \"available\": ").append(s.memInfo().availableKb()).append(",\n");
        sb.append("    \"used\": ").append(s.memInfo().usedKb()).append(",\n");
        sb.append("    \"used_percent\": ").append(round2(s.memInfo().usedPercent())).append(",\n");
        sb.append("    \"swap_total\": ").append(s.memInfo().swapTotalKb()).append(",\n");
        sb.append("    \"swap_free\": ").append(s.memInfo().swapFreeKb()).append("\n");
        sb.append("  },\n");
        sb.append("  \"load_avg\": {\n");
        sb.append("    \"1m\": ").append(round2(s.loadAvg().load1m())).append(",\n");
        sb.append("    \"5m\": ").append(round2(s.loadAvg().load5m())).append(",\n");
        sb.append("    \"15m\": ").append(round2(s.loadAvg().load15m())).append("\n");
        sb.append("  },\n");
        if (s.diskStats() != null) {
            sb.append("  \"disk\": {\n");
            sb.append("    \"device\": \"").append(escapeJson(s.diskStats().device())).append("\",\n");
            sb.append("    \"reads_completed\": ").append(s.diskStats().readsCompleted()).append(",\n");
            sb.append("    \"writes_completed\": ").append(s.diskStats().writesCompleted()).append(",\n");
            sb.append("    \"read_mb\": ").append(round2(s.diskStats().readMb())).append(",\n");
            sb.append("    \"write_mb\": ").append(round2(s.diskStats().writeMb())).append(",\n");
            sb.append("    \"io_time_ms\": ").append(s.diskStats().ioTimeMs()).append("\n");
            sb.append("  },\n");
        } else {
            sb.append("  \"disk\": null,\n");
        }
        if (s.throttleStatus() != null) {
            sb.append("  \"throttle\": {\n");
            sb.append("    \"raw\": \"").append(escapeJson(s.throttleStatus().rawHex())).append("\",\n");
            sb.append("    \"under_voltage_now\": ").append(s.throttleStatus().underVoltageNow()).append(",\n");
            sb.append("    \"arm_freq_capped_now\": ").append(s.throttleStatus().armFreqCappedNow()).append(",\n");
            sb.append("    \"throttled_now\": ").append(s.throttleStatus().throttledNow()).append(",\n");
            sb.append("    \"under_voltage_occurred\": ").append(s.throttleStatus().underVoltageOccurred()).append(",\n");
            sb.append("    \"throttled_occurred\": ").append(s.throttleStatus().throttledOccurred()).append("\n");
            sb.append("  },\n");
        } else {
            sb.append("  \"throttle\": null,\n");
        }
        sb.append("  \"jvm_mb\": {\n");
        sb.append("    \"used\": ").append(s.jvmUsedMb()).append(",\n");
        sb.append("    \"total\": ").append(s.jvmTotalMb()).append(",\n");
        sb.append("    \"max\": ").append(s.jvmMaxMb()).append("\n");
        sb.append("  },\n");
        appendNum(sb, "dirty_chunks", s.dirtyChunks(), true);
        appendNum(sb, "suppressed_spawns", s.suppressedSpawns(), true);
        appendNum(sb, "merged_item_hints", s.mergedItemHints(), false);
        sb.append("}\n");
        return sb.toString();
    }

    private static void appendStr(StringBuilder sb, String key, String value, boolean comma) {
        sb.append("  \"").append(key).append("\": \"").append(escapeJson(value)).append("\"");
        sb.append(comma ? ",\n" : "\n");
    }

    private static void appendNum(StringBuilder sb, String key, Number value, boolean comma) {
        sb.append("  \"").append(key).append("\": ").append(value);
        sb.append(comma ? ",\n" : "\n");
    }

    private static String escapeJson(String input) {
        if (input == null) return "";
        return input.replace("\\", "\\\\").replace("\"", "\\\"");
    }

    private static double round2(double value) {
        return Math.round(value * 100.0) / 100.0;
    }

    private static long parseLeadingLong(String s) {
        int end = 0;
        while (end < s.length() && Character.isDigit(s.charAt(end))) {
            end++;
        }
        return end == 0 ? 0L : parseLongSafe(s.substring(0, end));
    }

    private static long parseLongSafe(String s) {
        try {
            return Long.parseLong(s.trim());
        } catch (NumberFormatException ignored) {
            return 0L;
        }
    }

    private static double parseDoubleSafe(String s) {
        try {
            return Double.parseDouble(s.trim());
        } catch (NumberFormatException ignored) {
            return 0.0;
        }
    }
}
