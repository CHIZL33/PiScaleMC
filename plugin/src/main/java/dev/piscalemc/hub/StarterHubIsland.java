package dev.piscalemc.hub;

import net.kyori.adventure.text.Component;
import net.kyori.adventure.text.format.NamedTextColor;
import net.kyori.adventure.text.format.TextDecoration;
import org.bukkit.Axis;
import org.bukkit.Bukkit;
import org.bukkit.Difficulty;
import org.bukkit.GameRule;
import org.bukkit.Location;
import org.bukkit.Material;
import org.bukkit.World;
import org.bukkit.WorldCreator;
import org.bukkit.block.Block;
import org.bukkit.block.BlockFace;
import org.bukkit.block.Sign;
import org.bukkit.block.data.Orientable;
import org.bukkit.block.data.Rotatable;
import org.bukkit.block.data.type.Stairs;
import org.bukkit.block.sign.Side;
import org.bukkit.block.sign.SignSide;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.logging.Logger;

/**
 * Builds a clean, zero-dependency floating starter hub island inside a void world
 * with a Survival Return Portal, cozy campfire lounge, trees, lanterns, glowing
 * info signs, and a mini sky-parkour course leading to a trophy bell island.
 */
public final class StarterHubIsland {

    public static final int BASE_Y = 100;
    public static final int ISLAND_RADIUS = 17;
    public static final String MARKER_FILENAME = "hub-island-built.marker";

    private StarterHubIsland() {
    }

    /**
     * Pure static guard deciding whether the hub world should be loaded/created on Paper.
     * Loads existing downloaded hub worlds (with {@code level.dat}) even when procedural
     * island auto-creation is disabled.
     */
    public static boolean shouldLoadHubWorld(
            boolean hubEnabled,
            boolean autoCreate,
            boolean existingWorldHasLevelDat,
            boolean isFolia
    ) {
        return hubEnabled && !isFolia && (autoCreate || existingWorldHasLevelDat);
    }

    /**
     * Pure static guard deciding whether the starter hub island should be constructed.
     */
    public static boolean shouldBuildIsland(
            boolean hubEnabled,
            boolean autoCreate,
            boolean isFolia,
            boolean markerExists,
            boolean centerAlreadySolid
    ) {
        return hubEnabled && autoCreate && !isFolia && !markerExists && !centerAlreadySolid;
    }

    /**
     * Pure static underside depth calculator for an organic tapered floating island.
     */
    public static int islandSurfaceDepth(int dx, int dz, int radius) {
        if (radius <= 0) {
            return 0;
        }
        double dist = Math.hypot(dx, dz);
        double maxR = radius + 0.35;
        if (dist > maxR) {
            return 0;
        }
        double t = 1.0 - (dist / maxR);
        // Smooth organic taper from deep stone spike at center to thin rim
        int ripple = ((Math.abs(dx * 7 + dz * 13) % 3) == 0 && t < 0.75) ? 1 : 0;
        int depth = (int) Math.round(1.0 + Math.pow(t, 1.35) * 11.0) + ripple;
        return Math.max(1, Math.min(13, depth));
    }

    /**
     * Ensures the void hub world exists, configures safe hub gamerules, and builds
     * the floating starter island once on Paper servers.
     */
    public static World ensureHubWorld(
            String hubWorldName,
            String serverName,
            Path dataFolder,
            boolean autoCreate,
            boolean isFolia,
            Logger logger
    ) {
        String worldName = (hubWorldName == null || hubWorldName.isBlank()) ? "world_hub" : hubWorldName.trim();
        if (isFolia) {
            World existing = Bukkit.getWorld(worldName);
            if (existing == null) {
                logger.info("Folia detected: skipping runtime world creation for '" + worldName + "'.");
            }
            return existing;
        }

        World world = Bukkit.getWorld(worldName);
        Path worldDir = Bukkit.getWorldContainer().toPath().resolve(worldName);
        boolean hasExistingWorld = Files.isRegularFile(worldDir.resolve("level.dat"));
        if (world == null) {
            if (!shouldLoadHubWorld(true, autoCreate, hasExistingWorld, false)) {
                return null;
            }
            world = new WorldCreator(worldName)
                    .environment(World.Environment.NORMAL)
                    .generator(new VoidChunkGenerator())
                    .generateStructures(false)
                    .createWorld();
        }
        if (world == null) {
            logger.warning("Could not load or create hub world '" + worldName + "'.");
            return null;
        }

        configureHubWorld(world);

        Path marker = dataFolder.resolve(MARKER_FILENAME);
        boolean markerExists = Files.isRegularFile(marker);
        boolean centerSolid = !world.getBlockAt(0, BASE_Y, 0).getType().isAir();

        if (shouldBuildIsland(true, autoCreate, false, markerExists, centerSolid)) {
            Location spawn = new Location(world, 0.5, BASE_Y + 1.0, 5.5, 180.0f, 0.0f);
            world.setSpawnLocation(spawn);
            String displayName = (serverName == null || serverName.isBlank()) ? "play.example.com" : serverName.trim();
            buildIsland(world, displayName);
            try {
                Files.createDirectories(dataFolder);
                Files.writeString(marker, "world=" + worldName + "\n", StandardCharsets.UTF_8);
            } catch (IOException e) {
                logger.warning("Built hub island, but failed to write marker file: " + e.getMessage());
            }
            logger.info("Built PiScaleMC Starter Hub Island in world '" + worldName + "' at (0, " + (BASE_Y + 1) + ", 5).");
        } else {
            Location nativeSpawn = world.getSpawnLocation();
            logger.info("Loaded hub world '" + worldName + "' (spawn="
                    + nativeSpawn.getBlockX() + ", " + nativeSpawn.getBlockY() + ", " + nativeSpawn.getBlockZ() + ").");
        }
        return world;
    }

