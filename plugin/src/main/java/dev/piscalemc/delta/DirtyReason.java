package dev.piscalemc.delta;

import java.util.EnumSet;
import java.util.Set;

/**
 * Bitmask reasons explaining why a chunk is marked dirty and must not be pruned.
 * Bit assignments MUST remain stable and match {@code tools/delta-prune/delta_prune.py}.
 */
public enum DirtyReason {
    BLOCK_PLACE(1 << 0),
    BLOCK_BREAK(1 << 1),
    EXPLOSION(1 << 2),
    PISTON(1 << 3),
    FLUID_FLOW(1 << 4),
    BLOCK_ENTITY(1 << 5),
    ENTITY_INTERACT(1 << 6),
    MANUAL(1 << 7);

    private final int bit;

    DirtyReason(int bit) {
        this.bit = bit;
    }

    /**
     * Single-bit flag value for this reason (1..128).
     */
    public int bit() {
        return bit;
    }

    /**
     * Decodes a 16-bit reason bitmask into an {@link EnumSet}.
     */
    public static Set<DirtyReason> fromMask(int mask) {
        EnumSet<DirtyReason> result = EnumSet.noneOf(DirtyReason.class);
        for (DirtyReason reason : values()) {
            if ((mask & reason.bit) != 0) {
                result.add(reason);
            }
        }
        return result;
    }

    /**
     * Encodes a set of reasons into a bitmask.
     */
    public static int toMask(Set<DirtyReason> reasons) {
        int mask = 0;
        if (reasons != null) {
            for (DirtyReason reason : reasons) {
                if (reason != null) {
                    mask |= reason.bit;
                }
            }
        }
        return mask;
    }

    /**
     * Safely resolves a reason name (case-insensitive), falling back to {@link #MANUAL}.
     */
    public static DirtyReason parseOrManual(String name) {
        if (name == null || name.isBlank()) {
            return MANUAL;
        }
        try {
            return valueOf(name.trim().toUpperCase(java.util.Locale.ROOT));
        } catch (IllegalArgumentException ignored) {
            return MANUAL;
        }
    }
}
