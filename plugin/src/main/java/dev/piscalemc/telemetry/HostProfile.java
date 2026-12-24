package dev.piscalemc.telemetry;

import java.util.Locale;

/**
 * Classifies the host machine so PiScaleMC visibly adapts across a
 * Raspberry Pi 5 16GB, lower-RAM SBCs, repurposed desktop PCs, and Linux servers.
 *
 * <p>Pure Java with no Bukkit dependency so it can be unit-tested directly.</p>
 */
public record HostProfile(
        String id,
        String label,
        String osName,
        String osArch,
        int logicalCores,
        long totalRamMb,
        boolean arm64,
        int recommendedHeapMb,
        String recommendedGc
) {
    public static final String PI5_16GB = "pi5-16gb";
    public static final String SBC_LOW_RAM = "sbc-low-ram";
    public static final String DESKTOP_PC = "desktop-pc";
    public static final String LINUX_SERVER = "linux-server";

    /**
     * Detects the current host profile using JVM properties and optional
     * Linux {@code /proc/meminfo} total RAM.
     */
    public static HostProfile detect(long detectedTotalRamMb) {
        String osName = System.getProperty("os.name", "unknown");
        String osArch = System.getProperty("os.arch", "unknown");
        int cores = Math.max(1, Runtime.getRuntime().availableProcessors());
        long ramMb = detectedTotalRamMb > 0L
                ? detectedTotalRamMb
                : Math.max(1024L, Runtime.getRuntime().maxMemory() / (1024L * 1024L));
        return classify(osName, osArch, cores, ramMb);
    }

    /**
     * Pure deterministic classifier used by runtime detection and unit tests.
     */
    public static HostProfile classify(String osName, String osArch, int logicalCores, long totalRamMb) {
        String safeOs = osName == null ? "unknown" : osName;
        String safeArch = osArch == null ? "unknown" : osArch;
        String osLower = safeOs.toLowerCase(Locale.ROOT);
        String archLower = safeArch.toLowerCase(Locale.ROOT);

        boolean isLinux = osLower.contains("linux");
        boolean isWindowsOrMac = osLower.contains("win") || osLower.contains("mac");
        boolean isArm64 = archLower.contains("aarch64") || archLower.contains("arm64");
        boolean isArm = isArm64 || archLower.contains("arm");
        int cores = Math.max(1, logicalCores);
        long ramMb = Math.max(512L, totalRamMb);

        // Raspberry Pi 5 16GB baseline: Linux ARM64, ~4 cores, ~12-18GB RAM.
        if (isLinux && isArm64 && cores <= 6 && ramMb >= 12_000L && ramMb <= 18_432L) {
            int heapMb = Math.min(10_240, Math.max(6_144, (int) (ramMb * 0.62)));
            return new HostProfile(
                    PI5_16GB,
                    "Raspberry Pi 5 16GB Class (ARM64)",
                    safeOs,
                    safeArch,
                    cores,
                    ramMb,
                    true,
                    heapMb,
                    "g1gc"
            );
        }

        // Low-RAM SBC / ARM board (or very constrained Linux box).
        if ((isArm && ramMb < 12_000L) || (isLinux && ramMb <= 6_144L && cores <= 4)) {
            int heapMb = Math.max(1_024, (int) (ramMb * 0.55));
            return new HostProfile(
                    SBC_LOW_RAM,
                    "Low-RAM SBC / Constrained Node",
                    safeOs,
                    safeArch,
                    cores,
                    ramMb,
                    isArm64,
                    heapMb,
                    "g1gc"
            );
        }

        // Repurposed Windows/macOS desktop or laptop PC.
        if (isWindowsOrMac) {
            int heapMb = Math.max(2_048, (int) (ramMb * 0.60));
            return new HostProfile(
                    DESKTOP_PC,
                    "Desktop / Laptop PC (" + safeOs + ")",
                    safeOs,
                    safeArch,
                    cores,
                    ramMb,
                    isArm64,
                    heapMb,
                    "g1gc"
            );
        }

        // General Linux server / workstation.
        int heapMb = Math.max(2_048, (int) (ramMb * 0.65));
        String gc = (ramMb >= 24_000L && cores >= 8) ? "zgc" : "g1gc";
        return new HostProfile(
                LINUX_SERVER,
                "Linux Server (" + safeArch + ")",
                safeOs,
                safeArch,
                cores,
                ramMb,
                isArm64,
                heapMb,
                gc
        );
    }

    /**
     * Compact single-line summary for {@code /piscalemc status}.
     */
    public String summary() {
        return id + " (" + osArch + ", " + logicalCores + "c, " + (totalRamMb / 1024L)
                + "GB, recHeap=" + recommendedHeapMb + "MB/" + recommendedGc + ")";
    }
}