    private static void configureHubWorld(World world) {
        world.setGameRule(GameRule.DO_DAYLIGHT_CYCLE, false);
        world.setGameRule(GameRule.DO_WEATHER_CYCLE, false);
        world.setGameRule(GameRule.DO_MOB_SPAWNING, false);
        world.setGameRule(GameRule.KEEP_INVENTORY, true);
        world.setGameRule(GameRule.DO_FIRE_TICK, false);
        world.setGameRule(GameRule.FALL_DAMAGE, false);
        world.setGameRule(GameRule.DISABLE_RAIDS, true);
        world.setGameRule(GameRule.RANDOM_TICK_SPEED, 0);
        world.setTime(6000L);
        world.setStorm(false);
        world.setThundering(false);
        world.setDifficulty(Difficulty.PEACEFUL);
    }

    private static void buildIsland(World world, String serverName) {
        buildMainTerrain(world);
        buildPlazaAndWalkway(world);
        buildSurvivalPortal(world);
        buildWelcomeSigns(world, serverName);
        buildEastCampfireLounge(world);
        buildTrees(world);
        buildSkyParkour(world);
    }

    private static void buildMainTerrain(World world) {
        for (int dx = -ISLAND_RADIUS; dx <= ISLAND_RADIUS; dx++) {
            for (int dz = -ISLAND_RADIUS; dz <= ISLAND_RADIUS; dz++) {
                int depth = islandSurfaceDepth(dx, dz, ISLAND_RADIUS);
                if (depth <= 0) {
                    continue;
                }
                world.getBlockAt(dx, BASE_Y, dz).setType(Material.GRASS_BLOCK, false);
                if (depth >= 2) {
                    world.getBlockAt(dx, BASE_Y - 1, dz).setType(Material.DIRT, false);
                }
                for (int d = 2; d < depth; d++) {
                    int hash = Math.abs(dx * 31 + dz * 17 + d * 13) % 10;
                    Material mat;
                    if (d >= depth - 2 && depth >= 6) {
                        mat = (hash < 6) ? Material.DEEPSLATE : Material.TUFF;
                    } else if (hash == 0) {
                        mat = Material.MOSSY_COBBLESTONE;
                    } else if (hash < 4) {
                        mat = Material.COBBLESTONE;
                    } else {
                        mat = Material.STONE;
                    }
                    world.getBlockAt(dx, BASE_Y - d, dz).setType(mat, false);
                }
                // Deterministic hanging glow vines near the underside rim
                int vineHash = Math.abs(dx * 19 + dz * 29);
                if (depth >= 3 && Math.hypot(dx, dz) >= 10.0 && (vineHash % 17 == 0)) {
                    int len = 1 + (vineHash % 4);
                    for (int v = 1; v <= len; v++) {
                        Material vineMat = (v == len) ? Material.CAVE_VINES : Material.CAVE_VINES_PLANT;
                        Block vb = world.getBlockAt(dx, BASE_Y - depth - v + 1, dz);
                        if (vb.getType().isAir()) {
                            vb.setType(vineMat, false);
                        }
                    }
                }
            }
        }
    }

