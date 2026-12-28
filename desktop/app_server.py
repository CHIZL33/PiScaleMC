#!/usr/bin/env python3
"""PiScaleMC Desktop App Local Backend (zero external dependencies).

Binds strictly to 127.0.0.1 (loopback only) with per-session CSRF token,
Origin / Sec-Fetch-Site validation, strict CSP (script-src 'self', zero
'unsafe-inline'), nosniff, zero shell=True subprocesses, and bounded request
body draining on error responses for clean Windows TCP behavior.

Reuses launcher/manage_server.py and launcher/hardware_protocol.py directly.
"""

from __future__ import annotations

import argparse
import collections
import hmac
import ipaddress
import json
import os
import secrets
import shutil
import subprocess
import sys
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Deque, Dict, List, Optional, Sequence, Tuple
from urllib.parse import parse_qs, urlparse

DESKTOP_DIR = Path(__file__).resolve().parent
REPO_ROOT = DESKTOP_DIR.parent
LAUNCHER_DIR = REPO_ROOT / "launcher"
UI_DIR = DESKTOP_DIR / "ui"

if str(LAUNCHER_DIR) not in sys.path:
    sys.path.insert(0, str(LAUNCHER_DIR))

import hardware_protocol as hp  # noqa: E402
import manage_server as ms  # noqa: E402

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8790
MAX_REQUEST_BODY_BYTES = 65536
CONSOLE_RING_MAX = 2000
MAX_CMD_LENGTH = 256

CSP_HEADER = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self'; "
    "img-src 'self' data:; "
    "connect-src 'self'; "
    "font-src 'self'; "
    "frame-ancestors 'none'; "
    "base-uri 'none'; "
    "form-action 'self'"
)

ALLOWLISTED_BOOL_KEYS = frozenset({
    "pvp",
    "white-list",
    "online-mode",
    "allow-flight",
    "spawn-animals",
    "spawn-monsters",
    "enable-command-block",
    "hardcore",
})
ALLOWLISTED_INT_KEYS: Dict[str, Tuple[int, int]] = {
    "max-players": (1, 500),
    "view-distance": (2, 32),
    "simulation-distance": (2, 32),
    "server-port": (1, 65535),
}
ALLOWLISTED_ENUM_KEYS: Dict[str, frozenset[str]] = {
    "difficulty": frozenset({"peaceful", "easy", "normal", "hard"}),
    "gamemode": frozenset({"survival", "creative", "adventure", "spectator"}),
}
ALLOWLISTED_STR_KEYS = frozenset({"motd", "level-name"})
ALL_SETTINGS_KEYS = (
    ALLOWLISTED_BOOL_KEYS
    | frozenset(ALLOWLISTED_INT_KEYS.keys())
    | frozenset(ALLOWLISTED_ENUM_KEYS.keys())
    | ALLOWLISTED_STR_KEYS
)


def is_loopback_host(host: str) -> bool:
    cleaned = host.strip().lower()
    if cleaned == "localhost":
        return True
    try:
        return ipaddress.ip_address(cleaned).is_loopback
    except ValueError:
        return False


def validate_setting_value(key: str, raw_value: Any) -> str:
    if key not in ALL_SETTINGS_KEYS:
        raise ValueError(f"Setting {key!r} is not editable via the Desktop App.")
    val = str(raw_value).strip()
    if "\r" in val or "\n" in val or "\x00" in val:
        raise ValueError(f"Setting {key!r} cannot contain control characters.")
    if key in ALLOWLISTED_BOOL_KEYS:
        low = val.lower()
        if low not in ("true", "false"):
            raise ValueError(f"Setting {key!r} must be 'true' or 'false'.")
        return low
    if key in ALLOWLISTED_INT_KEYS:
        lo, hi = ALLOWLISTED_INT_KEYS[key]
        if not val.isdigit() or not (lo <= int(val) <= hi):
            raise ValueError(f"Setting {key!r} must be an integer between {lo} and {hi}.")
        return str(int(val))
    if key in ALLOWLISTED_ENUM_KEYS:
        low = val.lower()
        if low not in ALLOWLISTED_ENUM_KEYS[key]:
            allowed = ", ".join(sorted(ALLOWLISTED_ENUM_KEYS[key]))
            raise ValueError(f"Setting {key!r} must be one of: {allowed}.")
        return low
    if key == "motd":
        return val[:200]
    if key == "level-name":
        safe = Path(val).name.strip()
        if not safe or safe in (".", ".."):
            raise ValueError("level-name must be a valid directory name.")
        return safe
    return val


