package dev.piscalemc.delta;

import org.bukkit.block.Block;
import org.bukkit.block.BlockState;
import org.bukkit.block.DoubleChest;
import org.bukkit.entity.Entity;
import org.bukkit.event.EventHandler;
import org.bukkit.event.EventPriority;
import org.bukkit.event.Listener;
import org.bukkit.event.block.BlockBreakEvent;
import org.bukkit.event.block.BlockExplodeEvent;
import org.bukkit.event.block.BlockFromToEvent;
import org.bukkit.event.block.BlockPistonExtendEvent;
import org.bukkit.event.block.BlockPistonRetractEvent;
import org.bukkit.event.block.BlockPlaceEvent;
import org.bukkit.event.block.SignChangeEvent;
import org.bukkit.event.entity.EntityExplodeEvent;
import org.bukkit.event.hanging.HangingBreakEvent;
import org.bukkit.event.hanging.HangingPlaceEvent;
import org.bukkit.event.inventory.InventoryCloseEvent;
import org.bukkit.event.player.PlayerInteractEntityEvent;
import org.bukkit.inventory.InventoryHolder;

import java.util.List;
import java.util.Objects;

/**
 * Paper/Folia-safe Bukkit event listener capturing player and gameplay chunk modifications.
 *
 * <p>Performs zero blocking I/O and zero cross-region chunk/entity lookups. All marks go
 * straight into the lock-free {@link DirtyChunkTracker}.
 */
public final class DeltaEventListener implements Listener {

    private final DirtyChunkTracker tracker;

    public DeltaEventListener(DirtyChunkTracker tracker) {
        this.tracker = Objects.requireNonNull(tracker, "tracker must not be null");
    }

    private void markBlock(Block block, DirtyReason reason) {
        if (block == null) {
            return;
        }
        tracker.markDirty(block.getWorld().getName(), block.getX() >> 4, block.getZ() >> 4, reason);
    }

    private void markBlocks(List<Block> blocks, DirtyReason reason) {
        if (blocks == null || blocks.isEmpty()) {
            return;
        }
        for (Block block : blocks) {
            markBlock(block, reason);
        }
    }

    private void markEntity(Entity entity, DirtyReason reason) {
        if (entity == null) {
            return;
        }
        var loc = entity.getLocation();
        if (loc.getWorld() == null) {
            return;
        }
        tracker.markDirty(loc.getWorld().getName(), loc.getBlockX() >> 4, loc.getBlockZ() >> 4, reason);
    }

    @EventHandler(priority = EventPriority.MONITOR, ignoreCancelled = true)
    public void onBlockPlace(BlockPlaceEvent event) {
        markBlock(event.getBlockPlaced(), DirtyReason.BLOCK_PLACE);
    }

    @EventHandler(priority = EventPriority.MONITOR, ignoreCancelled = true)
    public void onBlockBreak(BlockBreakEvent event) {
        markBlock(event.getBlock(), DirtyReason.BLOCK_BREAK);
    }

    @EventHandler(priority = EventPriority.MONITOR, ignoreCancelled = true)
    public void onBlockExplode(BlockExplodeEvent event) {
        markBlock(event.getBlock(), DirtyReason.EXPLOSION);
        markBlocks(event.blockList(), DirtyReason.EXPLOSION);
    }

    @EventHandler(priority = EventPriority.MONITOR, ignoreCancelled = true)
    public void onEntityExplode(EntityExplodeEvent event) {
        markEntity(event.getEntity(), DirtyReason.EXPLOSION);
        markBlocks(event.blockList(), DirtyReason.EXPLOSION);
    }

    @EventHandler(priority = EventPriority.MONITOR, ignoreCancelled = true)
    public void onPistonExtend(BlockPistonExtendEvent event) {
        markBlock(event.getBlock(), DirtyReason.PISTON);
        markBlocks(event.getBlocks(), DirtyReason.PISTON);
    }

    @EventHandler(priority = EventPriority.MONITOR, ignoreCancelled = true)
    public void onPistonRetract(BlockPistonRetractEvent event) {
        markBlock(event.getBlock(), DirtyReason.PISTON);
        markBlocks(event.getBlocks(), DirtyReason.PISTON);
    }

    @EventHandler(priority = EventPriority.MONITOR, ignoreCancelled = true)
    public void onFluidFlow(BlockFromToEvent event) {
        Block from = event.getBlock();
        Block to = event.getToBlock();
        // Always mark destination chunk when fluid crosses a chunk boundary or changes a block.
        if ((from.getX() >> 4) != (to.getX() >> 4) || (from.getZ() >> 4) != (to.getZ() >> 4)) {
            markBlock(to, DirtyReason.FLUID_FLOW);
        } else if (to.getType().isAir()) {
            markBlock(to, DirtyReason.FLUID_FLOW);
        }
    }

    @EventHandler(priority = EventPriority.MONITOR, ignoreCancelled = true)
    public void onSignChange(SignChangeEvent event) {
        markBlock(event.getBlock(), DirtyReason.BLOCK_ENTITY);
    }

    @EventHandler(priority = EventPriority.MONITOR)
    public void onInventoryClose(InventoryCloseEvent event) {
        InventoryHolder holder = event.getInventory().getHolder();
        if (holder instanceof BlockState blockState) {
            markBlock(blockState.getBlock(), DirtyReason.BLOCK_ENTITY);
        } else if (holder instanceof DoubleChest doubleChest) {
            var left = doubleChest.getLeftSide();
            if (left instanceof BlockState leftState) {
                markBlock(leftState.getBlock(), DirtyReason.BLOCK_ENTITY);
            }
            var right = doubleChest.getRightSide();
            if (right instanceof BlockState rightState) {
                markBlock(rightState.getBlock(), DirtyReason.BLOCK_ENTITY);
            }
        }
    }

    @EventHandler(priority = EventPriority.MONITOR, ignoreCancelled = true)
    public void onPlayerInteractEntity(PlayerInteractEntityEvent event) {
        markEntity(event.getRightClicked(), DirtyReason.ENTITY_INTERACT);
    }

    @EventHandler(priority = EventPriority.MONITOR, ignoreCancelled = true)
    public void onHangingPlace(HangingPlaceEvent event) {
        markEntity(event.getEntity(), DirtyReason.ENTITY_INTERACT);
    }

    @EventHandler(priority = EventPriority.MONITOR, ignoreCancelled = true)
    public void onHangingBreak(HangingBreakEvent event) {
        markEntity(event.getEntity(), DirtyReason.ENTITY_INTERACT);
    }
}
