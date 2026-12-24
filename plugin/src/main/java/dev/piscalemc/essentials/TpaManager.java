package dev.piscalemc.essentials;

import java.util.Optional;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;

/**
 * Pure, thread-safe pending teleport-request tracker for {@code /tpa},
 * {@code /tpaccept}, and {@code /tpdeny}.
 */
public final class TpaManager {

    public record TpaRequest(
            UUID senderId,
            String senderName,
            UUID targetId,
            long expiresAtMs
    ) {
        public boolean isExpired(long nowMs) {
            return nowMs >= expiresAtMs;
        }
    }

    public enum RequestResult {
        SENT,
        SELF_NOT_ALLOWED,
        ALREADY_PENDING
    }

    private final ConcurrentHashMap<UUID, TpaRequest> pendingByTarget = new ConcurrentHashMap<>();
    private volatile int expireSeconds;

    public TpaManager(int expireSeconds) {
        this.expireSeconds = Math.max(10, expireSeconds);
    }

    public void setExpireSeconds(int expireSeconds) {
        this.expireSeconds = Math.max(10, expireSeconds);
    }

    public int getExpireSeconds() {
        return expireSeconds;
    }

    public RequestResult request(UUID senderId, String senderName, UUID targetId) {
        return request(senderId, senderName, targetId, System.currentTimeMillis());
    }

    public RequestResult request(UUID senderId, String senderName, UUID targetId, long nowMs) {
        if (senderId == null || targetId == null || senderId.equals(targetId)) {
            return RequestResult.SELF_NOT_ALLOWED;
        }
        TpaRequest existing = pendingByTarget.get(targetId);
        if (existing != null && !existing.isExpired(nowMs)) {
            return RequestResult.ALREADY_PENDING;
        }
        long expires = nowMs + (expireSeconds * 1000L);
        pendingByTarget.put(targetId, new TpaRequest(senderId, senderName, targetId, expires));
        return RequestResult.SENT;
    }

    public Optional<TpaRequest> accept(UUID targetId) {
        return consumePending(targetId, System.currentTimeMillis());
    }

    public Optional<TpaRequest> deny(UUID targetId) {
        return consumePending(targetId, System.currentTimeMillis());
    }

    public Optional<TpaRequest> consumePending(UUID targetId, long nowMs) {
        if (targetId == null) {
            return Optional.empty();
        }
        TpaRequest req = pendingByTarget.remove(targetId);
        if (req == null || req.isExpired(nowMs)) {
            return Optional.empty();
        }
        return Optional.of(req);
    }

    public void clearPlayer(UUID playerId) {
        if (playerId == null) {
            return;
        }
        pendingByTarget.remove(playerId);
        pendingByTarget.entrySet().removeIf(e -> playerId.equals(e.getValue().senderId()));
    }
}