    private static void buildPlazaAndWalkway(World world) {
        // Central stone brick & moss plaza (radius 5)
        for (int dx = -5; dx <= 5; dx++) {
            for (int dz = -5; dz <= 5; dz++) {
                double d = Math.hypot(dx, dz);
                if (d > 5.3) {
                    continue;
                }
                int h = Math.abs(dx * 11 + dz * 7) % 6;
                Material mat;
                if (dx == 0 && dz == 0) {
                    mat = Material.SEA_LANTERN;
                } else if (Math.abs(dx) == 0 && Math.abs(dz) == 3 || Math.abs(dz) == 0 && Math.abs(dx) == 3) {
                    mat = Material.SEA_LANTERN;
                } else if (d >= 4.4) {
                    mat = Material.CHISELED_STONE_BRICKS;
                } else if (h == 0) {
                    mat = Material.MOSSY_STONE_BRICKS;
                } else if (h == 1) {
                    mat = Material.CRACKED_STONE_BRICKS;
                } else {
                    mat = Material.STONE_BRICKS;
                }
                world.getBlockAt(dx, BASE_Y, dz).setType(mat, false);
            }
        }

        // Straight walkway leading north to the Survival Return Portal and south to spawn
        for (int z = -9; z <= 7; z++) {
            for (int x = -2; x <= 2; x++) {
                if (Math.abs(x) == 2 && (z % 2 == 0)) {
                    world.getBlockAt(x, BASE_Y, z).setType(Material.CHISELED_STONE_BRICKS, false);
                } else if (Math.abs(x) == 2) {
                    world.getBlockAt(x, BASE_Y, z).setType(Material.STONE_BRICKS, false);
                } else if (x == 0 && z == -7) {
                    world.getBlockAt(x, BASE_Y, z).setType(Material.SEA_LANTERN, false);
                } else {
                    Material pathMat = (Math.abs(x) == 0) ? Material.STONE_BRICKS : Material.POLISHED_ANDESITE;
                    world.getBlockAt(x, BASE_Y, z).setType(pathMat, false);
                }
            }
        }

        // Short dirt path east toward the campfire lounge
        for (int x = 5; x <= 8; x++) {
            world.getBlockAt(x, BASE_Y, 1).setType(Material.DIRT_PATH, false);
            world.getBlockAt(x, BASE_Y, 2).setType(Material.DIRT_PATH, false);
        }

        // Courtyard corner lantern posts
        int[][] posts = {{-4, -4}, {4, -4}, {-4, 4}, {4, 4}};
        for (int[] p : posts) {
            placeLampPost(world, p[0], BASE_Y + 1, p[1]);
        }

        // Scattered deterministic flowers on the grassy meadow
        Material[] flowers = {
                Material.POPPY, Material.DANDELION, Material.CORNFLOWER, Material.BLUE_ORCHID, Material.AZURE_BLUET
        };
        for (int dx = -14; dx <= 14; dx++) {
            for (int dz = -14; dz <= 14; dz++) {
                double d = Math.hypot(dx, dz);
                if (d < 6.0 || d > 15.0) {
                    continue;
                }
                if (Math.abs(dx) <= 3 && dz >= -10 && dz <= 7) {
                    continue;
                }
                if (world.getBlockAt(dx, BASE_Y, dz).getType() != Material.GRASS_BLOCK) {
                    continue;
                }
                Block above = world.getBlockAt(dx, BASE_Y + 1, dz);
                if (!above.getType().isAir()) {
                    continue;
                }
                int hash = Math.abs(dx * 37 + dz * 53);
                if (hash % 11 == 0) {
                    above.setType(flowers[hash % flowers.length], false);
                } else if (hash % 7 == 0) {
                    above.setType(Material.SHORT_GRASS, false);
                }
            }
        }
    }

