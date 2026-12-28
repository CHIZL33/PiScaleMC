#!/usr/bin/env python3
"""PiScaleMC Sleep-on-Empty Auto-Hibernate Proxy (zero external dependencies).

Listens on a Minecraft Java Edition TCP port (default 25565) — and optionally
a Bedrock Edition UDP RakNet port (e.g. --bedrock-port 19132) — using ~10 MB
RAM while the main JVM server is stopped:
  - Responds to Java Server List Ping (Handshake -> Status Request -> Ping/Pong)
    with a sleeping MOTD, 0/<max> players, and the client's own protocol version.
  - On Java Login Start (Handshake nextState == 2 -> Login Start 0x00), replies
    with a valid Login Disconnect packet ("Waking up PiScaleMC..."), closes all
    listening sockets cleanly, and triggers the wake callback / server command.
  - On Bedrock UDP RakNet Unconnected Ping (0x01 / 0x02), replies with an
    Unconnected Pong (0x1C) containing the official magic, server GUID, and
    valid MCPE status string.
  - On Bedrock UDP RakNet Open Connection Request 1 (0x05) with valid magic,
    enforces a per-IP cooldown (bounded map), closes both TCP and UDP sockets,
    and triggers wake.
"""

from __future__ import annotations

import argparse
import json
import random
import socket
import struct
import subprocess
import sys
import threading
import time
from typing import Any, Callable, Dict, Optional, Sequence, Tuple

DEFAULT_HOST = "0.0.0.0"
DEFAULT_PORT = 25565
DEFAULT_BEDROCK_PORT = 19132
DEFAULT_MOTD = "§ePiScaleMC Sleeping — Join to Wake Up!"
DEFAULT_DISCONNECT_MESSAGE = "§aWaking up PiScaleMC... Reconnect in 20 seconds!"
DEFAULT_DENIED_MESSAGE = "§cServer is sleeping. You are not on the wake allowlist."
DEFAULT_MAX_PLAYERS = 20
DEFAULT_BEDROCK_COOLDOWN_SECONDS = 5.0
MAX_PACKET_LENGTH = 65536
CLIENT_TIMEOUT_SECONDS = 5.0
MAX_TRACKED_UDP_IPS = 1024
GLOBAL_UDP_PONGS_PER_SECOND = 25.0

# Official RakNet offline message magic (16 bytes)
RAKNET_MAGIC = bytes.fromhex("00ffff00fefefefefdfdfdfd12345678")
RAKNET_ID_UNCONNECTED_PING = 0x01
RAKNET_ID_UNCONNECTED_PING_OPEN = 0x02
RAKNET_ID_OPEN_CONNECTION_REQUEST_1 = 0x05
RAKNET_ID_UNCONNECTED_PONG = 0x1C
BEDROCK_PROTOCOL_VERSION = 766
BEDROCK_GAME_VERSION = "1.21.4"
MAX_UDP_MOTD_CHARS = 96


class ProtocolError(ValueError):
    """Raised when a client sends a malformed or unsupported Minecraft packet."""


def encode_varint(value: int) -> bytes:
    """Encode a signed 32-bit integer into Minecraft VarInt bytes (1-5 bytes)."""
    if not (-0x80000000 <= value <= 0x7FFFFFFF):
        raise ValueError(f"VarInt value out of 32-bit signed range: {value}")
    unsigned = value & 0xFFFFFFFF
    out = bytearray()
    while True:
        byte = unsigned & 0x7F
        unsigned >>= 7
        if unsigned:
            byte |= 0x80
        out.append(byte)
        if not unsigned:
            break
    return bytes(out)


def decode_varint(data: bytes, offset: int = 0) -> Tuple[int, int]:
    """Decode a Minecraft VarInt from bytes starting at offset.

    Returns (signed_32bit_value, next_offset).
    """
    result = 0
    for shift_index in range(5):
        if offset >= len(data):
            raise ProtocolError("Unexpected end of buffer while reading VarInt")
        byte = data[offset]
        offset += 1
        result |= (byte & 0x7F) << (7 * shift_index)
        if (byte & 0x80) == 0:
            if result >= 0x80000000:
                result -= 0x100000000
            return result, offset
    raise ProtocolError("VarInt exceeds maximum length of 5 bytes")