def sanitize_console_command(raw_cmd: str) -> str:
    cmd = raw_cmd.strip()
    if not cmd:
        raise ValueError("Command cannot be empty.")
    if len(cmd) > MAX_CMD_LENGTH:
        raise ValueError(f"Command exceeds maximum length ({MAX_CMD_LENGTH} chars).")
    if any(ch in cmd for ch in ("\r", "\n", "\x00")):
        raise ValueError("Command cannot contain newlines or NUL bytes.")
    return cmd


class ConsoleBuffer:
    """Thread-safe monotonic ring buffer for stdout/stderr lines."""

    def __init__(self, maxlen: int = CONSOLE_RING_MAX) -> None:
        self._lock = threading.Lock()
        self._lines: Deque[Dict[str, Any]] = collections.deque(maxlen=maxlen)
        self._next_seq = 1

    def append(self, text: str, stream: str = "stdout") -> int:
        with self._lock:
            seq = self._next_seq
            self._next_seq += 1
            self._lines.append({
                "seq": seq,
                "ts": time.strftime("%H:%M:%S"),
                "stream": stream,
                "line": text.rstrip("\r\n"),
            })
            return seq

    def since(self, seq: int = 0) -> Tuple[List[Dict[str, Any]], int]:
        with self._lock:
            items = [item for item in self._lines if item["seq"] > seq]
            return items, self._next_seq - 1


