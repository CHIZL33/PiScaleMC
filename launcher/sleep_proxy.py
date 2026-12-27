#!/usr/bin/env python3
"""PiScaleMC Sleep-on-Empty Auto-Hibernate Proxy (zero external dependencies).

Listens on a Minecraft Java Edition TCP port (default 25565) using ~10 MB RAM
while the main JVM server is stopped:
  - Responds to Server List Ping (Handshake -> Status Request -> Ping/Pong)
    with a sleeping MOTD, 0/<max> players, and the client's own protocol version.
  - On Login Start (Handshake nextState == 2 -> Login Start 0x00), replies with
    a valid Login Disconnect packet ("Waking up PiScaleMC..."), closes the
    listening socket cleanly so port 25565 is free, and triggers the wake
    callback / server start command.
  - Note: Java Edition TCP only; UDP 19132 (Bedrock RakNet) wake is not yet
    implemented.
"""

from __future__ import annotations

import argparse
import json
import socket
import struct
import subprocess
import sys
import threading
from typing import Any, Callable, Dict, Optional, Sequence, Tuple

DEFAULT_HOST = "0.0.0.0"
DEFAULT_PORT = 25565
DEFAULT_MOTD = "§ePiScaleMC Sleeping — Join to Wake Up!"
DEFAULT_DISCONNECT_MESSAGE = "§aWaking up PiScaleMC... Reconnect in 20 seconds!"
DEFAULT_DENIED_MESSAGE = "§cServer is sleeping. You are not on the wake allowlist."
DEFAULT_MAX_PLAYERS = 20
MAX_PACKET_LENGTH = 65536
CLIENT_TIMEOUT_SECONDS = 5.0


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


class SleepProxy:
    """Minimal TCP wake-on-demand Minecraft Java proxy."""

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
    ) -> None:
        self.host = host
        self.port = port
        self.motd = motd
        self.max_players = max_players
        self.disconnect_message = disconnect_message
        self.denied_message = denied_message
        self.on_wake = on_wake
        self.client_timeout = client_timeout
        self.wake_allowlist: Optional[frozenset[str]] = (
            frozenset(name.strip().lower() for name in wake_allowlist if name.strip())
            if wake_allowlist is not None
            else None
        )

        self._sock: Optional[socket.socket] = None
        self._stop_event = threading.Event()
        self._wake_lock = threading.Lock()
        self._wake_info: Optional[Dict[str, Any]] = None
        self._ready_event = threading.Event()
        self._bound_port: Optional[int] = None
        self._workers_lock = threading.Lock()
        self._workers: set[threading.Thread] = set()
        self._client_semaphore = threading.BoundedSemaphore(64)

    @property
    def bound_port(self) -> Optional[int]:
        return self._bound_port

    def wait_until_ready(self, timeout: float = 5.0) -> bool:
        return self._ready_event.wait(timeout=timeout)

    def stop(self) -> None:
        """Signal the accept loop to stop and close the listening socket."""
        self._stop_event.set()
        sock = self._sock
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

    def serve_until_wake(self) -> Dict[str, Any]:
        """Bind, listen, and serve pings until a player attempts to log in or stop() is called."""
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((self.host, self.port))
        sock.listen(16)
        sock.settimeout(0.2)
        self._sock = sock
        self._bound_port = int(sock.getsockname()[1])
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
            try:
                sock.close()
            except OSError:
                pass
            self._sock = None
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
            "PiScaleMC Sleep-on-Empty Auto-Hibernate Proxy (Minecraft Java TCP only; "
            "UDP 19132 Bedrock RakNet wake is not yet implemented)"
        )
    )
    parser.add_argument("--host", default=DEFAULT_HOST, help=f"Bind address (default: {DEFAULT_HOST})")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"TCP port (default: {DEFAULT_PORT})")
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
    )
    allow_note = f", wake_allowlist={len(allowlist)} names" if allowlist is not None else ""
    print(
        f"[PiScaleMC SleepProxy] Listening on {args.host}:{args.port} "
        f"(Java TCP only; MOTD={args.motd!r}, max_players={args.max_players}{allow_note}). "
        "Note: UDP 19132 (Bedrock RakNet) wake is not yet implemented. Press Ctrl+C to stop.",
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