def read_varint_from_socket(sock: socket.socket) -> int:
    """Read a Minecraft VarInt directly from a blocking/timeout TCP socket."""
    result = 0
    for shift_index in range(5):
        raw = sock.recv(1)
        if not raw:
            raise EOFError("Connection closed while reading VarInt")
        byte = raw[0]
        result |= (byte & 0x7F) << (7 * shift_index)
        if (byte & 0x80) == 0:
            if result >= 0x80000000:
                result -= 0x100000000
            return result
    raise ProtocolError("VarInt exceeds maximum length of 5 bytes")


def recv_exact(sock: socket.socket, length: int) -> bytes:
    """Read exactly `length` bytes from `sock` or raise EOFError."""
    if length < 0:
        raise ProtocolError(f"Negative read length: {length}")
    buf = bytearray()
    while len(buf) < length:
        chunk = sock.recv(length - len(buf))
        if not chunk:
            raise EOFError("Connection closed before full packet was received")
        buf.extend(chunk)
    return bytes(buf)


def encode_mc_string(text: str) -> bytes:
    """Encode a UTF-8 string prefixed by its VarInt byte length."""
    raw = text.encode("utf-8")
    return encode_varint(len(raw)) + raw


def decode_mc_string(data: bytes, offset: int = 0, max_bytes: int = 32767) -> Tuple[str, int]:
    """Decode a VarInt-length-prefixed UTF-8 string from bytes."""
    length, offset = decode_varint(data, offset)
    if length < 0 or length > max_bytes:
        raise ProtocolError(f"Invalid Minecraft string length: {length}")
    end = offset + length
    if end > len(data):
        raise ProtocolError("Truncated Minecraft string")
    return data[offset:end].decode("utf-8", errors="replace"), end


def encode_packet(packet_id: int, payload: bytes = b"") -> bytes:
    """Frame a Minecraft packet as VarInt(len(id + payload)) + VarInt(id) + payload."""
    body = encode_varint(packet_id) + payload
    return encode_varint(len(body)) + body


def read_packet(sock: socket.socket, max_length: int = MAX_PACKET_LENGTH) -> Tuple[int, bytes]:
    """Read a single length-prefixed Minecraft packet from `sock`."""
    packet_len = read_varint_from_socket(sock)
    if packet_len <= 0 or packet_len > max_length:
        raise ProtocolError(f"Invalid packet length: {packet_len}")
    raw = recv_exact(sock, packet_len)
    packet_id, offset = decode_varint(raw, 0)
    return packet_id, raw[offset:]


def parse_handshake(payload: bytes) -> Dict[str, Any]:
    """Parse a Minecraft Java Handshake (0x00) payload."""
    protocol_version, offset = decode_varint(payload, 0)
    server_address, offset = decode_mc_string(payload, offset, max_bytes=1024)
    if offset + 2 > len(payload):
        raise ProtocolError("Truncated handshake port")
    server_port = struct.unpack(">H", payload[offset:offset + 2])[0]
    offset += 2
    next_state, offset = decode_varint(payload, offset)
    return {
        "protocol_version": protocol_version,
        "server_address": server_address,
        "server_port": server_port,
        "next_state": next_state,
    }


def build_status_json(
    protocol_version: int,
    motd: str = DEFAULT_MOTD,
    max_players: int = DEFAULT_MAX_PLAYERS,
) -> str:
    """Build a valid Minecraft Server List Ping JSON payload matching the client's protocol."""
    payload = {
        "version": {
            "name": "PiScaleMC Sleeping",
            "protocol": protocol_version,
        },
        "players": {
            "max": max_players,
            "online": 0,
            "sample": [],
        },
        "description": {
            "text": motd,
        },
        "enforcesSecureChat": False,
    }
    return json.dumps(payload, ensure_ascii=False)