class ProcessManager:
    """Manages a single child process (Minecraft server OR sleep proxy)."""

    def __init__(self, server_dir: Path) -> None:
        self.server_dir = server_dir
        self._lock = threading.Lock()
        self._proc: Optional[subprocess.Popen[str]] = None
        self._mode: str = "idle"
        self._started_at: Optional[float] = None
        self._exit_code: Optional[int] = None
        self._wake_pending: bool = False
        self.console = ConsoleBuffer()

    def _refresh_locked(self) -> Optional[bool]:
        """Poll child process; return True if a sleep-proxy wake handoff should start the server."""
        should_wake = False
        if self._proc is not None:
            rc = self._proc.poll()
            if rc is not None:
                prev_mode = self._mode
                wake_flag = self._wake_pending
                self._exit_code = int(rc)
                self.console.append(f"[desktop] {prev_mode} exited with code {rc}", stream="system")
                self._proc = None
                self._mode = "idle"
                self._started_at = None
                self._wake_pending = False
                if prev_mode == "sleep-proxy" and wake_flag and rc == 0:
                    should_wake = True
        return should_wake

    def status(self) -> Dict[str, Any]:
        should_wake = False
        with self._lock:
            should_wake = bool(self._refresh_locked())
            if not should_wake:
                running = self._proc is not None
                uptime_sec = int(time.monotonic() - self._started_at) if (running and self._started_at is not None) else 0
                return {
                    "running": running,
                    "mode": self._mode,
                    "pid": self._proc.pid if running and self._proc is not None else None,
                    "uptime_sec": uptime_sec,
                    "last_exit_code": self._exit_code,
                }
        self._handle_sleep_proxy_wake()
        with self._lock:
            self._refresh_locked()
            running = self._proc is not None
            uptime_sec = int(time.monotonic() - self._started_at) if (running and self._started_at is not None) else 0
            return {
                "running": running,
                "mode": self._mode,
                "pid": self._proc.pid if running and self._proc is not None else None,
                "uptime_sec": uptime_sec,
                "last_exit_code": self._exit_code,
            }

    def _handle_sleep_proxy_wake(self) -> None:
        self.console.append("[desktop] Sleep proxy wake received — starting Minecraft server...", stream="system")
        try:
            self.start_server()
        except (FileNotFoundError, RuntimeError, OSError) as exc:
            self.console.append(f"[desktop] Auto-wake failed: {exc}", stream="stderr")

    def _reader_loop(self, proc: subprocess.Popen[str], pipe: Any, stream: str) -> None:
        should_wake = False
        try:
            for line in iter(pipe.readline, ""):
                if not line:
                    break
                if "[PiScaleMC SleepProxy] Wake triggered by " in line:
                    with self._lock:
                        if self._proc is proc and self._mode == "sleep-proxy":
                            self._wake_pending = True
                self.console.append(line, stream=stream)
        except Exception:
            pass
        finally:
            try:
                pipe.close()
            except OSError:
                pass
            with self._lock:
                if self._proc is proc:
                    should_wake = bool(self._refresh_locked())
        if should_wake:
            self._handle_sleep_proxy_wake()

    def _spawn_locked(self, cmd: List[str], cwd: Path, mode: str) -> Dict[str, Any]:
        self._refresh_locked()
        if self._proc is not None:
            raise RuntimeError(f"Already running ({self._mode}, pid={self._proc.pid}). Stop it first.")
        proc = subprocess.Popen(
            cmd,
            cwd=str(cwd),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            shell=False,
        )
        self._proc = proc
        self._mode = mode
        self._started_at = time.monotonic()
        self._exit_code = None
        self.console.append(f"[desktop] Started {mode} (pid={proc.pid})", stream="system")
        if proc.stdout is not None:
            threading.Thread(target=self._reader_loop, args=(proc, proc.stdout, "stdout"), daemon=True).start()
        if proc.stderr is not None:
            threading.Thread(target=self._reader_loop, args=(proc, proc.stderr, "stderr"), daemon=True).start()
        return {
            "running": True,
            "mode": mode,
            "pid": proc.pid,
            "uptime_sec": 0,
            "last_exit_code": None,
        }

    def start_server(self) -> Dict[str, Any]:
        jar = self.server_dir / "server.jar"
        if not jar.is_file():
            raise FileNotFoundError(
                f"server.jar not found in {self.server_dir}. Place server.jar there or run setup first."
            )
        java_bin = shutil.which("java")
        if not java_bin:
            raise RuntimeError("Java 21 not found in PATH.")
        hw = ms.get_hardware_info(self.server_dir)
        heap = hw["recommended_heap"] if hw["recommended_heap"] != "unknown" else "2G"
        cmd = [
            java_bin,
            f"-Xms{heap}",
            f"-Xmx{heap}",
            "-XX:+UseG1GC",
            "-XX:+ParallelRefProcEnabled",
            "-XX:MaxGCPauseMillis=200",
            "-XX:+DisableExplicitGC",
            "-jar",
            "server.jar",
            "nogui",
        ]
        with self._lock:
            return self._spawn_locked(cmd, cwd=self.server_dir, mode="server")

    def start_sleep_proxy(self, port: int = 25565, bedrock_port: Optional[int] = 19132) -> Dict[str, Any]:
        if not (1 <= port <= 65535):
            raise ValueError(f"Java TCP port must be between 1 and 65535 (got {port}).")
        if bedrock_port is not None and not (1 <= bedrock_port <= 65535):
            raise ValueError(f"Bedrock UDP port must be between 1 and 65535 (got {bedrock_port}).")
        proxy_script = LAUNCHER_DIR / "sleep_proxy.py"
        if not proxy_script.is_file():
            raise FileNotFoundError("launcher/sleep_proxy.py not found.")
        cmd = [sys.executable, str(proxy_script), "--port", str(port)]
        if bedrock_port is not None:
            cmd.extend(["--bedrock-port", str(bedrock_port)])
        with self._lock:
            self._wake_pending = False
            return self._spawn_locked(cmd, cwd=REPO_ROOT, mode="sleep-proxy")

    def send_command(self, raw_cmd: str) -> str:
        cmd = sanitize_console_command(raw_cmd)
        with self._lock:
            self._refresh_locked()
            if self._proc is None or self._mode != "server" or self._proc.stdin is None:
                raise RuntimeError("Server is not running.")
            try:
                self._proc.stdin.write(cmd + "\n")
                self._proc.stdin.flush()
            except OSError as exc:
                raise RuntimeError(f"Failed to send command: {exc}") from exc
        self.console.append(f"> {cmd}", stream="stdin")
        return cmd

    def stop(self, timeout: float = 8.0) -> Dict[str, Any]:
        with self._lock:
            self._refresh_locked()
            proc = self._proc
            mode = self._mode
        if proc is None:
            return self.status()
        if mode == "server" and proc.stdin is not None:
            try:
                proc.stdin.write("stop\n")
                proc.stdin.flush()
            except OSError:
                pass
        else:
            try:
                proc.terminate()
            except OSError:
                pass
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            try:
                proc.terminate()
                proc.wait(timeout=3.0)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    proc.kill()
                except OSError:
                    pass
        with self._lock:
            self._refresh_locked()
        return self.status()


