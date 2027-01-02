#!/usr/bin/env python3
"""Lightweight Minekube Connect Wake-on-Join Bridge for PiScaleMC.

Keeps a tiny (~15-25 MB RSS) pure-stdlib WebSocket connection open to
``wss://watch-connect.minekube.net`` while PaperMC is stopped (0 MB RAM).
When a real player login proposal arrives:

1. Replies with ``WatchRequest.session_rejection`` (gRPC ``UNAVAILABLE``,
   code 14) carrying a friendly wake-up message so the player knows to
   rejoin in ~30 seconds.
2. Closes the WatchService WebSocket cleanly (code 1000) to release the
   endpoint slot before Paper's ``connect-spigot.jar`` boots.
3. Triggers the wake callback (by default ``POST /api/power {"action":"start"}``
   to the local PiScaleMC Phone Remote daemon).
4. Enforces a cooldown window so simultaneous joins only boot Paper once,
   and stays detached until Paper stops again.

Security guarantees:
- Zero external dependencies (Python stdlib only).
- Never logs, prints, or returns the Connect bearer token or admin PIN.
- Uses ``ssl.create_default_context()`` so OS root stores (including
  Windows Root Store) work out of the box.
- Zero ``shell=True`` usage.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import secrets
import signal
import socket
import ssl
import struct
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

DEFAULT_WATCH_URL = "wss://watch-connect.minekube.net"
DEFAULT_REMOTE_URL = "http://127.0.0.1:8787"
DEFAULT_PING_INTERVAL = 20.0
DEFAULT_POLL_INTERVAL = 10.0
DEFAULT_WAKE_COOLDOWN = 90.0
DEFAULT_RECONNECT_BASE = 5.0
DEFAULT_RECONNECT_MAX = 60.0
DEFAULT_WAKE_MESSAGE = "Server is waking up! Please rejoin in ~30 seconds."
DEFAULT_MAINTENANCE_MESSAGE = "Server is under maintenance right now. Please try again later!"
MAINTENANCE_LOCK_FILENAME = "maintenance.lock"

GRPC_CODE_UNAVAILABLE = 14

SESSION_PROTOCOL_NAMES = {
    0: "unspecified",
    1: "java",
    2: "bedrock",
}

WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
WS_OP_CONTINUATION = 0x0
WS_OP_TEXT = 0x1
WS_OP_BINARY = 0x2
WS_OP_CLOSE = 0x8
WS_OP_PING = 0x9
WS_OP_PONG = 0xA


# ---------------------------------------------------------------------------
# Minimal Protobuf wire codec (minekube.connect.v1alpha1)
# ---------------------------------------------------------------------------


def encode_varint(value: int) -> bytes:
    if value < 0:
        raise ValueError("varint must be non-negative")
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def decode_varint(data: bytes, offset: int = 0) -> Tuple[int, int]:
    shift = 0
    result = 0
    pos = offset
    length = len(data)
    while pos < length:
        b = data[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if not (b & 0x80):
            return result, pos
        shift += 7
        if shift >= 70:
            raise ValueError("varint too long")
    raise ValueError("truncated varint")


def _encode_field_varint(field_num: int, value: int) -> bytes:
    tag = (field_num << 3) | 0
    return encode_varint(tag) + encode_varint(value)


def _encode_field_bytes(field_num: int, payload: bytes) -> bytes:
    tag = (field_num << 3) | 2
    return encode_varint(tag) + encode_varint(len(payload)) + payload


def _encode_field_string(field_num: int, value: str) -> bytes:
    return _encode_field_bytes(field_num, value.encode("utf-8"))


def parse_proto_fields(data: bytes) -> List[Tuple[int, int, object]]:
    """Decode top-level protobuf fields as ``(field_num, wire_type, value)``."""
    fields: List[Tuple[int, int, object]] = []
    pos = 0
    length = len(data)
    while pos < length:
        tag, pos = decode_varint(data, pos)
        field_num = tag >> 3
        wire_type = tag & 0x07
        if field_num == 0:
            raise ValueError("invalid protobuf field number 0")
        if wire_type == 0:  # varint
            val, pos = decode_varint(data, pos)
            fields.append((field_num, wire_type, val))
        elif wire_type == 1:  # 64-bit fixed
            end = pos + 8
            if end > length:
                raise ValueError("truncated fixed64 field")
            fields.append((field_num, wire_type, data[pos:end]))
            pos = end
        elif wire_type == 2:  # length-delimited
            size, pos = decode_varint(data, pos)
            end = pos + size
            if end > length:
                raise ValueError("truncated length-delimited field")
            fields.append((field_num, wire_type, data[pos:end]))
            pos = end
        elif wire_type == 5:  # 32-bit fixed
            end = pos + 4
            if end > length:
                raise ValueError("truncated fixed32 field")
            fields.append((field_num, wire_type, data[pos:end]))
            pos = end
        else:
            raise ValueError(f"unsupported protobuf wire type {wire_type}")
    return fields


def encode_session_rejection(
    session_id: str,
    code: int = GRPC_CODE_UNAVAILABLE,
    message: str = DEFAULT_WAKE_MESSAGE,
) -> bytes:
    """Encode ``WatchRequest{session_rejection: SessionRejection{id, reason}}``."""
    reason = b""
    if code:
        reason += _encode_field_varint(1, code)
    if message:
        reason += _encode_field_string(2, message)
    rejection = _encode_field_string(1, session_id)
    if reason:
        rejection += _encode_field_bytes(2, reason)
    return _encode_field_bytes(1, rejection)


@dataclass(frozen=True)
class SessionProposal:
    session_id: str
    player_name: str = ""
    player_uuid: str = ""
    protocol: str = "unspecified"
    tunnel_service_addr: str = ""


@dataclass(frozen=True)
class WatchMessage:
    kind: str  # "session" | "readiness_challenge" | "unknown"
    session: Optional[SessionProposal] = None


def _decode_game_profile(data: bytes) -> Tuple[str, str]:
    player_uuid = ""
    player_name = ""
    for fnum, wtype, val in parse_proto_fields(data):
        if wtype != 2:
            continue
        raw = val  # type: ignore[assignment]
        if fnum == 1:
            player_uuid = raw.decode("utf-8", errors="replace")
        elif fnum == 2:
            player_name = raw.decode("utf-8", errors="replace")
    return player_uuid, player_name


def _decode_player(data: bytes) -> Tuple[str, str]:
    for fnum, wtype, val in parse_proto_fields(data):
        if fnum == 1 and wtype == 2:
            return _decode_game_profile(val)  # type: ignore[arg-type]
    return "", ""


def _decode_session(data: bytes) -> SessionProposal:
    session_id = ""
    tunnel_addr = ""
    player_uuid = ""
    player_name = ""
    protocol_num = 0
    for fnum, wtype, val in parse_proto_fields(data):
        if fnum == 1 and wtype == 2:
            session_id = val.decode("utf-8", errors="replace")  # type: ignore[union-attr]
        elif fnum == 2 and wtype == 2:
            tunnel_addr = val.decode("utf-8", errors="replace")  # type: ignore[union-attr]
        elif fnum == 3 and wtype == 2:
            player_uuid, player_name = _decode_player(val)  # type: ignore[arg-type]
        elif fnum == 6 and wtype == 0:
            protocol_num = int(val)  # type: ignore[arg-type]
    return SessionProposal(
        session_id=session_id,
        player_name=player_name,
        player_uuid=player_uuid,
        protocol=SESSION_PROTOCOL_NAMES.get(protocol_num, "unspecified"),
        tunnel_service_addr=tunnel_addr,
    )


def decode_watch_response(data: bytes) -> WatchMessage:
    """Decode ``WatchResponse`` from a binary WatchService WebSocket frame."""
    for fnum, wtype, val in parse_proto_fields(data):
        if fnum == 1 and wtype == 2:
            return WatchMessage(kind="session", session=_decode_session(val))  # type: ignore[arg-type]
        if fnum == 2 and wtype == 2:
            return WatchMessage(kind="readiness_challenge")
    return WatchMessage(kind="unknown")


def encode_watch_response_session(
    session_id: str,
    player_name: str = "",
    player_uuid: str = "",
    protocol: int = 1,
    tunnel_service_addr: str = "",
) -> bytes:
    """Helper to encode a ``WatchResponse{session: Session}`` (used in tests)."""
    session = _encode_field_string(1, session_id)
    if tunnel_service_addr:
        session += _encode_field_string(2, tunnel_service_addr)
    if player_name or player_uuid:
        profile = b""
        if player_uuid:
            profile += _encode_field_string(1, player_uuid)
        if player_name:
            profile += _encode_field_string(2, player_name)
        player = _encode_field_bytes(1, profile)
        session += _encode_field_bytes(3, player)
    if protocol:
        session += _encode_field_varint(6, protocol)
    return _encode_field_bytes(1, session)


# ---------------------------------------------------------------------------
# Minimal RFC 6455 WebSocket frame helpers & stdlib client
# ---------------------------------------------------------------------------


def encode_ws_frame(
    opcode: int,
    payload: bytes = b"",
    *,
    mask: bool = True,
    mask_key: Optional[bytes] = None,
) -> bytes:
    """Encode a single unfragmented RFC 6455 WebSocket frame."""
    fin_opcode = 0x80 | (opcode & 0x0F)
    length = len(payload)
    mask_bit = 0x80 if mask else 0x00
    header = bytearray([fin_opcode])
    if length < 126:
        header.append(mask_bit | length)
    elif length < 65536:
        header.append(mask_bit | 126)
        header.extend(struct.pack("!H", length))
    else:
        header.append(mask_bit | 127)
        header.extend(struct.pack("!Q", length))

    if mask:
        key = mask_key if mask_key is not None else os.urandom(4)
        if len(key) != 4:
            raise ValueError("mask_key must be exactly 4 bytes")
        header.extend(key)
        masked = bytes(b ^ key[i & 3] for i, b in enumerate(payload))
        return bytes(header) + masked
    return bytes(header) + payload


def encode_ws_close(code: int = 1000, reason: str = "", *, mask: bool = True) -> bytes:
    payload = struct.pack("!H", code) + reason.encode("utf-8")[:123]
    return encode_ws_frame(WS_OP_CLOSE, payload, mask=mask)


def compute_ws_accept(sec_key: str) -> str:
    digest = hashlib.sha1((sec_key + WS_GUID).encode("ascii")).digest()
    return base64.b64encode(digest).decode("ascii")


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise EOFError("WebSocket connection closed unexpectedly")
        buf.extend(chunk)
    return bytes(buf)


def read_ws_frame(sock: socket.socket) -> Tuple[bool, int, bytes]:
    """Read one RFC 6455 frame returning ``(fin, opcode, payload)``."""
    b0, b1 = _recv_exact(sock, 2)
    fin = bool(b0 & 0x80)
    opcode = b0 & 0x0F
    masked = bool(b1 & 0x80)
    length = b1 & 0x7F
    if length == 126:
        (length,) = struct.unpack("!H", _recv_exact(sock, 2))
    elif length == 127:
        (length,) = struct.unpack("!Q", _recv_exact(sock, 8))
    if length > 4 * 1024 * 1024:
        raise ValueError(f"WebSocket frame too large ({length} bytes)")
    mask_key = _recv_exact(sock, 4) if masked else b""
    payload = _recv_exact(sock, length) if length else b""
    if masked:
        payload = bytes(b ^ mask_key[i & 3] for i, b in enumerate(payload))
    return fin, opcode, payload


class MinimalWebSocketClient:
    """Zero-dependency TLS WebSocket client using Python stdlib sockets."""

    def __init__(self, url: str, headers: Dict[str, str], timeout: float = 15.0):
        self.url = url
        self.headers = headers
        self.timeout = timeout
        self._sock: Optional[socket.socket] = None

    def connect(self) -> None:
        parsed = urllib.parse.urlparse(self.url)
        if parsed.scheme not in ("ws", "wss"):
            raise ValueError(f"Unsupported WebSocket scheme: {parsed.scheme}")
        host = parsed.hostname
        if not host:
            raise ValueError("WebSocket URL missing host")
        use_tls = parsed.scheme == "wss"
        port = parsed.port or (443 if use_tls else 80)
        path = parsed.path or "/"
        if parsed.query:
            path = f"{path}?{parsed.query}"

        raw_sock = socket.create_connection((host, port), timeout=self.timeout)
        if use_tls:
            ctx = ssl.create_default_context()
            sock: socket.socket = ctx.wrap_socket(raw_sock, server_hostname=host)
        else:
            sock = raw_sock
        sock.settimeout(self.timeout)

        ws_key = base64.b64encode(secrets.token_bytes(16)).decode("ascii")
        host_header = host if port in (80, 443) else f"{host}:{port}"
        req_lines = [
            f"GET {path} HTTP/1.1",
            f"Host: {host_header}",
            "Upgrade: websocket",
            "Connection: Upgrade",
            f"Sec-WebSocket-Key: {ws_key}",
            "Sec-WebSocket-Version: 13",
        ]
        for k, v in self.headers.items():
            req_lines.append(f"{k}: {v}")
        req_bytes = ("\r\n".join(req_lines) + "\r\n\r\n").encode("latin-1")
        sock.sendall(req_bytes)

        response = bytearray()
        while b"\r\n\r\n" not in response:
            chunk = sock.recv(4096)
            if not chunk:
                sock.close()
                raise ConnectionError("Server closed connection during WebSocket handshake")
            response.extend(chunk)
            if len(response) > 65536:
                sock.close()
                raise ConnectionError("WebSocket handshake response too large")

        head_bytes, _rest = bytes(response).split(b"\r\n\r\n", 1)
        lines = head_bytes.decode("latin-1").split("\r\n")
        status_line = lines[0] if lines else ""
        resp_headers: Dict[str, str] = {}
        for line in lines[1:]:
            if ":" in line:
                hk, hv = line.split(":", 1)
                resp_headers[hk.strip().lower()] = hv.strip()

        if " 101 " not in status_line:
            sock.close()
            # Never leak request Authorization header in error output
            raise ConnectionError(f"WebSocket upgrade rejected: {status_line}")

        expected_accept = compute_ws_accept(ws_key)
        actual_accept = resp_headers.get("sec-websocket-accept", "")
        if actual_accept != expected_accept:
            sock.close()
            raise ConnectionError("Invalid Sec-WebSocket-Accept header from server")

        self._sock = sock

    def set_timeout(self, timeout: float) -> None:
        if self._sock is not None:
            self._sock.settimeout(timeout)

    def send_binary(self, payload: bytes) -> None:
        if self._sock is None:
            raise ConnectionError("WebSocket is not connected")
        self._sock.sendall(encode_ws_frame(WS_OP_BINARY, payload, mask=True))

    def send_ping(self, payload: bytes = b"") -> None:
        if self._sock is None:
            raise ConnectionError("WebSocket is not connected")
        self._sock.sendall(encode_ws_frame(WS_OP_PING, payload, mask=True))

    def send_pong(self, payload: bytes = b"") -> None:
        if self._sock is None:
            raise ConnectionError("WebSocket is not connected")
        self._sock.sendall(encode_ws_frame(WS_OP_PONG, payload, mask=True))

    def recv_message(self) -> Tuple[int, bytes]:
        """Receive one complete logical message (reassembling continuations)."""
        if self._sock is None:
            raise ConnectionError("WebSocket is not connected")
        chunks: List[bytes] = []
        msg_opcode: Optional[int] = None
        while True:
            fin, opcode, payload = read_ws_frame(self._sock)
            if opcode in (WS_OP_PING, WS_OP_PONG, WS_OP_CLOSE):
                return opcode, payload
            if msg_opcode is None:
                msg_opcode = opcode
            chunks.append(payload)
            if fin:
                return msg_opcode, b"".join(chunks)

    def close(self, code: int = 1000, reason: str = "") -> None:
        sock = self._sock
        self._sock = None
        if sock is None:
            return
        try:
            sock.sendall(encode_ws_close(code, reason, mask=True))
        except OSError:
            pass
        try:
            sock.close()
        except OSError:
            pass


# ---------------------------------------------------------------------------
# Connect config & secret loading (never logs secrets!)
# ---------------------------------------------------------------------------

_ENDPOINT_RE = re.compile(r"^\s*endpoint\s*:\s*['\"]?([A-Za-z0-9._-]+)['\"]?\s*(?:#.*)?$")
_OFFLINE_RE = re.compile(
    r"^\s*allow-offline-mode-players\s*:\s*(true|false)\s*(?:#.*)?$", re.IGNORECASE
)


@dataclass(frozen=True)
class ConnectCredentials:
    endpoint: str
    token: str = field(repr=False)
    allow_offline_mode: Optional[bool] = None

    def build_headers(self) -> Dict[str, str]:
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Connect-Endpoint": self.endpoint,
            "Connect-TotalPlayers": "0",
            "Connect-Players": "0",
            "Connect-Version": "wake-bridge-1.0",
            "Connect-Platform": "PiScaleMC-WakeBridge",
        }
        if self.allow_offline_mode is not None:
            headers["Connect-Endpoint-Offline-Mode"] = (
                "true" if self.allow_offline_mode else "false"
            )
        return headers


def load_connect_credentials(
    server_dir: Path,
    *,
    env: Optional[Dict[str, str]] = None,
) -> ConnectCredentials:
    """Load endpoint name and bearer token without ever printing secrets."""
    environ = os.environ if env is None else env
    connect_dir = server_dir / "plugins" / "connect"
    config_path = connect_dir / "config.yml"
    token_path = connect_dir / "token.json"

    endpoint = environ.get("CONNECT_ENDPOINT", "").strip()
    allow_offline: Optional[bool] = None
    if config_path.is_file():
        for line in config_path.read_text(encoding="utf-8", errors="replace").splitlines():
            if not endpoint:
                m = _ENDPOINT_RE.match(line)
                if m:
                    endpoint = m.group(1)
            m_off = _OFFLINE_RE.match(line)
            if m_off:
                allow_offline = m_off.group(1).lower() == "true"

    if not endpoint:
        raise RuntimeError(
            f"Missing Connect endpoint name. Set CONNECT_ENDPOINT or configure {config_path}."
        )

    token = environ.get("CONNECT_TOKEN", "").strip()
    if not token and token_path.is_file():
        try:
            data = json.loads(token_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RuntimeError("Failed to parse Connect token.json (contents hidden).") from exc
        raw = data.get("token") if isinstance(data, dict) else None
        if isinstance(raw, str):
            token = raw.strip()

    if not token:
        raise RuntimeError(
            "Missing Connect token. Set CONNECT_TOKEN or save token.json in plugins/connect/."
        )

    return ConnectCredentials(
        endpoint=endpoint,
        token=token,
        allow_offline_mode=allow_offline,
    )


def load_remote_pin(pin_file: Path, *, env: Optional[Dict[str, str]] = None) -> str:
    environ = os.environ if env is None else env
    env_pin = environ.get("PISCALEMC_ADMIN_PIN", "").strip()
    if env_pin:
        return env_pin
    if pin_file.is_file():
        return pin_file.read_text(encoding="utf-8").strip()
    return ""


def default_maintenance_lock_path(server_dir: Path) -> Path:
    return Path(server_dir) / "plugins" / "PiScaleMC" / MAINTENANCE_LOCK_FILENAME


def read_maintenance_lock(lock_path: Path) -> Tuple[bool, str]:
    """Return ``(locked, reason)`` for the maintenance lock file."""
    if not lock_path.is_file():
        return False, ""
    reason = DEFAULT_MAINTENANCE_MESSAGE
    try:
        raw = lock_path.read_text(encoding="utf-8").strip()
        if raw:
            data = json.loads(raw)
            if isinstance(data, dict):
                if data.get("locked") is False:
                    return False, ""
                custom = str(data.get("reason") or "").strip()
                if custom:
                    reason = custom[:200]
    except (OSError, json.JSONDecodeError):
        # If the lock file exists but is plain text or unreadable, fail closed (locked).
        pass
    return True, reason


def set_maintenance_lock(
    lock_path: Path,
    locked: bool,
    reason: str = DEFAULT_MAINTENANCE_MESSAGE,
) -> Dict[str, object]:
    """Atomically enable or disable the maintenance wake lock."""
    if not locked:
        try:
            lock_path.unlink()
        except FileNotFoundError:
            pass
        return {"locked": False, "lock_path": str(lock_path), "reason": ""}

    clean_reason = str(reason or "").strip()[:200] or DEFAULT_MAINTENANCE_MESSAGE
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "locked": True,
        "reason": clean_reason,
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    tmp_path = lock_path.with_suffix(".lock.tmp")
    tmp_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8", newline="\n")
    tmp_path.replace(lock_path)
    return {"locked": True, "lock_path": str(lock_path), "reason": clean_reason}


# ---------------------------------------------------------------------------
# Phone Remote HTTP helpers (local loopback wake callback)
# ---------------------------------------------------------------------------


def make_remote_status_checker(
    remote_url: str,
    pin_file: Path,
    timeout: float = 5.0,
) -> Callable[[], Optional[bool]]:
    """Return a callable returning ``True`` if Paper is running, ``False`` if stopped, ``None`` if unknown."""
    base = remote_url.rstrip("/")

    def _is_running() -> Optional[bool]:
        pin = load_remote_pin(pin_file)
        req = urllib.request.Request(f"{base}/api/status", method="GET")
        if pin:
            req.add_header("X-PiScale-PIN", pin)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, OSError, json.JSONDecodeError):
            return None
        if isinstance(data, dict) and "running" in data:
            return bool(data["running"])
        proc = data.get("process") if isinstance(data, dict) else None
        if isinstance(proc, dict) and "running" in proc:
            return bool(proc["running"])
        return None

    return _is_running


def make_remote_wake_callback(
    remote_url: str,
    pin_file: Path,
    timeout: float = 10.0,
) -> Callable[[SessionProposal], bool]:
    """Return a callable that asks the local Phone Remote daemon to start PaperMC."""
    base = remote_url.rstrip("/")

    def _wake(proposal: SessionProposal) -> bool:
        del proposal  # Unused by local start endpoint
        pin = load_remote_pin(pin_file)
        body = json.dumps({"action": "start"}).encode("utf-8")
        req = urllib.request.Request(
            f"{base}/api/power",
            data=body,
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        if pin:
            req.add_header("X-PiScale-PIN", pin)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return 200 <= resp.status < 300
        except (urllib.error.URLError, OSError):
            return False

    return _wake


# ---------------------------------------------------------------------------
# Wake-on-Join state machine
# ---------------------------------------------------------------------------


class WakeBridge:
    """Coordinates sleep-mode WatchService listening and clean handoff to PaperMC."""

    def __init__(
        self,
        credentials: ConnectCredentials,
        *,
        watch_url: str = DEFAULT_WATCH_URL,
        is_server_running: Callable[[], Optional[bool]] = lambda: False,
        on_wake: Callable[[SessionProposal], bool] = lambda _p: True,
        wake_cooldown_seconds: float = DEFAULT_WAKE_COOLDOWN,
        ping_interval_seconds: float = DEFAULT_PING_INTERVAL,
        poll_interval_seconds: float = DEFAULT_POLL_INTERVAL,
        wake_message: str = DEFAULT_WAKE_MESSAGE,
        maintenance_lock_path: Optional[Path] = None,
        dry_run: bool = False,
        log: Callable[[str], None] = print,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.credentials = credentials
        self.watch_url = watch_url
        self.is_server_running = is_server_running
        self.on_wake = on_wake
        self.wake_cooldown_seconds = max(0.0, float(wake_cooldown_seconds))
        self.ping_interval_seconds = max(5.0, float(ping_interval_seconds))
        self.poll_interval_seconds = max(1.0, float(poll_interval_seconds))
        self.wake_message = wake_message
        self.maintenance_lock_path = maintenance_lock_path
        self.dry_run = dry_run
        self._log = log
        self._clock = clock
        self._sleep = sleep
        self._stop = False
        self._last_wake_at: Optional[float] = None
        self._seen_session_ids: List[str] = []

    def stop(self) -> None:
        self._stop = True

    def can_wake(self, now: Optional[float] = None) -> bool:
        ts = self._clock() if now is None else now
        if self._last_wake_at is None:
            return True
        return (ts - self._last_wake_at) >= self.wake_cooldown_seconds

    def handle_watch_response(
        self,
        raw_payload: bytes,
        ws_send_binary: Callable[[bytes], None],
        ws_close: Callable[[], None],
    ) -> bool:
        """Process one WatchService protobuf frame.

        Returns ``True`` if a wake handoff was triggered and the caller should
        stop reading from the current WebSocket.
        """
        msg = decode_watch_response(raw_payload)
        if msg.kind == "readiness_challenge":
            return False
        if msg.kind != "session" or msg.session is None:
            return False

        proposal = msg.session
        if not proposal.session_id:
            return False

        # Respect maintenance lock: reject with maintenance message and do NOT wake.
        if self.maintenance_lock_path is not None:
            locked, lock_reason = read_maintenance_lock(self.maintenance_lock_path)
            if locked:
                rejection = encode_session_rejection(
                    proposal.session_id,
                    code=GRPC_CODE_UNAVAILABLE,
                    message=lock_reason or DEFAULT_MAINTENANCE_MESSAGE,
                )
                try:
                    ws_send_binary(rejection)
                except OSError:
                    pass
                who = proposal.player_name or "unknown player"
                self._log(
                    f"[wake-bridge] Maintenance lock active — blocked wake from {who} ({proposal.protocol})."
                )
                return False

        # Send a polite rejection right away so the client gets an immediate message.
        rejection = encode_session_rejection(
            proposal.session_id,
            code=GRPC_CODE_UNAVAILABLE,
            message=self.wake_message,
        )
        try:
            ws_send_binary(rejection)
        except OSError:
            pass

        if proposal.session_id in self._seen_session_ids:
            return False
        self._seen_session_ids.append(proposal.session_id)
        if len(self._seen_session_ids) > 128:
            del self._seen_session_ids[:-128]

        now = self._clock()
        who = proposal.player_name or "unknown player"
        if not self.can_wake(now):
            self._log(
                f"[wake-bridge] Ignoring wake from {who} ({proposal.protocol}): cooldown active."
            )
            return False

        self._last_wake_at = now
        self._log(
            f"[wake-bridge] Join detected from {who} ({proposal.protocol}) — releasing watch slot."
        )
        # Always close WatchService BEFORE starting PaperMC so there is no
        # duplicate connector session fighting over the endpoint.
        ws_close()

        if self.dry_run:
            self._log("[wake-bridge] Dry-run enabled; skipping server start callback.")
            return True

        ok = self.on_wake(proposal)
        self._log(
            "[wake-bridge] Server wake signal sent."
            if ok
            else "[wake-bridge] Warning: wake callback reported failure."
        )
        return True

    def run(self, *, once: bool = False) -> int:
        backoff = DEFAULT_RECONNECT_BASE
        while not self._stop:
            running = self.is_server_running()
            if running is True:
                self._log("[wake-bridge] PaperMC is running; staying detached.")
                self._sleep(self.poll_interval_seconds)
                continue

            client = MinimalWebSocketClient(
                self.watch_url,
                headers=self.credentials.build_headers(),
                timeout=15.0,
            )
            try:
                self._log(
                    f"[wake-bridge] Connecting to WatchService for endpoint "
                    f"'{self.credentials.endpoint}'..."
                )
                client.connect()
                client.set_timeout(1.0)
                backoff = DEFAULT_RECONNECT_BASE
                self._log("[wake-bridge] Watching for player joins (idle RAM mode).")
                last_ping = self._clock()
                woke = False

                while not self._stop:
                    now = self._clock()
                    if (now - last_ping) >= self.ping_interval_seconds:
                        client.send_ping()
                        last_ping = now
                        # Periodically yield if Paper was started externally.
                        if self.is_server_running() is True:
                            self._log("[wake-bridge] PaperMC started externally; detaching.")
                            client.close(1000, "paper online")
                            break
                    try:
                        opcode, payload = client.recv_message()
                    except socket.timeout:
                        continue

                    if opcode == WS_OP_PING:
                        client.send_pong(payload)
                        continue
                    if opcode == WS_OP_PONG:
                        continue
                    if opcode == WS_OP_CLOSE:
                        self._log("[wake-bridge] WatchService closed the connection.")
                        break
                    if opcode == WS_OP_BINARY:
                        woke = self.handle_watch_response(
                            payload,
                            client.send_binary,
                            lambda: client.close(1000, "waking server"),
                        )
                        if woke:
                            break
                if woke and once:
                    return 0
                if woke:
                    self._sleep(self.poll_interval_seconds)
            except (OSError, ConnectionError, EOFError, ValueError, ssl.SSLError) as exc:
                self._log(f"[wake-bridge] Connection error: {exc}. Retrying in {int(backoff)}s.")
                self._sleep(backoff)
                backoff = min(backoff * 2.0, DEFAULT_RECONNECT_MAX)
            finally:
                client.close(1000, "shutdown")
        return 0


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Lightweight Minekube Connect Wake-on-Join Bridge for PiScaleMC"
    )
    parser.add_argument(
        "--server-dir",
        type=Path,
        default=Path("local-server"),
        help="Path to the Minecraft server directory containing plugins/connect/.",
    )
    parser.add_argument(
        "--watch-url",
        default=os.environ.get("CONNECT_WATCH_URL", DEFAULT_WATCH_URL),
        help="Minekube WatchService WebSocket URL.",
    )
    parser.add_argument(
        "--remote-url",
        default=DEFAULT_REMOTE_URL,
        help="Local PiScaleMC Phone Remote HTTP URL used for status & wake.",
    )
    parser.add_argument(
        "--pin-file",
        type=Path,
        default=None,
        help="Path to .remote-pin (defaults to <server-dir>/plugins/PiScaleMC/.remote-pin).",
    )
    parser.add_argument(
        "--cooldown",
        type=float,
        default=DEFAULT_WAKE_COOLDOWN,
        help="Minimum seconds between wake triggers (default: 90).",
    )
    parser.add_argument(
        "--poll-interval",
        type=float,
        default=DEFAULT_POLL_INTERVAL,
        help="Seconds between PaperMC running checks while detached (default: 10).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Watch and log wake events without starting PaperMC.",
    )
    parser.add_argument(
        "--assume-stopped",
        action="store_true",
        help="Skip polling Phone Remote status (use only with --dry-run testing).",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Exit after the first wake event.",
    )
    parser.add_argument(
        "--lock-file",
        type=Path,
        default=None,
        help="Path to maintenance.lock (defaults to <server-dir>/plugins/PiScaleMC/maintenance.lock).",
    )
    parser.add_argument(
        "--lock",
        action="store_true",
        help="Enable maintenance lock (blocks auto-wake) and exit.",
    )
    parser.add_argument(
        "--unlock",
        action="store_true",
        help="Disable maintenance lock (re-enables auto-wake) and exit.",
    )
    parser.add_argument(
        "--lock-status",
        action="store_true",
        help="Print maintenance lock status and exit.",
    )
    parser.add_argument(
        "--reason",
        default=DEFAULT_MAINTENANCE_MESSAGE,
        help="Optional player-facing message shown while maintenance lock is enabled.",
    )
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    args = build_arg_parser().parse_args(argv)
    server_dir: Path = args.server_dir
    lock_file: Path = (
        args.lock_file
        if args.lock_file is not None
        else default_maintenance_lock_path(server_dir)
    )
    if args.lock and args.unlock:
        print("[wake-bridge] Cannot pass both --lock and --unlock.", file=sys.stderr)
        return 2
    if args.lock:
        res = set_maintenance_lock(lock_file, True, reason=args.reason)
        print(f"[wake-bridge] Maintenance lock ENABLED ({res['lock_path']}): {res['reason']}")
        return 0
    if args.unlock:
        res = set_maintenance_lock(lock_file, False)
        print(f"[wake-bridge] Maintenance lock DISABLED ({res['lock_path']}).")
        return 0
    if args.lock_status:
        locked, reason = read_maintenance_lock(lock_file)
        if locked:
            print(f"[wake-bridge] Maintenance lock is ON ({lock_file}): {reason}")
        else:
            print(f"[wake-bridge] Maintenance lock is OFF ({lock_file}).")
        return 0

    pin_file: Path = (
        args.pin_file
        if args.pin_file is not None
        else server_dir / "plugins" / "PiScaleMC" / ".remote-pin"
    )
    try:
        creds = load_connect_credentials(server_dir)
    except RuntimeError as exc:
        print(f"[wake-bridge] {exc}", file=sys.stderr)
        return 2

    status_checker = (
        (lambda: False)
        if args.assume_stopped
        else make_remote_status_checker(args.remote_url, pin_file)
    )
    wake_cb = make_remote_wake_callback(args.remote_url, pin_file)
    bridge = WakeBridge(
        creds,
        watch_url=args.watch_url,
        is_server_running=status_checker,
        on_wake=wake_cb,
        wake_cooldown_seconds=args.cooldown,
        poll_interval_seconds=args.poll_interval,
        maintenance_lock_path=lock_file,
        dry_run=args.dry_run,
    )

    def _handle_signal(_signum: int, _frame: object) -> None:
        bridge.stop()

    signal.signal(signal.SIGINT, _handle_signal)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_signal)

    return bridge.run(once=args.once)


if __name__ == "__main__":
    raise SystemExit(main())