def build_login_disconnect_packet(message: str = DEFAULT_DISCONNECT_MESSAGE) -> bytes:
    """Build a Login Disconnect (0x00) packet containing a JSON chat component."""
    component = json.dumps({"text": message}, ensure_ascii=False)
    return encode_packet(0x00, encode_mc_string(component))


def sanitize_bedrock_motd(motd: str, max_chars: int = MAX_UDP_MOTD_CHARS) -> str:
    """Strip semicolons/newlines and cap length so MCPE status strings stay safe & small."""
    cleaned = motd.replace(";", " ").replace("\r", " ").replace("\n", " ").strip()
    return cleaned[:max_chars] if cleaned else "PiScaleMC Sleeping"


def build_raknet_status_string(
    motd: str,
    max_players: int,
    server_guid: int,
    bedrock_port: int,
    protocol_version: int = BEDROCK_PROTOCOL_VERSION,
    game_version: str = BEDROCK_GAME_VERSION,
) -> str:
    """Build a valid Bedrock/MCPE RakNet Unconnected Pong status string."""
    safe_motd = sanitize_bedrock_motd(motd)
    guid_unsigned = server_guid & 0xFFFFFFFFFFFFFFFF
    return (
        f"MCPE;{safe_motd};{protocol_version};{game_version};"
        f"0;{max_players};{guid_unsigned};PiScaleMC;Survival;1;"
        f"{bedrock_port};{bedrock_port};"
    )


def build_raknet_pong_packet(ping_time_bytes: bytes, server_guid: int, status: str) -> bytes:
    """Encode a RakNet Unconnected Pong (0x1C) packet."""
    if len(ping_time_bytes) != 8:
        raise ValueError("ping_time_bytes must be exactly 8 bytes")
    status_bytes = status.encode("utf-8")
    if len(status_bytes) > 1024:
        raise ValueError("RakNet status string exceeds safety limit (1024 bytes)")
    return (
        bytes([RAKNET_ID_UNCONNECTED_PONG])
        + ping_time_bytes
        + struct.pack(">Q", server_guid & 0xFFFFFFFFFFFFFFFF)
        + RAKNET_MAGIC
        + struct.pack(">H", len(status_bytes))
        + status_bytes
    )


def parse_raknet_ping(data: bytes) -> Optional[bytes]:
    """Validate a RakNet Unconnected Ping (0x01 / 0x02) and return its 8-byte time field."""
    # Minimum: 1 (id) + 8 (time) + 16 (magic) + 8 (client GUID) = 33 bytes
    if len(data) < 33:
        return None
    if data[0] not in (RAKNET_ID_UNCONNECTED_PING, RAKNET_ID_UNCONNECTED_PING_OPEN):
        return None
    if data[9:25] != RAKNET_MAGIC:
        return None
    return data[1:9]


def parse_raknet_open_connection_1(data: bytes) -> Optional[int]:
    """Validate a RakNet Open Connection Request 1 (0x05) and return RakNet protocol byte."""
    # Minimum: 1 (id) + 16 (magic) + 1 (protocol version) = 18 bytes
    if len(data) < 18:
        return None
    if data[0] != RAKNET_ID_OPEN_CONNECTION_REQUEST_1:
        return None
    if data[1:17] != RAKNET_MAGIC:
        return None
    return data[17]