def read_telemetry(telemetry_path: Path) -> Optional[Dict[str, Any]]:
    if not telemetry_path.is_file():
        return None
    try:
        loaded = json.loads(telemetry_path.read_text(encoding="utf-8", errors="replace"))
        return loaded if isinstance(loaded, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def list_backups(server_dir: Path) -> Dict[str, List[Dict[str, Any]]]:
    def _scan(directory: Path, pattern: str) -> List[Dict[str, Any]]:
        if not directory.is_dir():
            return []
        entries: List[Dict[str, Any]] = []
        for p in sorted(directory.glob(pattern), key=lambda f: f.stat().st_mtime, reverse=True):
            if not p.is_file():
                continue
            st = p.stat()
            entries.append({
                "name": p.name,
                "size_bytes": int(st.st_size),
                "modified_ts": int(st.st_mtime),
            })
        return entries

    return {
        "archives": _scan(server_dir / "backups", "*"),
        "manifests": _scan(server_dir / "plugins" / "PiScaleMC" / "delta-manifests", "*.psdm"),
    }


def default_backup_runner(server_dir: Path) -> Tuple[bool, str]:
    script = REPO_ROOT / "tools" / "delta-prune" / "delta_prune.py"
    if not script.is_file():
        return False, "delta_prune.py not found in tools/delta-prune/."
    _, props = ms.read_properties(server_dir / "server.properties")
    safe_world = Path(props.get("level-name", "world").strip() or "world").name or "world"
    manifest = server_dir / "plugins" / "PiScaleMC" / "delta-manifests" / f"{safe_world}.psdm"
    regions = server_dir / safe_world / "region"
    if not manifest.is_file() or not regions.is_dir():
        return (
            False,
            f"Delta manifest ({manifest.name}) or {safe_world}/region not found. Run a server flush first.",
        )
    backup_dir = server_dir / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    ts = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    output_archive = backup_dir / f"delta-{ts}.tar.gz"
    proc = subprocess.run(
        [
            sys.executable,
            str(script),
            "pack",
            "--manifest",
            str(manifest),
            "--regions",
            str(regions),
            "--output",
            str(output_archive),
        ],
        shell=False,
        capture_output=True,
        text=True,
        timeout=120,
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()[:200]
        return False, f"Backup failed (exit {proc.returncode}): {detail}"
    return True, f"Created {output_archive.name}"


class AppState:
    def __init__(
        self,
        server_dir: Path,
        csrf_token: Optional[str] = None,
        backup_runner: Optional[Callable[[Path], Tuple[bool, str]]] = None,
        probe_runner: Optional[Callable[..., Dict[str, Any]]] = None,
    ) -> None:
        self.server_dir = server_dir
        self.csrf_token = csrf_token or secrets.token_urlsafe(24)
        self._csrf_bytes = self.csrf_token.encode("utf-8")
        self.backup_runner = backup_runner or default_backup_runner
        self.backup_lock = threading.Lock()
        self.probe_runner = probe_runner or hp.detect_and_select
        self.procs = ProcessManager(server_dir)
        self._last_protocol: Optional[Dict[str, Any]] = None
        self._cached_hw: Optional[Dict[str, Any]] = None
        self._cached_hw_at: float = 0.0
        self._cached_tunnel: Optional[Dict[str, Any]] = None
        self._cached_tunnel_at: float = 0.0
        self.cache_ttl_seconds: float = 60.0
        self.allowed_hosts: frozenset[str] = frozenset()

    def set_bound_port(self, port: int) -> None:
        self.allowed_hosts = frozenset({
            f"127.0.0.1:{port}",
            f"localhost:{port}",
            f"[::1]:{port}",
        })

    def is_allowed_host_header(self, host_header: Optional[str]) -> bool:
        if not self.allowed_hosts:
            return True
        if not host_header:
            return False
        return str(host_header).strip().lower() in self.allowed_hosts

    def verify_csrf(self, candidate: str) -> bool:
        return bool(candidate) and hmac.compare_digest(candidate.encode("utf-8"), self._csrf_bytes)

    def get_cached_hardware_info(self, refresh: bool = False) -> Dict[str, Any]:
        now = time.monotonic()
        if refresh or self._cached_hw is None or (now - self._cached_hw_at) >= self.cache_ttl_seconds:
            self._cached_hw = ms.get_hardware_info(self.server_dir)
            self._cached_hw_at = now
        return self._cached_hw

    def get_cached_tunnel_info(self, refresh: bool = False) -> Dict[str, Any]:
        now = time.monotonic()
        if refresh or self._cached_tunnel is None or (now - self._cached_tunnel_at) >= self.cache_ttl_seconds:
            self._cached_tunnel = ms.get_playit_tunnel_info()
            self._cached_tunnel_at = now
        return self._cached_tunnel

    def get_hardware_summary(self, probe: bool = False) -> Dict[str, Any]:
        if probe or self._last_protocol is None:
            proto = self.probe_runner(
                server_dir=self.server_dir,
                probe_io=probe,
                probe_cpu=probe,
            )
            self._last_protocol = proto
        return self._last_protocol

    def get_overview(self) -> Dict[str, Any]:
        hw = self.get_cached_hardware_info(refresh=False)
        proto = self.get_hardware_summary(probe=False)
        _, props = ms.read_properties(self.server_dir / "server.properties")
        telemetry_path = self.server_dir / "plugins" / "PiScaleMC" / "telemetry.json"
        playit = self.get_cached_tunnel_info(refresh=False)
        return {
            "server_dir": str(self.server_dir),
            "jar_exists": (self.server_dir / "server.jar").is_file(),
            "eula_accepted": self._is_eula_accepted(),
            "process": self.procs.status(),
            "telemetry": read_telemetry(telemetry_path),
            "hardware": hw,
            "protocol": proto,
            "tunnel": {
                "installed": playit["installed"],
                "playit_bin": playit["playit_bin"],
                "os": playit["os"],
            },
            "properties": {
                "motd": props.get("motd"),
                "max-players": props.get("max-players"),
                "view-distance": props.get("view-distance"),
                "simulation-distance": props.get("simulation-distance"),
                "difficulty": props.get("difficulty"),
                "pvp": props.get("pvp"),
                "white-list": props.get("white-list"),
                "server-port": props.get("server-port", "25565"),
            },
        }

    def _is_eula_accepted(self) -> bool:
        eula = self.server_dir / "eula.txt"
        if not eula.is_file():
            return False
        text = eula.read_text(encoding="utf-8", errors="replace").lower()
        return "eula=true" in text


def _check_same_origin(headers: Any) -> bool:
    sec_fetch_site = headers.get("Sec-Fetch-Site")
    if sec_fetch_site and str(sec_fetch_site).strip().lower() not in ("same-origin", "none"):
        return False
    origin = headers.get("Origin")
    if origin:
        host = str(headers.get("Host") or "").strip().lower()
        parsed = urlparse(str(origin).strip())
        if parsed.scheme not in ("http", "https") or not host:
            return False
        if parsed.netloc.lower() != host:
            return False
    return True


def make_handler(state: AppState) -> type[BaseHTTPRequestHandler]:
    class DesktopRequestHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_security_headers(self) -> None:
            self.send_header("Content-Security-Policy", CSP_HEADER)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Cache-Control", "no-store")

        def _send_bytes(self, status: int, content_type: str, body: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self._send_security_headers()
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, status: int, payload: Dict[str, Any]) -> None:
            self._send_bytes(status, "application/json; charset=utf-8", json.dumps(payload).encode("utf-8"))

        def _drain_request_body(self) -> None:
            """Drain bounded POST body so Windows clients read 403/401 JSON cleanly instead of RST."""
            length_raw = self.headers.get("Content-Length", "0")
            try:
                length = int(length_raw)
            except ValueError:
                return
            if 0 < length <= MAX_REQUEST_BODY_BYTES:
                self.rfile.read(length)

        def _read_json_body(self) -> Optional[Dict[str, Any]]:
            length_raw = self.headers.get("Content-Length", "0")
            try:
                length = int(length_raw)
            except ValueError:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid Content-Length."})
                return None
            if length < 0 or length > MAX_REQUEST_BODY_BYTES:
                self._send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "Request body too large."})
                return None
            if length == 0:
                return {}
            raw = self.rfile.read(length)
            try:
                data = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid JSON body."})
                return None
            if not isinstance(data, dict):
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "JSON object required."})
                return None
            return data

        def _serve_index(self) -> None:
            index_path = UI_DIR / "index.html"
            if not index_path.is_file():
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "UI assets missing."})
                return
            html = index_path.read_text(encoding="utf-8")
            html = html.replace("__PISCALEMC_CSRF__", state.csrf_token)
            self._send_bytes(HTTPStatus.OK, "text/html; charset=utf-8", html.encode("utf-8"))

        def _serve_static(self, filename: str, content_type: str) -> None:
            asset = UI_DIR / filename
            if not asset.is_file():
                self._send_json(HTTPStatus.NOT_FOUND, {"error": f"{filename} missing."})
                return
            self._send_bytes(HTTPStatus.OK, content_type, asset.read_bytes())

        def do_GET(self) -> None:  # noqa: N802
            if not state.is_allowed_host_header(self.headers.get("Host")):
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "Invalid Host header."})
                return
            parsed = urlparse(self.path)
            path = parsed.path
            if path == "/":
                self._serve_index()
                return
            if path == "/app.css":
                self._serve_static("app.css", "text/css; charset=utf-8")
                return
            if path == "/app.js":
                self._serve_static("app.js", "application/javascript; charset=utf-8")
                return
            if path == "/api/overview":
                self._send_json(HTTPStatus.OK, state.get_overview())
                return
            if path == "/api/console":
                qs = parse_qs(parsed.query)
                since_raw = (qs.get("since") or ["0"])[0]
                since = int(since_raw) if since_raw.isdigit() else 0
                lines, last_seq = state.procs.console.since(since)
                self._send_json(HTTPStatus.OK, {
                    "lines": lines,
                    "last_seq": last_seq,
                    "process": state.procs.status(),
                })
                return
            if path == "/api/settings":
                _, props = ms.read_properties(state.server_dir / "server.properties")
                filtered = {k: props.get(k, "") for k in sorted(ALL_SETTINGS_KEYS)}
                self._send_json(HTTPStatus.OK, {
                    "properties": filtered,
                    "path": str(state.server_dir / "server.properties"),
                })
                return
            if path == "/api/players":
                ops = ms._load_json_list(state.server_dir / "ops.json")
                wl = ms._load_json_list(state.server_dir / "whitelist.json")
                self._send_json(HTTPStatus.OK, {"ops": ops, "whitelist": wl})
                return
            if path == "/api/backups":
                self._send_json(HTTPStatus.OK, list_backups(state.server_dir))
                return
            if path == "/api/tunnel":
                self._send_json(HTTPStatus.OK, state.get_cached_tunnel_info(refresh=True))
                return
            if path == "/api/guides":
                guides = [{"key": k, "title": v[0], "body": v[1]} for k, v in ms.TUTORIALS.items()]
                self._send_json(HTTPStatus.OK, {"guides": guides})
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found."})

        def do_POST(self) -> None:  # noqa: N802
            path = urlparse(self.path).path
            if not state.is_allowed_host_header(self.headers.get("Host")):
                self._drain_request_body()
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "Invalid Host header."})
                return
            if not _check_same_origin(self.headers):
                self._drain_request_body()
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "Cross-origin POST rejected."})
                return
            csrf = str(self.headers.get("X-PiScale-CSRF") or "").strip()
            if not state.verify_csrf(csrf):
                self._drain_request_body()
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "Invalid or missing CSRF token."})
                return

            if path == "/api/server/start":
                self._drain_request_body()
                try:
                    proc_info = state.procs.start_server()
                except (FileNotFoundError, RuntimeError, OSError) as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                self._send_json(HTTPStatus.OK, {"process": proc_info})
                return

            if path == "/api/server/sleep-proxy":
                body = self._read_json_body()
                if body is None:
                    return
                port_raw = body.get("port", 25565)
                if not isinstance(port_raw, (int, str)) or not str(port_raw).isdigit():
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid Java TCP port."})
                    return
                port = int(port_raw)
                bp_raw = body.get("bedrock_port", 19132)
                if bp_raw in (None, "", 0, "0"):
                    bedrock_port: Optional[int] = None
                elif isinstance(bp_raw, (int, str)) and str(bp_raw).isdigit():
                    bedrock_port = int(bp_raw)
                else:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid Bedrock UDP port."})
                    return
                try:
                    proc_info = state.procs.start_sleep_proxy(port=port, bedrock_port=bedrock_port)
                except (ValueError, FileNotFoundError, RuntimeError, OSError) as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                self._send_json(HTTPStatus.OK, {"process": proc_info})
                return

            if path == "/api/server/stop":
                self._drain_request_body()
                self._send_json(HTTPStatus.OK, {"process": state.procs.stop()})
                return

            if path == "/api/console/cmd":
                body = self._read_json_body()
                if body is None:
                    return
                try:
                    sent = state.procs.send_command(str(body.get("command", "")))
                except (ValueError, RuntimeError) as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                self._send_json(HTTPStatus.OK, {"sent": sent})
                return

            if path == "/api/settings":
                body = self._read_json_body()
                if body is None:
                    return
                raw_updates = body.get("updates")
                if not isinstance(raw_updates, dict) or not raw_updates:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Expected non-empty 'updates' object."})
                    return
                clean_updates: Dict[str, str] = {}
                try:
                    for k, v in raw_updates.items():
                        clean_updates[str(k)] = validate_setting_value(str(k), v)
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                props = ms.update_properties(state.server_dir / "server.properties", clean_updates)
                filtered = {k: props.get(k, "") for k in sorted(ALL_SETTINGS_KEYS)}
                self._send_json(HTTPStatus.OK, {"updated": clean_updates, "properties": filtered})
                return

            if path in (
                "/api/players/op",
                "/api/players/deop",
                "/api/players/whitelist-add",
                "/api/players/whitelist-remove",
            ):
                body = self._read_json_body()
                if body is None:
                    return
                name = str(body.get("name", ""))
                ops_path = state.server_dir / "ops.json"
                wl_path = state.server_dir / "whitelist.json"
                try:
                    if path == "/api/players/op":
                        level = int(body.get("level", 4))
                        ms.set_op_entry(ops_path, name, level=level)
                    elif path == "/api/players/deop":
                        ms.remove_op_entry(ops_path, name)
                    elif path == "/api/players/whitelist-add":
                        ms.add_whitelist_entry(wl_path, name)
                    elif path == "/api/players/whitelist-remove":
                        ms.remove_whitelist_entry(wl_path, name)
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                self._send_json(HTTPStatus.OK, {
                    "ops": ms._load_json_list(ops_path),
                    "whitelist": ms._load_json_list(wl_path),
                })
                return

            if path == "/api/hardware/probe":
                self._drain_request_body()
                proto = state.get_hardware_summary(probe=True)
                hw = state.get_cached_hardware_info(refresh=True)
                self._send_json(HTTPStatus.OK, {"hardware": hw, "protocol": proto})
                return

            if path == "/api/hardware/apply":
                self._drain_request_body()
                proto = state.get_hardware_summary(probe=False)
                props = hp.apply_protocol_to_properties(state.server_dir, proto)
                self._send_json(HTTPStatus.OK, {"applied": proto["name"], "properties": props})
                return

            if path == "/api/backups/run":
                self._drain_request_body()
                if not state.backup_lock.acquire(blocking=False):
                    self._send_json(HTTPStatus.CONFLICT, {"error": "Backup already in progress."})
                    return
                try:
                    ok, message = state.backup_runner(state.server_dir)
                except (OSError, subprocess.TimeoutExpired) as exc:
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})
                    return
                finally:
                    state.backup_lock.release()
                if not ok:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": message})
                    return
                self._send_json(HTTPStatus.OK, {"ok": True, "message": message, "backups": list_backups(state.server_dir)})
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found."})

    return DesktopRequestHandler