    private static void buildSurvivalPortal(World world) {
        int z = -9;
        // Obsidian base and pillars (inner opening: x = -1..1, y = BASE_Y+1..BASE_Y+4)
        for (int x = -2; x <= 2; x++) {
            world.getBlockAt(x, BASE_Y, z).setType(Material.OBSIDIAN, false);
            world.getBlockAt(x, BASE_Y + 5, z).setType(Material.OBSIDIAN, false);
        }
        for (int y = BASE_Y + 1; y <= BASE_Y + 4; y++) {
            world.getBlockAt(-2, y, z).setType(Material.OBSIDIAN, false);
            world.getBlockAt(2, y, z).setType(Material.OBSIDIAN, false);
            for (int x = -1; x <= 1; x++) {
                Block portal = world.getBlockAt(x, y, z);
                portal.setType(Material.NETHER_PORTAL, false);
                if (portal.getBlockData() instanceof Orientable orient) {
                    orient.setAxis(Axis.X);
                    portal.setBlockData(orient, false);
                }
            }
        }

        // Decorative polished blackstone & stone brick archway framing the portal
        for (int y = BASE_Y + 1; y <= BASE_Y + 5; y++) {
            world.getBlockAt(-3, y, z).setType(Material.POLISHED_BLACKSTONE_BRICKS, false);
            world.getBlockAt(3, y, z).setType(Material.POLISHED_BLACKSTONE_BRICKS, false);
        }
        for (int x = -3; x <= 3; x++) {
            world.getBlockAt(x, BASE_Y + 6, z).setType(Material.STONE_BRICK_SLAB, false);
        }
        world.getBlockAt(-3, BASE_Y + 6, z).setType(Material.LANTERN, false);
        world.getBlockAt(3, BASE_Y + 6, z).setType(Material.LANTERN, false);
        world.getBlockAt(0, BASE_Y + 6, z).setType(Material.CHISELED_STONE_BRICKS, false);
        world.getBlockAt(0, BASE_Y + 7, z).setType(Material.SEA_LANTERN, false);
        world.getBlockAt(-3, BASE_Y + 1, z + 1).setType(Material.GLOWSTONE, false);
        world.getBlockAt(3, BASE_Y + 1, z + 1).setType(Material.GLOWSTONE, false);
    }

    private static void buildWelcomeSigns(World world, String serverName) {
        placeGlowingSign(
                world, -3, BASE_Y + 1, -6, BlockFace.SOUTH,
                Component.text("SURVIVAL PORTAL", NamedTextColor.LIGHT_PURPLE, TextDecoration.BOLD),
                Component.text("Walk in to play!", NamedTextColor.WHITE),
                Component.text("Returns to your", NamedTextColor.GRAY),
                Component.text("last spot or /rtp", NamedTextColor.GREEN)
        );
        placeGlowingSign(
                world, 3, BASE_Y + 1, -6, BlockFace.SOUTH,
                Component.text(truncate(serverName, 15), NamedTextColor.AQUA, TextDecoration.BOLD),
                Component.text("/rtp  /hub  /back", NamedTextColor.WHITE),
                Component.text("/sethome  /home", NamedTextColor.YELLOW),
                Component.text("/tpa  /rules", NamedTextColor.GREEN)
        );
    }

    private static void buildEastCampfireLounge(World world) {
        int cx = 9;
        int cz = 2;
        for (int dx = -2; dx <= 2; dx++) {
            for (int dz = -2; dz <= 2; dz++) {
                world.getBlockAt(cx + dx, BASE_Y, cz + dz).setType(Material.SPRUCE_PLANKS, false);
            }
        }
        world.getBlockAt(cx, BASE_Y + 1, cz).setType(Material.CAMPFIRE, false);
        placeStair(world, cx, BASE_Y + 1, cz - 2, BlockFace.NORTH);
        placeStair(world, cx, BASE_Y + 1, cz + 2, BlockFace.SOUTH);
        placeStair(world, cx + 2, BASE_Y + 1, cz, BlockFace.EAST);
        placeLampPost(world, cx + 2, BASE_Y + 1, cz - 2);
        placeLampPost(world, cx + 2, BASE_Y + 1, cz + 2);
    }

    private static void buildTrees(World world) {
        // Two cherry blossom trees framing the portal vista
        buildSingleTree(world, -10, BASE_Y + 1, -5, Material.CHERRY_LOG, Material.CHERRY_LEAVES, true);
        buildSingleTree(world, 10, BASE_Y + 1, -5, Material.CHERRY_LOG, Material.CHERRY_LEAVES, true);
        // Two cozy oak trees near the southern lawn
        buildSingleTree(world, -9, BASE_Y + 1, 9, Material.OAK_LOG, Material.OAK_LEAVES, false);
        buildSingleTree(world, 9, BASE_Y + 1, 9, Material.OAK_LOG, Material.OAK_LEAVES, false);
    }