class _BoundedCooldownMap:
    """Bounded per-IP cooldown tracker to avoid memory leaks under UDP floods."""

    def __init__(self, cooldown_seconds: float, max_entries: int = MAX_TRACKED_UDP_IPS) -> None:
        self.cooldown_seconds = max(0.0, cooldown_seconds)
        self.max_entries = max(1, max_entries)
        self._last_seen: Dict[str, float] = {}
        self._lock = threading.Lock()

    def allow(self, key: str, now: Optional[float] = None) -> bool:
        if self.cooldown_seconds <= 0.0:
            return True
        ts = time.monotonic() if now is None else now
        with self._lock:
            prev = self._last_seen.get(key)
            if prev is not None and (ts - prev) < self.cooldown_seconds:
                return False
            if len(self._last_seen) >= self.max_entries:
                cutoff = ts - self.cooldown_seconds
                expired = [k for k, v in self._last_seen.items() if v <= cutoff]
                for k in expired:
                    self._last_seen.pop(k, None)
                if len(self._last_seen) >= self.max_entries:
                    oldest_key = min(self._last_seen, key=self._last_seen.get)  # type: ignore[arg-type]
                    self._last_seen.pop(oldest_key, None)
            self._last_seen[key] = ts
            return True

    def __len__(self) -> int:
        with self._lock:
            return len(self._last_seen)


class _GlobalTokenBucket:
    """Global token-bucket limiter to cap UDP Pong reflection/amplification."""

    def __init__(self, rate_per_sec: float = GLOBAL_UDP_PONGS_PER_SECOND, capacity: Optional[float] = None) -> None:
        self.rate_per_sec = max(0.0, rate_per_sec)
        self.capacity = max(1.0, capacity if capacity is not None else max(1.0, rate_per_sec))
        self._tokens = self.capacity
        self._last = time.monotonic()
        self._lock = threading.Lock()

    def allow(self, now: Optional[float] = None) -> bool:
        if self.rate_per_sec <= 0.0:
            return False
        ts = time.monotonic() if now is None else now
        with self._lock:
            elapsed = max(0.0, ts - self._last)
            self._last = ts
            self._tokens = min(self.capacity, self._tokens + elapsed * self.rate_per_sec)
            if self._tokens >= 1.0:
                self._tokens -= 1.0
                return True
            return False


