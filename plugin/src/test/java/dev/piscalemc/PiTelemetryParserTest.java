package dev.piscalemc;

import dev.piscalemc.telemetry.HostProfile;
import dev.piscalemc.telemetry.PiTelemetryCollector;
import dev.piscalemc.telemetry.PiTelemetryCollector.DiskStats;
import dev.piscalemc.telemetry.PiTelemetryCollector.LoadAvg;
import dev.piscalemc.telemetry.PiTelemetryCollector.MemInfo;
import dev.piscalemc.telemetry.PiTelemetryCollector.Snapshot;
import dev.piscalemc.telemetry.PiTelemetryCollector.ThrottleStatus;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

class PiTelemetryParserTest {

    @Test
    void parsesThermalMillidegrees() {
        assertEquals(54.321, PiTelemetryCollector.parseThermalMillidegrees("54321\n"), 0.001);
        assertEquals(48.5, PiTelemetryCollector.parseThermalMillidegrees("48.5"), 0.001);
        assertNull(PiTelemetryCollector.parseThermalMillidegrees("not-a-number"));
    }

    @Test
    void parsesLinuxMemInfo() {
        String sample = """
                MemTotal:       16384000 kB
                MemFree:         2048000 kB
                MemAvailable:   12288000 kB
                Buffers:          256000 kB
                Cached:          4096000 kB
                SwapTotal:       2097152 kB
                SwapFree:        2097152 kB
                """;
        MemInfo info = PiTelemetryCollector.parseMemInfo(sample);
        assertEquals(16384000L, info.totalKb());
        assertEquals(12288000L, info.availableKb());
        assertEquals(4096000L, info.usedKb());
        assertEquals(25.0, info.usedPercent(), 0.01);
    }

    @Test
    void parsesLoadAvg() {
        LoadAvg load = PiTelemetryCollector.parseLoadAvg("1.42 1.18 0.95 2/312 18421");
        assertEquals(1.42, load.load1m(), 0.001);
        assertEquals(1.18, load.load5m(), 0.001);
        assertEquals(0.95, load.load15m(), 0.001);
    }

    @Test
    void parsesDiskStatsForMmcblk0() {
        String sample = """
                 179       0 mmcblk0 1200 10 20480 500 3400 20 81920 900 0 1400 1400 0 0 0 0 0 0
                 179       1 mmcblk0p1 100 0 2048 50 100 0 2048 60 0 100 110 0 0 0 0 0 0
                """;
        DiskStats stats = PiTelemetryCollector.parseDiskStats(sample, "mmcblk0");
        assertNotNull(stats);
        assertEquals("mmcblk0", stats.device());
        assertEquals(1200L, stats.readsCompleted());
        assertEquals(3400L, stats.writesCompleted());
        assertEquals(10.0, stats.readMb(), 0.01);
        assertEquals(40.0, stats.writeMb(), 0.01);
        assertEquals(1400L, stats.ioTimeMs());

        // Fallback to nvme0n1 when mmcblk0 is absent (e.g. NVMe HAT or USB SSD boot).
        String nvmeSample = " 259       0 nvme0n1 500 5 10240 200 1000 10 20480 400 0 600 600 0 0 0 0 0 0\n";
        DiskStats nvmeStats = PiTelemetryCollector.parseDiskStats(nvmeSample, "mmcblk0");
        assertNotNull(nvmeStats);
        assertEquals("nvme0n1", nvmeStats.device());
        assertEquals(5.0, nvmeStats.readMb(), 0.01);
    }

    @Test
    void parsesVcgencmdThrottledFlags() {
        ThrottleStatus clean = PiTelemetryCollector.parseVcgencmdThrottled("throttled=0x0");
        assertNotNull(clean);
        assertFalse(clean.underVoltageNow());
        assertFalse(clean.throttledNow());
        assertFalse(clean.underVoltageOccurred());

        ThrottleStatus flagged = PiTelemetryCollector.parseVcgencmdThrottled("throttled=0x50005");
        assertNotNull(flagged);
        assertTrue(flagged.underVoltageNow());
        assertTrue(flagged.throttledNow());
        assertTrue(flagged.underVoltageOccurred());
        assertTrue(flagged.throttledOccurred());
    }

    @Test
    void serializesSnapshotToValidJsonStructure() {
        Snapshot snapshot = new Snapshot(
                "2026-12-24T00:00:00Z",
                "Folia",
                "Linux",
                "aarch64",
                HostProfile.classify("Linux", "aarch64", 4, 16_384L),
                "vanilla-faithful",
                "OPTIMAL",
                28,
                19.95,
                21.4,
                8,
                6,
                52.1,
                new MemInfo(16384000L, 12288000L, 2048000L, 256000L, 4096000L, 2097152L, 2097152L),
                new LoadAvg(1.2, 1.0, 0.8),
                new DiskStats("mmcblk0", 100, 200, 2048, 4096, 300),
                new ThrottleStatus("0x0", false, false, false, false, false),
                4096L,
                10240L,
                6144L,
                17,
                42L,
                105L
        );
        String json = PiTelemetryCollector.toJson(snapshot);
        assertTrue(json.contains("\"platform\": \"Folia\""));
        assertTrue(json.contains("\"active_profile\": \"vanilla-faithful\""));
        assertTrue(json.contains("\"dirty_chunks\": 17"));
        assertTrue(json.contains("\"host_profile\": \"pi5-16gb\""));
        assertTrue(json.contains("\"cpu_temp_c\": 52.1"));
    }
}