def create_server(
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    server_dir: Optional[Path] = None,
    csrf_token: Optional[str] = None,
    backup_runner: Optional[Callable[[Path], Tuple[bool, str]]] = None,
    probe_runner: Optional[Callable[..., Dict[str, Any]]] = None,
) -> Tuple[ThreadingHTTPServer, AppState]:
    if not is_loopback_host(host):
        raise ValueError(f"Desktop App refuses non-loopback bind address {host!r}.")
    resolved_dir = server_dir or ms.default_server_dir()
    state = AppState(
        server_dir=resolved_dir,
        csrf_token=csrf_token,
        backup_runner=backup_runner,
        probe_runner=probe_runner,
    )
    httpd = ThreadingHTTPServer((host, port), make_handler(state))
    state.set_bound_port(int(httpd.server_address[1]))
    return httpd, state


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="PiScaleMC Desktop App Local Server")
    parser.add_argument("--host", default=DEFAULT_HOST, help="Loopback bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"HTTP port (default: {DEFAULT_PORT}, 0=auto)")
    parser.add_argument("--server-dir", type=Path, default=None, help="Minecraft server directory")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        httpd, state = create_server(host=args.host, port=args.port, server_dir=args.server_dir)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    host, port = httpd.server_address[0], httpd.server_address[1]
    print(f"[PiScaleMC Desktop] Listening on http://{host}:{port}/ (server_dir={state.server_dir})", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        state.procs.stop(timeout=5.0)
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