    private static void buildSingleTree(
            World world, int x, int y, int z, Material log, Material leaves, boolean hangLantern
    ) {
        world.getBlockAt(x, y - 1, z).setType(Material.DIRT, false);
        for (int i = 0; i < 5; i++) {
            world.getBlockAt(x, y + i, z).setType(log, false);
        }
        for (int dy = 3; dy <= 5; dy++) {
            int r = (dy == 5) ? 1 : 2;
            for (int dx = -r; dx <= r; dx++) {
                for (int dz = -r; dz <= r; dz++) {
                    if (dy == 4 && Math.abs(dx) == 2 && Math.abs(dz) == 2) {
                        continue;
                    }
                    Block b = world.getBlockAt(x + dx, y + dy, z + dz);
                    if (b.getType().isAir()) {
                        b.setType(leaves, false);
                    }
                }
            }
        }
        world.getBlockAt(x, y + 6, z).setType(leaves, false);
        if (hangLantern) {
            Block lb = world.getBlockAt(x + 1, y + 2, z);
            if (lb.getType().isAir()) {
                lb.setType(Material.LANTERN, false);
            }
        }
    }

    private static void buildSkyParkour(World world) {
        // Ascending mini parkour platforms on the west side
        int[][] jumps = {
                {-12, BASE_Y + 1, 2},
                {-14, BASE_Y + 2, 1},
                {-16, BASE_Y + 3, -1},
                {-18, BASE_Y + 4, -3},
                {-19, BASE_Y + 5, -6},
                {-18, BASE_Y + 6, -9},
                {-16, BASE_Y + 7, -12},
                {-13, BASE_Y + 8, -14},
                {-10, BASE_Y + 9, -15},
        };
        Material[] pads = {
                Material.QUARTZ_BLOCK,
                Material.PRISMARINE_BRICKS,
                Material.GOLD_BLOCK,
                Material.EMERALD_BLOCK,
        };
        for (int i = 0; i < jumps.length; i++) {
            int[] j = jumps[i];
            world.getBlockAt(j[0], j[1], j[2]).setType(pads[i % pads.length], false);
        }

        // Small Sky Trophy Island at (-6, BASE_Y + 10, -15)
        int tx = -6;
        int ty = BASE_Y + 10;
        int tz = -15;
        for (int dx = -2; dx <= 2; dx++) {
            for (int dz = -2; dz <= 2; dz++) {
                if (Math.abs(dx) == 2 && Math.abs(dz) == 2) {
                    continue;
                }
                world.getBlockAt(tx + dx, ty, tz + dz).setType(
                        (dx == 0 && dz == 0) ? Material.SEA_LANTERN : Material.QUARTZ_BLOCK, false
                );
                world.getBlockAt(tx + dx, ty - 1, tz + dz).setType(Material.SMOOTH_QUARTZ, false);
            }
        }
        world.getBlockAt(tx, ty + 1, tz).setType(Material.GOLD_BLOCK, false);
        world.getBlockAt(tx, ty + 2, tz).setType(Material.BELL, false);
        placeGlowingSign(
                world, tx, ty + 1, tz + 1, BlockFace.SOUTH,
                Component.text("SKY CHAMPION", NamedTextColor.GOLD, TextDecoration.BOLD),
                Component.text("Ring the bell!", NamedTextColor.YELLOW),
                Component.text("Jump off anytime", NamedTextColor.GRAY),
                Component.text("to return to Hub", NamedTextColor.GREEN)
        );
    }

    private static void placeLampPost(World world, int x, int y, int z) {
        world.getBlockAt(x, y, z).setType(Material.OAK_FENCE, false);
        world.getBlockAt(x, y + 1, z).setType(Material.OAK_FENCE, false);
        world.getBlockAt(x, y + 2, z).setType(Material.LANTERN, false);
    }

    private static void placeStair(World world, int x, int y, int z, BlockFace facing) {
        Block b = world.getBlockAt(x, y, z);
        b.setType(Material.SPRUCE_STAIRS, false);
        if (b.getBlockData() instanceof Stairs stairs) {
            stairs.setFacing(facing);
            b.setBlockData(stairs, false);
        }
    }

    private static void placeGlowingSign(
            World world, int x, int y, int z, BlockFace facing,
            Component line0, Component line1, Component line2, Component line3
    ) {
        Block b = world.getBlockAt(x, y, z);
        b.setType(Material.OAK_SIGN, false);
        if (b.getBlockData() instanceof Rotatable rot) {
            rot.setRotation(facing);
            b.setBlockData(rot, false);
        }
        if (b.getState() instanceof Sign sign) {
            SignSide front = sign.getSide(Side.FRONT);
            front.line(0, line0);
            front.line(1, line1);
            front.line(2, line2);
            front.line(3, line3);
            front.setGlowingText(true);
            sign.update(true, false);
        }
    }

    private static String truncate(String s, int maxLen) {
        if (s.length() <= maxLen) {
            return s;
        }
        return s.substring(0, maxLen);
    }
}