class SleepProxy:
    """Minimal TCP (Java) + optional UDP RakNet (Bedrock) wake-on-demand proxy."""

    def __init__(
        self,
        host: str = DEFAULT_HOST,
        port: int = DEFAULT_PORT,
        motd: str = DEFAULT_MOTD,
        max_players: int = DEFAULT_MAX_PLAYERS,
        disconnect_message: str = DEFAULT_DISCONNECT_MESSAGE,
        on_wake: Optional[Callable[[Dict[str, Any]], None]] = None,
        client_timeout: float = CLIENT_TIMEOUT_SECONDS,
        wake_allowlist: Optional[Sequence[str]] = None,
        denied_message: str = DEFAULT_DENIED_MESSAGE,
        bedrock_port: Optional[int] = None,
        bedrock_cooldown: float = DEFAULT_BEDROCK_COOLDOWN_SECONDS,
        server_guid: Optional[int] = None,
    ) -> None:
        self.host = host
        self.port = port
        self.motd = motd
        self.max_players = max_players
        self.disconnect_message = disconnect_message
        self.denied_message = denied_message
        self.on_wake = on_wake
        self.client_timeout = client_timeout
        self.bedrock_port = bedrock_port
        self.bedrock_cooldown = bedrock_cooldown
        self.server_guid = (
            random.getrandbits(63) if server_guid is None else (server_guid & 0x7FFFFFFFFFFFFFFF)
        )
        self.wake_allowlist: Optional[frozenset[str]] = (
            frozenset(name.strip().lower() for name in wake_allowlist if name.strip())
            if wake_allowlist is not None
            else None
        )

        self._sock: Optional[socket.socket] = None
        self._udp_sock: Optional[socket.socket] = None
        self._udp_thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._wake_lock = threading.Lock()
        self._wake_info: Optional[Dict[str, Any]] = None
        self._ready_event = threading.Event()
        self._bound_port: Optional[int] = None
        self._bound_bedrock_port: Optional[int] = None
        self._workers_lock = threading.Lock()
        self._workers: set[threading.Thread] = set()
        self._client_semaphore = threading.BoundedSemaphore(64)
        self._bedrock_wake_cooldown = _BoundedCooldownMap(bedrock_cooldown)
        self._bedrock_ping_cooldown = _BoundedCooldownMap(0.25)
        self._bedrock_pong_bucket = _GlobalTokenBucket(GLOBAL_UDP_PONGS_PER_SECOND)

    @property
    def bound_port(self) -> Optional[int]:
        return self._bound_port

    @property
    def bound_bedrock_port(self) -> Optional[int]:
        return self._bound_bedrock_port

    def wait_until_ready(self, timeout: float = 5.0) -> bool:
        return self._ready_event.wait(timeout=timeout)

    def stop(self) -> None:
        """Signal all accept/recv loops to stop and close both TCP and UDP sockets."""
        self._stop_event.set()
        for attr in ("_sock", "_udp_sock"):
            sock = getattr(self, attr)
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass

    def _trigger_wake(self, info: Dict[str, Any]) -> bool:
        with self._wake_lock:
            if self._wake_info is not None:
                return False
            self._wake_info = info
        self.stop()
        return True

    def _handle_client(self, conn: socket.socket, addr: Tuple[str, int]) -> None:
        try:
            conn.settimeout(self.client_timeout)
            packet_id, payload = read_packet(conn)
            if packet_id != 0x00:
                return
            handshake = parse_handshake(payload)
            next_state = handshake["next_state"]
            protocol_version = handshake["protocol_version"]

            if next_state == 1:
                self._handle_status(conn, protocol_version)
            elif next_state == 2:
                self._handle_login(conn, addr, protocol_version)
        except (EOFError, OSError, ProtocolError, TimeoutError):
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def _handle_status(self, conn: socket.socket, protocol_version: int) -> None:
        # Expect Status Request (0x00)
        packet_id, _ = read_packet(conn)
        if packet_id != 0x00:
            return
        status_json = build_status_json(
            protocol_version=protocol_version,
            motd=self.motd,
            max_players=self.max_players,
        )
        conn.sendall(encode_packet(0x00, encode_mc_string(status_json)))

        # Optional Ping Request (0x01) -> Pong Response (0x01)
        try:
            ping_id, ping_payload = read_packet(conn)
        except (EOFError, OSError, ProtocolError, TimeoutError):
            return
        if ping_id == 0x01 and len(ping_payload) == 8:
            conn.sendall(encode_packet(0x01, ping_payload))

    def _handle_login(
        self,
        conn: socket.socket,
        addr: Tuple[str, int],
        protocol_version: int,
    ) -> None:
        # Expect Login Start (0x00)
        packet_id, payload = read_packet(conn)
        if packet_id != 0x00:
            return
        player_name = "Unknown"
        if payload:
            try:
                player_name, _ = decode_mc_string(payload, 0, max_bytes=64)
            except ProtocolError:
                player_name = "Unknown"

        if self.wake_allowlist is not None and player_name.strip().lower() not in self.wake_allowlist:
            conn.sendall(build_login_disconnect_packet(self.denied_message))
            return

        conn.sendall(build_login_disconnect_packet(self.disconnect_message))
        self._trigger_wake(
            {
                "woken": True,
                "player": player_name,
                "protocol_version": protocol_version,
                "remote_addr": f"{addr[0]}:{addr[1]}",
            }
        )

    def _run_client_worker(self, conn: socket.socket, addr: Tuple[str, int]) -> None:
        try:
            self._handle_client(conn, addr)
        finally:
            self._client_semaphore.release()
            current = threading.current_thread()
            with self._workers_lock:
                self._workers.discard(current)

    def _serve_udp_bedrock(self, udp_sock: socket.socket) -> None:
        """Serve RakNet Unconnected Pings and wake on Open Connection Request 1."""
        udp_port = self._bound_bedrock_port or self.bedrock_port or DEFAULT_BEDROCK_PORT
        while not self._stop_event.is_set():
            try:
                data, addr = udp_sock.recvfrom(2048)
            except socket.timeout:
                continue
            except OSError:
                if self._stop_event.is_set():
                    break
                break
            if not data:
                continue
            src_ip = str(addr[0])
            packet_id = data[0]
            if packet_id in (RAKNET_ID_UNCONNECTED_PING, RAKNET_ID_UNCONNECTED_PING_OPEN):
                ping_time = parse_raknet_ping(data)
                if ping_time is None:
                    continue
                if not self._bedrock_ping_cooldown.allow(src_ip):
                    continue
                if not self._bedrock_pong_bucket.allow():
                    continue
                status = build_raknet_status_string(
                    motd=self.motd,
                    max_players=self.max_players,
                    server_guid=self.server_guid,
                    bedrock_port=udp_port,
                )
                pong = build_raknet_pong_packet(ping_time, self.server_guid, status)
                try:
                    udp_sock.sendto(pong, addr)
                except OSError:
                    if self._stop_event.is_set():
                        break
            elif packet_id == RAKNET_ID_OPEN_CONNECTION_REQUEST_1:
                raknet_proto = parse_raknet_open_connection_1(data)
                if raknet_proto is None:
                    continue
                if not self._bedrock_wake_cooldown.allow(src_ip):
                    continue
                self._trigger_wake(
                    {
                        "woken": True,
                        "source": "bedrock",
                        "player": "BedrockPlayer",
                        "protocol_version": raknet_proto,
                        "remote_addr": f"{addr[0]}:{addr[1]}",
                    }
                )
                break

    def serve_until_wake(self) -> Dict[str, Any]:
        """Bind, listen, and serve pings until a player attempts to log in or stop() is called."""
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((self.host, self.port))
        sock.listen(16)
        sock.settimeout(0.2)
        self._sock = sock
        self._bound_port = int(sock.getsockname()[1])

        udp_sock: Optional[socket.socket] = None
        if self.bedrock_port is not None:
            udp_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                udp_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                udp_sock.bind((self.host, self.bedrock_port))
                udp_sock.settimeout(0.2)
            except OSError:
                udp_sock.close()
                sock.close()
                self._sock = None
                raise
            self._udp_sock = udp_sock
            self._bound_bedrock_port = int(udp_sock.getsockname()[1])
            self._udp_thread = threading.Thread(
                target=self._serve_udp_bedrock,
                args=(udp_sock,),
                daemon=True,
            )
            self._udp_thread.start()

        self._ready_event.set()

        try:
            while not self._stop_event.is_set():
                try:
                    conn, addr = sock.accept()
                except socket.timeout:
                    continue
                except OSError:
                    if self._stop_event.is_set():
                        break
                    raise
                if not self._client_semaphore.acquire(blocking=False):
                    try:
                        conn.close()
                    except OSError:
                        pass
                    continue
                t = threading.Thread(
                    target=self._run_client_worker,
                    args=(conn, addr),
                    daemon=True,
                )
                with self._workers_lock:
                    self._workers.add(t)
                t.start()
        finally:
            self._stop_event.set()
            try:
                sock.close()
            except OSError:
                pass
            self._sock = None
            if udp_sock is not None:
                try:
                    udp_sock.close()
                except OSError:
                    pass
                self._udp_sock = None
            if self._udp_thread is not None:
                self._udp_thread.join(timeout=1.5)
                self._udp_thread = None
            with self._workers_lock:
                pending = list(self._workers)
            for t in pending:
                t.join(timeout=1.0)

        result = self._wake_info or {
            "woken": False,
            "player": None,
            "protocol_version": None,
            "remote_addr": None,
        }
        if result["woken"] and self.on_wake is not None:
            self.on_wake(result)
        return result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "PiScaleMC Sleep-on-Empty Auto-Hibernate Proxy "
            "(Minecraft Java TCP + optional Bedrock UDP RakNet)"
        )
    )
    parser.add_argument("--host", default=DEFAULT_HOST, help=f"Bind address (default: {DEFAULT_HOST})")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"Java TCP port (default: {DEFAULT_PORT})")
    parser.add_argument(
        "--bedrock-port",
        type=int,
        default=None,
        help="Optional Bedrock UDP RakNet port (e.g. 19132) for ping & wake support",
    )
    parser.add_argument(
        "--bedrock-cooldown",
        type=float,
        default=DEFAULT_BEDROCK_COOLDOWN_SECONDS,
        help=f"Per-IP cooldown seconds for Bedrock UDP wake packets (default: {DEFAULT_BEDROCK_COOLDOWN_SECONDS})",
    )
    parser.add_argument("--motd", default=DEFAULT_MOTD, help="Sleeping MOTD shown in Server List")
    parser.add_argument(
        "--max-players",
        type=int,
        default=DEFAULT_MAX_PLAYERS,
        help=f"Max players shown in Server List (default: {DEFAULT_MAX_PLAYERS})",
    )
    parser.add_argument(
        "--disconnect-message",
        default=DEFAULT_DISCONNECT_MESSAGE,
        help="Login disconnect message shown while waking",
    )
    parser.add_argument(
        "--wake-cmd",
        default=None,
        help="Shell command to run after closing the proxy when a player wakes the server",
    )
    parser.add_argument(
        "--wake-allowlist",
        default=None,
        help="Optional comma-separated Minecraft usernames allowed to wake the server (case-insensitive)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Do not execute --wake-cmd; log the wake event and exit cleanly",
    )
    return parser


