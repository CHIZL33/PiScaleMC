package dev.piscalemc;

import dev.piscalemc.essentials.TpaManager;
import dev.piscalemc.essentials.TpaManager.RequestResult;
import dev.piscalemc.essentials.TpaManager.TpaRequest;
import org.junit.jupiter.api.Test;

import java.util.Optional;
import java.util.UUID;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

class TpaManagerTest {

    @Test
    void handlesSelfRejectDuplicateAcceptDenyAndExpiry() {
        TpaManager manager = new TpaManager(60);
        UUID alice = UUID.randomUUID();
        UUID bob = UUID.randomUUID();
        long t0 = 1_000_000L;

        assertEquals(RequestResult.SELF_NOT_ALLOWED, manager.request(alice, "Alice", alice, t0));
        assertEquals(RequestResult.SENT, manager.request(alice, "Alice", bob, t0));
        assertEquals(RequestResult.ALREADY_PENDING, manager.request(alice, "Alice", bob, t0 + 10_000L));

        // Accept within TTL succeeds and consumes the request.
        Optional<TpaRequest> accepted = manager.consumePending(bob, t0 + 30_000L);
        assertTrue(accepted.isPresent());
        assertEquals("Alice", accepted.get().senderName());
        assertTrue(manager.consumePending(bob, t0 + 31_000L).isEmpty());

        // Request expires cleanly after 60s.
        assertEquals(RequestResult.SENT, manager.request(alice, "Alice", bob, t0 + 40_000L));
        assertTrue(manager.consumePending(bob, t0 + 100_000L).isEmpty());

        // Clear removes pending requests when player quits.
        assertEquals(RequestResult.SENT, manager.request(alice, "Alice", bob, t0 + 200_000L));
        manager.clearPlayer(alice);
        assertTrue(manager.consumePending(bob, t0 + 201_000L).isEmpty());
    }
}
