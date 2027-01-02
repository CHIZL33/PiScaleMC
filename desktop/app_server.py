#!/usr/bin/env python3
"""PiScaleMC Desktop App Local Backend (zero external dependencies).

Binds strictly to 127.0.0.1 (loopback only) with per-session CSRF token,
Origin / Sec-Fetch-Site validation, strict CSP (script-src 'self', zero
'unsafe-inline'), nosniff, zero shell=True subprocesses, and bounded request
body draining on error responses for clean Windows TCP behavior.

Reuses launcher/manage_server.py, launcher/hardware_protocol.py,
launcher/process_runner.py, launcher/addon_manager.py, and
desktop/background_remote.py directly.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import hmac
import ipaddress
import json
import re
import secrets
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
from urllib.parse import parse_qs, urlparse

DESKTOP_DIR = Path(__file__).resolve().parent
REPO_ROOT = DESKTOP_DIR.parent
LAUNCHER_DIR = REPO_ROOT / "launcher"
UI_DIR = DESKTOP_DIR / "ui"

for _p in (LAUNCHER_DIR, DESKTOP_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import addon_manager as am  # noqa: E402
import admin_panel as ap  # noqa: E402
import background_remote as bg  # noqa: E402
import domain_dns as dd  # noqa: E402
import hardware_protocol as hp  # noqa: E402
import manage_server as ms  # noqa: E402
import minekube_wake_bridge as mwb  # noqa: E402
import public_share as ps  # noqa: E402
from process_runner import (  # noqa: E402
    CONSOLE_RING_MAX,
    MAX_CMD_LENGTH,
    ConsoleBuffer,
    ProcessManager,
    sanitize_console_command,
)

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8790
MAX_REQUEST_BODY_BYTES = 65536
DEFAULT_IDLE_SHUTOFF_MINUTES = 60
MAX_IDLE_SHUTOFF_MINUTES = 240
MAX_ADDON_UPLOAD_BODY_BYTES = 45 * 1024 * 1024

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


ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*m")
LOG_TS_RE = re.compile(r"^\[(\d{2}:\d{2}:\d{2})[^\]]*\]")


def _tail_latest_log(
    server_dir: Path,
    since: int,
    max_lines: int = 200,
) -> Tuple[List[Dict[str, Any]], int, bool]:
    """Tail logs/latest.log for processes managed outside Desktop App."""
    log_path = server_dir / "logs" / "latest.log"
    if not log_path.is_file():
        return [], 0, False
    try:
        text = log_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return [], 0, False
    if not text:
        return [], 0, False
    raw_lines = text.splitlines()
    total = len(raw_lines)
    if total == 0:
        return [], 0, False
    if since > total:
        reset = True
        start_idx = max(0, total - max_lines)
    elif since <= 0:
        reset = False
        start_idx = max(0, total - max_lines)
    else:
        reset = False
        start_idx = max(since, total - max_lines)
    entries: List[Dict[str, Any]] = []
    for idx in range(start_idx, total):
        clean_line = ANSI_ESCAPE_RE.sub("", raw_lines[idx])
        m = LOG_TS_RE.match(clean_line)
        ts = m.group(1) if m else ""
        stream = "stderr" if ("ERROR]" in clean_line or "WARN]" in clean_line) else "stdout"
        entries.append({
            "seq": idx + 1,
            "ts": ts,
            "stream": stream,
            "line": clean_line,
        })
    return entries, total, reset


def read_telemetry(telemetry_path: Path) -> Optional[Dict[str, Any]]:
    if not telemetry_path.is_file():
        return None
    try:
        loaded = json.loads(telemetry_path.read_text(encoding="utf-8", errors="replace"))
        if not isinstance(loaded, dict):
            return None
        if "players_online" not in loaded and "online_players" in loaded:
            loaded["players_online"] = loaded["online_players"]
        jvm_mb = loaded.get("jvm_mb")
        if isinstance(jvm_mb, dict):
            if loaded.get("memory_used_mb") is None and jvm_mb.get("used") is not None:
                loaded["memory_used_mb"] = jvm_mb.get("used")
            if loaded.get("memory_max_mb") is None:
                mem_max = jvm_mb.get("max")
                if not mem_max:
                    mem_max = jvm_mb.get("total")
                if mem_max is not None:
                    loaded["memory_max_mb"] = mem_max
        return loaded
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


def read_idle_shutoff_minutes(server_dir: Path) -> int:
    cfg = server_dir / "plugins" / "PiScaleMC" / "auto-shutoff.json"
    if not cfg.is_file():
        return DEFAULT_IDLE_SHUTOFF_MINUTES
    try:
        loaded = json.loads(cfg.read_text(encoding="utf-8", errors="replace"))
        val = loaded.get("idle_shutoff_minutes")
        if isinstance(val, int) and not isinstance(val, bool) and 0 <= val <= MAX_IDLE_SHUTOFF_MINUTES:
            return val
    except (OSError, json.JSONDecodeError):
        pass
    return DEFAULT_IDLE_SHUTOFF_MINUTES


def write_idle_shutoff_minutes(server_dir: Path, minutes: int) -> int:
    if isinstance(minutes, bool) or not isinstance(minutes, int) or not (0 <= minutes <= MAX_IDLE_SHUTOFF_MINUTES):
        raise ValueError(f"minutes must be an integer between 0 and {MAX_IDLE_SHUTOFF_MINUTES}.")
    cfg = server_dir / "plugins" / "PiScaleMC" / "auto-shutoff.json"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    tmp = cfg.with_suffix(".json.tmp")
    tmp.write_text(json.dumps({"idle_shutoff_minutes": minutes}, indent=2) + "\n", encoding="utf-8", newline="\n")
    tmp.replace(cfg)
    return minutes


def _call_phone_remote(
    server_dir: Path,
    method: str,
    endpoint: str,
    payload: Optional[Dict[str, Any]] = None,
    timeout: float = 2.0,
) -> Optional[Dict[str, Any]]:
    """Proxy status/power calls to the local Phone Remote daemon if running."""
    rem = bg.get_remote_status(server_dir)
    if not rem.get("running") or not rem.get("pin"):
        return None
    port = int(rem.get("port", bg.DEFAULT_REMOTE_PORT))
    url = f"http://127.0.0.1:{port}{endpoint}"
    headers = {"X-PiScale-PIN": str(rem["pin"])}
    data: Optional[bytes] = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            loaded = json.loads(resp.read().decode("utf-8"))
            return loaded if isinstance(loaded, dict) else None
    except urllib.error.HTTPError as exc:
        try:
            body = json.loads(exc.read().decode("utf-8", errors="replace"))
            if isinstance(body, dict) and "error" in body:
                raise RuntimeError(str(body["error"])) from exc
        except (ValueError, json.JSONDecodeError):
            pass
        return None
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError):
        return None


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
        self.procs = ProcessManager(server_dir, idle_hibernate_minutes=read_idle_shutoff_minutes(server_dir))
        self.playit = ps.PlayitAgentManager(server_dir)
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
            self._cached_tunnel = ms.get_playit_tunnel_info(server_dir=self.server_dir)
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

    def get_process_status(self) -> Dict[str, Any]:
        local = self.procs.status()
        if local.get("running"):
            return local
        try:
            remote_data = _call_phone_remote(self.server_dir, "GET", "/api/status", timeout=1.5)
        except RuntimeError:
            remote_data = None
        if isinstance(remote_data, dict) and isinstance(remote_data.get("process"), dict):
            proc = dict(remote_data["process"])
            proc["managed_by"] = "phone-remote"
            return proc
        return local

    def get_overview(self) -> Dict[str, Any]:
        hw = self.get_cached_hardware_info(refresh=False)
        proto = self.get_hardware_summary(probe=False)
        _, props = ms.read_properties(self.server_dir / "server.properties")
        telemetry_path = self.server_dir / "plugins" / "PiScaleMC" / "telemetry.json"
        playit = self.get_cached_tunnel_info(refresh=False)
        return {
            "server_dir": str(self.server_dir),
            "jar_exists": (self.server_dir / "server.jar").is_file() or (self.server_dir / "fabric-server-launch.jar").is_file(),
            "eula_accepted": self._is_eula_accepted(),
            "process": self.get_process_status(),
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
        protocol_version = "HTTP/1.1"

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
            try:
                if body:
                    self.wfile.write(body)
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                return

        def _send_json(self, status: int, payload: Dict[str, Any]) -> None:
            self._send_bytes(status, "application/json; charset=utf-8", json.dumps(payload).encode("utf-8"))

        def _drain_request_body(self, max_bytes: int = MAX_REQUEST_BODY_BYTES) -> None:
            """Drain bounded POST body so Windows clients read 403/401 JSON cleanly instead of RST."""
            length_raw = self.headers.get("Content-Length", "0")
            try:
                length = int(length_raw)
            except ValueError:
                return
            if 0 < length <= max_bytes:
                self.rfile.read(length)

        def _read_json_body(self, max_bytes: int = MAX_REQUEST_BODY_BYTES) -> Optional[Dict[str, Any]]:
            length_raw = self.headers.get("Content-Length", "0")
            try:
                length = int(length_raw)
            except ValueError:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid Content-Length."})
                return None
            if length < 0 or length > max_bytes:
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
            if path == "/favicon.ico":
                self.send_response(HTTPStatus.NO_CONTENT)
                self.send_header("Content-Length", "0")
                self._send_security_headers()
                self.end_headers()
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
                proc_status = state.get_process_status()
                reset = False
                if (
                    not state.procs.status().get("running")
                    and proc_status.get("managed_by") == "phone-remote"
                    and proc_status.get("running")
                ):
                    lines, last_seq, reset = _tail_latest_log(state.server_dir, since)
                else:
                    lines, last_seq = state.procs.console.since(since)
                self._send_json(HTTPStatus.OK, {
                    "lines": lines,
                    "last_seq": last_seq,
                    "reset": reset,
                    "process": proc_status,
                })
                return
            if path == "/api/settings":
                _, props = ms.read_properties(state.server_dir / "server.properties")
                filtered = {k: props.get(k, "") for k in sorted(ALL_SETTINGS_KEYS)}
                lock_path = mwb.default_maintenance_lock_path(state.server_dir)
                maint_locked, maint_reason = mwb.read_maintenance_lock(lock_path)
                self._send_json(HTTPStatus.OK, {
                    "properties": filtered,
                    "path": str(state.server_dir / "server.properties"),
                    "idle_shutoff_minutes": read_idle_shutoff_minutes(state.server_dir),
                    "maintenance_lock": {
                        "locked": maint_locked,
                        "reason": maint_reason or mwb.DEFAULT_MAINTENANCE_MESSAGE,
                    },
                })
                return
            if path == "/api/players":
                ops = ms._load_json_list(state.server_dir / "ops.json")
                wl = ms._load_json_list(state.server_dir / "whitelist.json")
                _, props = ms.read_properties(state.server_dir / "server.properties")
                wl_enabled = props.get("white-list", "false").strip().lower() == "true"
                self._send_json(HTTPStatus.OK, {
                    "ops": ops,
                    "whitelist": wl,
                    "whitelist_enabled": wl_enabled,
                })
                return
            if path == "/api/addons":
                self._send_json(HTTPStatus.OK, am.list_addons(state.server_dir))
                return
            if path == "/api/addons/search":
                qs = parse_qs(parsed.query)
                q = (qs.get("q") or [""])[0]
                loader = (qs.get("loader") or ["paper"])[0]
                version = (qs.get("version") or ["1.21.4"])[0]
                project_type = (qs.get("type") or ["auto"])[0]
                sort = (qs.get("sort") or ["downloads"])[0]
                category = (qs.get("category") or [""])[0]
                offset_raw = (qs.get("offset") or ["0"])[0]
                limit_raw = (qs.get("limit") or ["10"])[0]
                server_only_raw = (qs.get("server_only") or ["1"])[0].strip().lower()
                server_only = server_only_raw not in ("0", "false", "no")
                offset = int(offset_raw) if offset_raw.isdigit() else 0
                limit = int(limit_raw) if limit_raw.isdigit() else 10
                try:
                    results = am.search_modrinth(
                        query=q,
                        loader=loader,
                        mc_version=version,
                        limit=limit,
                        project_type=project_type,
                        sort=sort,
                        category=category,
                        offset=offset,
                        server_only=server_only,
                    )
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
                    self._send_json(HTTPStatus.BAD_GATEWAY, {"error": f"Modrinth search failed: {exc}"})
                    return
                self._send_json(HTTPStatus.OK, results)
                return
            if path == "/api/addons/project":
                qs = parse_qs(parsed.query)
                pid = (qs.get("id") or [""])[0]
                loader = (qs.get("loader") or ["paper"])[0]
                version = (qs.get("version") or ["1.21.4"])[0]
                project_type = (qs.get("type") or ["auto"])[0]
                try:
                    detail = am.get_modrinth_project(
                        project_id=pid,
                        loader=loader,
                        mc_version=version,
                        project_type=project_type,
                    )
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
                    self._send_json(HTTPStatus.BAD_GATEWAY, {"error": f"Modrinth project lookup failed: {exc}"})
                    return
                self._send_json(HTTPStatus.OK, detail)
                return
            if path == "/api/remote/status":
                self._send_json(HTTPStatus.OK, bg.get_remote_status(state.server_dir))
                return
            if path == "/api/backups":
                self._send_json(HTTPStatus.OK, list_backups(state.server_dir))
                return
            if path == "/api/tunnel":
                info = dict(state.get_cached_tunnel_info(refresh=True))
                lan_ip = ap.detect_lan_ip()
                info["lan_ip"] = lan_ip
                info["fallbacks"] = [
                    {
                        "name": "Same Wi-Fi / Hotspot LAN",
                        "tag": "Zero tunnel",
                        "detail": f"Java: {lan_ip}:25565  |  Bedrock: {lan_ip}:19132 (same Wi-Fi, Private profile on Windows).",
                    },
                    {
                        "name": "Free playit.gg Address (No Domain)",
                        "tag": "Easiest public",
                        "detail": "Share the free *.gl.joinmc.link (Java) and *.gl.at.ply.gg:<port> (Bedrock) directly.",
                    },
                    {
                        "name": "Tailscale (Phone / CGNAT / No playit)",
                        "tag": "Best fallback",
                        "detail": "Encrypted mesh on Windows, macOS, Linux, Pi, Android & iOS. Share only the host; join 100.x.y.z.",
                    },
                    {
                        "name": "Free DuckDNS + Port Forward",
                        "tag": "Default ports",
                        "detail": "If not behind CGNAT, forward TCP 25565 + UDP 19132 and point yourname.duckdns.org home.",
                    },
                    {
                        "name": "Oracle Free VPS / SSH Tunnel",
                        "tag": "Static IPv4",
                        "detail": "Run Velocity + Geyser or zrok/FRP/SSH -R over Tailscale to hide your home IP without playit.gg.",
                    },
                ]
                self._send_json(HTTPStatus.OK, info)
                return
            if path == "/api/tunnel/public-share":
                self._send_json(
                    HTTPStatus.OK,
                    ps.get_public_share_status(state.server_dir, state.playit.status()),
                )
                return
            if path == "/api/guides":
                guides = [{"key": k, "title": v[0], "body": v[1]} for k, v in ms.TUTORIALS.items()]
                self._send_json(HTTPStatus.OK, {"guides": guides})
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found."})

        def do_POST(self) -> None:  # noqa: N802
            path = urlparse(self.path).path
            drain_limit = MAX_ADDON_UPLOAD_BODY_BYTES if path == "/api/addons/import" else MAX_REQUEST_BODY_BYTES
            if not state.is_allowed_host_header(self.headers.get("Host")):
                self._drain_request_body(drain_limit)
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "Invalid Host header."})
                return
            if not _check_same_origin(self.headers):
                self._drain_request_body(drain_limit)
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "Cross-origin POST rejected."})
                return
            csrf = str(self.headers.get("X-PiScale-CSRF") or "").strip()
            if not state.verify_csrf(csrf):
                self._drain_request_body(drain_limit)
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "Invalid or missing CSRF token."})
                return

            if path == "/api/server/start":
                self._drain_request_body()
                if not state.procs.status().get("running"):
                    try:
                        remote_resp = _call_phone_remote(
                            state.server_dir, "POST", "/api/power", {"action": "start"}, timeout=20.0
                        )
                    except RuntimeError as exc:
                        self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                        return
                    if isinstance(remote_resp, dict) and isinstance(remote_resp.get("process"), dict):
                        proc = dict(remote_resp["process"])
                        proc["managed_by"] = "phone-remote"
                        self._send_json(HTTPStatus.OK, {"process": proc})
                        return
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
                if not state.procs.status().get("running"):
                    try:
                        remote_resp = _call_phone_remote(
                            state.server_dir, "POST", "/api/power", {"action": "sleep"}, timeout=20.0
                        )
                    except RuntimeError as exc:
                        self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                        return
                    if isinstance(remote_resp, dict) and isinstance(remote_resp.get("process"), dict):
                        proc = dict(remote_resp["process"])
                        proc["managed_by"] = "phone-remote"
                        self._send_json(HTTPStatus.OK, {"process": proc})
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
                if not state.procs.status().get("running"):
                    try:
                        remote_resp = _call_phone_remote(
                            state.server_dir, "POST", "/api/power", {"action": "stop"}, timeout=20.0
                        )
                    except RuntimeError as exc:
                        self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                        return
                    if isinstance(remote_resp, dict) and isinstance(remote_resp.get("process"), dict):
                        proc = dict(remote_resp["process"])
                        proc["managed_by"] = "phone-remote"
                        self._send_json(HTTPStatus.OK, {"process": proc})
                        return
                self._send_json(HTTPStatus.OK, {"process": state.procs.stop()})
                return

            if path == "/api/console/cmd":
                body = self._read_json_body()
                if body is None:
                    return
                cmd_text = str(body.get("command", ""))
                if not state.procs.status().get("running"):
                    proc_status = state.get_process_status()
                    if proc_status.get("managed_by") == "phone-remote" and proc_status.get("running"):
                        try:
                            remote_resp = _call_phone_remote(
                                state.server_dir,
                                "POST",
                                "/api/command",
                                {"command": cmd_text},
                                timeout=5.0,
                            )
                        except RuntimeError as exc:
                            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                            return
                        if isinstance(remote_resp, dict) and "sent" in remote_resp:
                            self._send_json(HTTPStatus.OK, {"sent": remote_resp["sent"]})
                            return
                        self._send_json(
                            HTTPStatus.BAD_REQUEST,
                            {"error": "Server is managed by Phone Remote; restart Background Remote once to enable console commands from Desktop App."},
                        )
                        return
                try:
                    sent = state.procs.send_command(cmd_text)
                except (ValueError, RuntimeError) as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                self._send_json(HTTPStatus.OK, {"sent": sent})
                return

            if path == "/api/settings/auto-shutoff":
                body = self._read_json_body()
                if body is None:
                    return
                raw_min = body.get("minutes")
                if isinstance(raw_min, bool) or not isinstance(raw_min, int):
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "minutes must be an integer between 0 and 240."})
                    return
                try:
                    minutes = write_idle_shutoff_minutes(state.server_dir, raw_min)
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                state.procs.set_idle_hibernate(minutes)
                remote_synced = False
                try:
                    r_resp = _call_phone_remote(
                        state.server_dir,
                        "POST",
                        "/api/power",
                        {"action": "set_idle_hibernate", "minutes": minutes},
                        timeout=5.0,
                    )
                    remote_synced = bool(isinstance(r_resp, dict) and r_resp.get("ok"))
                except RuntimeError:
                    remote_synced = False
                self._send_json(HTTPStatus.OK, {
                    "ok": True,
                    "idle_shutoff_minutes": minutes,
                    "remote_synced": remote_synced,
                })
                return

            if path == "/api/settings/maintenance-lock":
                body = self._read_json_body()
                if body is None:
                    return
                locked_raw = body.get("locked")
                if not isinstance(locked_raw, bool):
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "locked must be a boolean."})
                    return
                reason_raw = str(body.get("reason") or mwb.DEFAULT_MAINTENANCE_MESSAGE).strip()
                lock_path = mwb.default_maintenance_lock_path(state.server_dir)
                res = mwb.set_maintenance_lock(lock_path, locked_raw, reason=reason_raw)
                self._send_json(HTTPStatus.OK, {
                    "ok": True,
                    "maintenance_lock": {
                        "locked": bool(res["locked"]),
                        "reason": str(res.get("reason") or mwb.DEFAULT_MAINTENANCE_MESSAGE),
                    },
                })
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

            if path == "/api/players/whitelist-toggle":
                body = self._read_json_body()
                if body is None:
                    return
                enabled = bool(body.get("enabled", False))
                val = "true" if enabled else "false"
                ms.update_properties(
                    state.server_dir / "server.properties",
                    {"white-list": val, "enforce-whitelist": val},
                )
                live_applied = False
                wl_cmd = "whitelist on" if enabled else "whitelist off"
                if state.procs.status().get("mode") == "server":
                    try:
                        state.procs.send_command(wl_cmd)
                        live_applied = True
                    except (ValueError, RuntimeError):
                        live_applied = False
                else:
                    proc_status = state.get_process_status()
                    if (
                        proc_status.get("managed_by") == "phone-remote"
                        and proc_status.get("running")
                        and proc_status.get("mode") == "server"
                    ):
                        try:
                            remote_resp = _call_phone_remote(
                                state.server_dir,
                                "POST",
                                "/api/command",
                                {"command": wl_cmd},
                                timeout=5.0,
                            )
                            live_applied = bool(isinstance(remote_resp, dict) and remote_resp.get("sent"))
                        except RuntimeError:
                            live_applied = False
                self._send_json(HTTPStatus.OK, {
                    "whitelist_enabled": enabled,
                    "live_applied": live_applied,
                    "ops": ms._load_json_list(state.server_dir / "ops.json"),
                    "whitelist": ms._load_json_list(state.server_dir / "whitelist.json"),
                })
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

            if path == "/api/addons/import":
                body = self._read_json_body(max_bytes=MAX_ADDON_UPLOAD_BODY_BYTES)
                if body is None:
                    return
                target_kind = str(body.get("target_kind", "auto"))
                file_path_raw = body.get("file_path")
                content_b64 = body.get("content_b64")
                try:
                    if file_path_raw:
                        res = am.import_local_addon(state.server_dir, str(file_path_raw), target_kind=target_kind)
                    elif content_b64 is not None:
                        filename = str(body.get("filename", ""))
                        try:
                            raw_bytes = base64.b64decode(str(content_b64), validate=True)
                        except (binascii.Error, ValueError) as exc:
                            raise ValueError(f"Invalid base64 upload data: {exc}") from exc
                        if len(raw_bytes) > am.MAX_UPLOAD_BYTES:
                            raise ValueError(
                                f"Uploaded file exceeds {am.MAX_UPLOAD_BYTES // (1024 * 1024)} MB browser limit. "
                                "Use the local file path box for large modpacks."
                            )
                        res = am.import_addon_bytes(state.server_dir, filename, raw_bytes, target_kind=target_kind)
                    else:
                        raise ValueError("Provide either 'file_path' or 'content_b64' + 'filename'.")
                except (FileNotFoundError, ValueError, OSError) as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                except (urllib.error.URLError, TimeoutError) as exc:
                    self._send_json(HTTPStatus.BAD_GATEWAY, {"error": f"Modpack download failed: {exc}"})
                    return
                res["addons"] = am.list_addons(state.server_dir)
                self._send_json(HTTPStatus.OK, res)
                return

            if path == "/api/addons/toggle":
                body = self._read_json_body()
                if body is None:
                    return
                try:
                    res = am.toggle_addon(
                        state.server_dir,
                        str(body.get("kind", "")),
                        str(body.get("filename", "")),
                        bool(body.get("enabled", True)),
                    )
                except (FileNotFoundError, ValueError, OSError) as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                res["addons"] = am.list_addons(state.server_dir)
                self._send_json(HTTPStatus.OK, res)
                return

            if path == "/api/addons/remove":
                body = self._read_json_body()
                if body is None:
                    return
                try:
                    res = am.remove_addon(
                        state.server_dir,
                        str(body.get("kind", "")),
                        str(body.get("filename", "")),
                    )
                except (FileNotFoundError, ValueError, OSError) as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                res["addons"] = am.list_addons(state.server_dir)
                self._send_json(HTTPStatus.OK, res)
                return

            if path == "/api/addons/install":
                body = self._read_json_body()
                if body is None:
                    return
                try:
                    res = am.install_from_modrinth(
                        state.server_dir,
                        project_id=str(body.get("project_id", "")),
                        loader=str(body.get("loader", "paper")),
                        mc_version=str(body.get("mc_version", "1.21.4")),
                        version_id=str(body.get("version_id", "")),
                        project_type=str(body.get("project_type", "auto")),
                    )
                except (ValueError, OSError) as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
                    self._send_json(HTTPStatus.BAD_GATEWAY, {"error": f"Modrinth install failed: {exc}"})
                    return
                res["addons"] = am.list_addons(state.server_dir)
                self._send_json(HTTPStatus.OK, res)
                return

            if path == "/api/remote/start":
                body = self._read_json_body()
                if body is None:
                    return
                port_raw = body.get("port", bg.DEFAULT_REMOTE_PORT)
                idle_raw = body.get("idle_hibernate", bg.DEFAULT_IDLE_HIBERNATE_MIN)
                if isinstance(port_raw, bool) or not str(port_raw).isdigit():
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid remote port."})
                    return
                if isinstance(idle_raw, bool) or not str(idle_raw).isdigit():
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid idle_hibernate minutes."})
                    return
                try:
                    status = bg.start_background_remote(
                        state.server_dir,
                        port=int(port_raw),
                        idle_hibernate_minutes=int(idle_raw),
                    )
                except (ValueError, FileNotFoundError, OSError) as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                self._send_json(HTTPStatus.OK, status)
                return

            if path == "/api/remote/stop":
                self._drain_request_body()
                self._send_json(HTTPStatus.OK, bg.stop_background_remote(state.server_dir))
                return

            if path == "/api/remote/rotate-pin":
                self._drain_request_body()
                self._send_json(HTTPStatus.OK, bg.rotate_remote_pin(state.server_dir))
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

            if path == "/api/tunnel/dns-plan":
                body = self._read_json_body()
                if body is None:
                    return
                custom_domain = str(body.get("custom_domain", ""))
                java_endpoint = str(body.get("java_endpoint", ""))
                bedrock_endpoint = str(body.get("bedrock_endpoint", ""))
                provider = str(body.get("provider", "name.com"))
                try:
                    plan = dd.generate_dns_records(
                        custom_domain=custom_domain,
                        java_endpoint=java_endpoint,
                        bedrock_endpoint=bedrock_endpoint,
                        provider=provider,
                    )
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                self._send_json(HTTPStatus.OK, plan)
                return

            if path == "/api/tunnel/dns-verify":
                body = self._read_json_body()
                if body is None:
                    return
                custom_domain = str(body.get("custom_domain", ""))
                expected_java_host = str(body.get("expected_java_host", ""))
                bedrock_domain = str(body.get("bedrock_domain", ""))
                exp_port_raw = body.get("expected_java_port")
                expected_java_port: Optional[int] = None
                if exp_port_raw not in (None, ""):
                    if isinstance(exp_port_raw, bool) or not str(exp_port_raw).strip().isdigit():
                        self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid expected_java_port."})
                        return
                    parsed_port = int(str(exp_port_raw).strip())
                    if not (1 <= parsed_port <= 65535):
                        self._send_json(HTTPStatus.BAD_REQUEST, {"error": "expected_java_port must be between 1 and 65535."})
                        return
                    expected_java_port = parsed_port
                try:
                    result = dd.verify_custom_domain_dns(
                        custom_domain=custom_domain,
                        expected_java_host=expected_java_host,
                        expected_java_port=expected_java_port,
                        bedrock_domain=bedrock_domain,
                    )
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                self._send_json(HTTPStatus.OK, result)
                return

            if path == "/api/tunnel/minekube/install":
                body = self._read_json_body()
                if body is None:
                    return
                disable_geyser = bool(body.get("disable_local_geyser", True))
                endpoint_name = str(body.get("endpoint_name", "")).strip()
                try:
                    installed = ps.install_minekube_connect(
                        state.server_dir,
                        disable_local_geyser=disable_geyser,
                        endpoint_name=endpoint_name,
                    )
                except (ValueError, OSError) as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
                    self._send_json(HTTPStatus.BAD_GATEWAY, {"error": str(exc)})
                    return
                self._send_json(HTTPStatus.OK, {
                    "result": installed,
                    "public_share": ps.get_public_share_status(state.server_dir, state.playit.status()),
                })
                return

            if path == "/api/tunnel/playit/install":
                self._drain_request_body()
                try:
                    installed = ps.install_playit_agent(state.server_dir)
                except (ValueError, OSError, urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
                    self._send_json(HTTPStatus.BAD_GATEWAY, {"error": str(exc)})
                    return
                state.get_cached_tunnel_info(refresh=True)
                self._send_json(HTTPStatus.OK, {
                    "result": installed,
                    "public_share": ps.get_public_share_status(state.server_dir, state.playit.status()),
                })
                return

            if path == "/api/tunnel/playit/start":
                body = self._read_json_body()
                if body is None:
                    return
                auto_install = bool(body.get("auto_install", True))
                try:
                    playit_status = state.playit.start(auto_install=auto_install)
                except (FileNotFoundError, ValueError, OSError, urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                state.get_cached_tunnel_info(refresh=True)
                self._send_json(HTTPStatus.OK, {
                    "playit": playit_status,
                    "public_share": ps.get_public_share_status(state.server_dir, playit_status),
                })
                return

            if path == "/api/tunnel/playit/stop":
                self._drain_request_body()
                playit_status = state.playit.stop()
                self._send_json(HTTPStatus.OK, {
                    "playit": playit_status,
                    "public_share": ps.get_public_share_status(state.server_dir, playit_status),
                })
                return

            if path == "/api/tunnel/mcxbox/install":
                self._drain_request_body()
                try:
                    installed = ps.install_mcxbox_broadcast(state.server_dir)
                except (ValueError, OSError) as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
                    self._send_json(HTTPStatus.BAD_GATEWAY, {"error": str(exc)})
                    return
                self._send_json(HTTPStatus.OK, {
                    "result": installed,
                    "public_share": ps.get_public_share_status(state.server_dir, state.playit.status()),
                })
                return

            if path == "/api/tunnel/geyser-nxs":
                body = self._read_json_body()
                if body is None:
                    return
                endpoint = str(body.get("playit_udp_endpoint", "")).strip()
                wr_raw = body.get("webrtc_port", 19133)
                if isinstance(wr_raw, bool) or not str(wr_raw).strip().isdigit():
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid webrtc_port."})
                    return
                webrtc_port = int(str(wr_raw).strip())
                try:
                    geyser_res = ps.configure_geyser_hidden_ip(
                        state.server_dir,
                        playit_udp_endpoint=endpoint,
                        webrtc_port=webrtc_port,
                    )
                except (FileNotFoundError, ValueError, OSError) as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                mcxbox_res: Optional[Dict[str, Any]] = None
                try:
                    mcxbox_res = ps.configure_mcxbox_remote(state.server_dir, endpoint)
                except (ValueError, OSError):
                    mcxbox_res = None
                self._send_json(HTTPStatus.OK, {
                    "result": geyser_res,
                    "mcxbox_config": mcxbox_res,
                    "public_share": ps.get_public_share_status(state.server_dir, state.playit.status()),
                })
                return

            if path == "/api/tunnel/harden":
                self._drain_request_body()
                audit = ps.enforce_public_hardening(state.server_dir)
                self._send_json(HTTPStatus.OK, {
                    "security_audit": audit,
                    "public_share": ps.get_public_share_status(state.server_dir, state.playit.status()),
                })
                return

            if path == "/api/tunnel/invite":
                body = self._read_json_body()
                if body is None:
                    return
                bp_raw = body.get("bedrock_port", 19132)
                if isinstance(bp_raw, bool) or not str(bp_raw).strip().isdigit():
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid bedrock_port."})
                    return
                try:
                    invite = ps.build_friend_invite(
                        server_name=str(body.get("server_name", "Minecraft Server")),
                        java_address=str(body.get("java_address", "")),
                        bedrock_address=str(body.get("bedrock_address", "")),
                        bedrock_port=int(str(bp_raw).strip()),
                        xbox_gamertag=str(body.get("xbox_gamertag", "")),
                    )
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                self._send_json(HTTPStatus.OK, invite)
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


class _DesktopHTTPServer(ThreadingHTTPServer):
    request_queue_size = 64
    allow_reuse_address = True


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
    httpd = _DesktopHTTPServer((host, port), make_handler(state))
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
        state.playit.stop(timeout=3.0)
        state.procs.shutdown(timeout=5.0)
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