def parse_allowlist(raw: Optional[str]) -> Optional[list[str]]:
    """Parse a comma-separated --wake-allowlist string, or return None if unset."""
    if raw is None:
        return None
    names = [part.strip() for part in raw.split(",") if part.strip()]
    return names if names else []


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    allowlist = parse_allowlist(args.wake_allowlist)
    wake_exit_code = 0

    def _on_wake(info: Dict[str, Any]) -> None:
        nonlocal wake_exit_code
        print(
            f"[PiScaleMC SleepProxy] Wake triggered by {info['player']} "
            f"(proto={info['protocol_version']}, from={info['remote_addr']}).",
            flush=True,
        )
        if not args.wake_cmd:
            return
        if args.dry_run:
            print(f"[PiScaleMC SleepProxy] --dry-run set; would execute: {args.wake_cmd}", flush=True)
            return
        print(f"[PiScaleMC SleepProxy] Launching wake command: {args.wake_cmd}", flush=True)
        proc = subprocess.run(args.wake_cmd, shell=True)
        wake_exit_code = int(proc.returncode)

    proxy = SleepProxy(
        host=args.host,
        port=args.port,
        motd=args.motd,
        max_players=args.max_players,
        disconnect_message=args.disconnect_message,
        on_wake=_on_wake,
        wake_allowlist=allowlist,
        bedrock_port=args.bedrock_port,
        bedrock_cooldown=args.bedrock_cooldown,
    )
    allow_note = f", wake_allowlist={len(allowlist)} names" if allowlist is not None else ""
    bedrock_note = f", bedrock_udp={args.bedrock_port}" if args.bedrock_port is not None else ", bedrock_udp=off"
    if allowlist is not None and args.bedrock_port is not None:
        print(
            "[PiScaleMC SleepProxy] WARNING: --wake-allowlist only filters Java TCP logins. "
            "RakNet UDP 0x05 packets contain no username, so Bedrock UDP wakes bypass the TCP allowlist!",
            flush=True,
        )
    print(
        f"[PiScaleMC SleepProxy] Listening on {args.host}:{args.port} "
        f"(MOTD={args.motd!r}, max_players={args.max_players}{allow_note}{bedrock_note}). "
        "Press Ctrl+C to stop.",
        flush=True,
    )
    try:
        proxy.serve_until_wake()
    except KeyboardInterrupt:
        print("\n[PiScaleMC SleepProxy] Stopped by user.", flush=True)
        return 0
    return wake_exit_code


if __name__ == "__main__":
    raise SystemExit(main())
