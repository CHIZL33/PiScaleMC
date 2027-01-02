#!/usr/bin/env python3
"""Shared headless Minecraft / SleepProxy process runner (zero external deps).

Used by both desktop/app_server.py and launcher/admin_panel.py so process
lifecycle, windowless Windows spawning, Eco Low-RAM heap sizing, SleepProxy
wake handoff, and auto-idle-hibernate live in one tested place.
"""

from __future__ import annotations

import collections
import ctypes
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional, Tuple

LAUNCHER_DIR = Path(__file__).resolve().parent
REPO_ROOT = LAUNCHER_DIR.parent

if str(LAUNCHER_DIR) not in sys.path:
    sys.path.insert(0, str(LAUNCHER_DIR))

import manage_server as ms  # noqa: E402

CONSOLE_RING_MAX = 2000
MAX_CMD_LENGTH = 256
MAX_IDLE_HIBERNATE_MINUTES = 240
DEFAULT_JAVA_PORT = 25565
DEFAULT_BEDROCK_PORT = 19132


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


def _compute_eco_heap(recommended: str) -> str:
    """Return a conservative Eco heap (half of recommended, clamped to 1G..2G)."""
    m = re.match(r"^\s*(\d+)\s*([gGmM])\s*$", recommended or "")
    if not m:
        return "2G"
    amount = int(m.group(1))
    unit = m.group(2).upper()
    gb = amount if unit == "G" else max(1, round(amount / 1024))
    eco_gb = max(1, min(2, gb // 2 if gb >= 2 else 1))
    return f"{eco_gb}G"


def _read_server_port(server_dir: Path) -> int:
    try:
        _, props = ms.read_properties(server_dir / "server.properties")
        raw = str(props.get("server-port", str(DEFAULT_JAVA_PORT))).strip()
        if raw.isdigit():
            val = int(raw)
            if 1 <= val <= 65535:
                return val
    except OSError:
        pass
    return DEFAULT_JAVA_PORT


def _read_players_online(telemetry_path: Path) -> Optional[int]:
    if not telemetry_path.is_file():
        return None
    try:
        loaded = json.loads(telemetry_path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(loaded, dict):
        return None
    val = loaded.get("players_online")
    if val is None:
        val = loaded.get("online_players")
    if isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return max(0, int(val))
    return None


def _is_pid_alive(pid: Optional[int]) -> bool:
    if pid is None or pid <= 0:
        return False
    if sys.platform == "win32":
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return False
        try:
            exit_code = ctypes.c_ulong()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return False
            return exit_code.value == STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(int(pid), 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _resolve_server_jar(server_dir: Path) -> Optional[Path]:
    for candidate in ("server.jar", "fabric-server-launch.jar"):
        p = server_dir / candidate
        if p.is_file():
            return p
    return None


class ProcessManager:
    """Manages a single child process (Minecraft server OR sleep proxy)."""

    def __init__(
        self,
        server_dir: Path,
        idle_hibernate_minutes: int = 0,
        idle_poll_interval_sec: float = 15.0,
        telemetry_path: Optional[Path] = None,
        bedrock_port: Optional[int] = DEFAULT_BEDROCK_PORT,
    ) -> None:
        self.server_dir = server_dir
        self.telemetry_path = telemetry_path or (server_dir / "plugins" / "PiScaleMC" / "telemetry.json")
        self._pid_file = server_dir / "plugins" / "PiScaleMC" / "server-process.pid"
        self.bedrock_port = bedrock_port
        self._idle_poll_interval_sec = max(0.05, float(idle_poll_interval_sec))
        self._lock = threading.Lock()
        self._proc: Optional[subprocess.Popen[str]] = None
        self._mode: str = "idle"
        self._eco_mode: bool = False
        self._started_at: Optional[float] = None
        self._exit_code: Optional[int] = None
        self._wake_pending: bool = False
        self._idle_hibernate_minutes: int = 0
        self._empty_for_sec: float = 0.0
        self._last_idle_check: Optional[float] = None
        self._watchdog_stop = threading.Event()
        self._watchdog_thread: Optional[threading.Thread] = None
        self.console = ConsoleBuffer()
        if idle_hibernate_minutes:
            self.set_idle_hibernate(idle_hibernate_minutes)

    def _ensure_watchdog_locked(self) -> None:
        if self._watchdog_thread is not None and self._watchdog_thread.is_alive():
            return
        self._watchdog_stop.clear()
        self._watchdog_thread = threading.Thread(
            target=self._idle_watchdog_loop,
            name="piscalemc-idle-watchdog",
            daemon=True,
        )
        self._watchdog_thread.start()

    def set_idle_hibernate(self, minutes: int) -> int:
        if not isinstance(minutes, int) or isinstance(minutes, bool):
            raise ValueError("idle_hibernate_minutes must be an integer.")
        if not (0 <= minutes <= MAX_IDLE_HIBERNATE_MINUTES):
            raise ValueError(
                f"idle_hibernate_minutes must be between 0 and {MAX_IDLE_HIBERNATE_MINUTES}."
            )
        with self._lock:
            self._idle_hibernate_minutes = minutes
            self._empty_for_sec = 0.0
            self._last_idle_check = time.monotonic() if minutes > 0 else None
            if minutes > 0:
                self._ensure_watchdog_locked()
        return minutes

    def _idle_watchdog_loop(self) -> None:
        while not self._watchdog_stop.wait(self._idle_poll_interval_sec):
            should_hibernate = False
            with self._lock:
                self._refresh_locked()
                minutes = self._idle_hibernate_minutes
                if minutes <= 0 or self._proc is None or self._mode != "server":
                    self._empty_for_sec = 0.0
                    self._last_idle_check = None
                    continue
                now = time.monotonic()
                uptime = (now - self._started_at) if self._started_at is not None else 0.0
                grace_sec = min(60.0, float(minutes) * 60.0)
                if uptime < grace_sec:
                    self._empty_for_sec = 0.0
                    self._last_idle_check = now
                    continue
                players = _read_players_online(self.telemetry_path)
                if players is None or players > 0:
                    self._empty_for_sec = 0.0
                    self._last_idle_check = now
                    continue
                elapsed = (now - self._last_idle_check) if self._last_idle_check is not None else self._idle_poll_interval_sec
                self._last_idle_check = now
                self._empty_for_sec += max(0.0, elapsed)
                if self._empty_for_sec >= float(minutes) * 60.0:
                    should_hibernate = True
                    self._empty_for_sec = 0.0
                    self._last_idle_check = None
            if should_hibernate:
                self.console.append(
                    f"[idle-watchdog] Server empty for {minutes}m — hibernating to sleep-proxy...",
                    stream="system",
                )
                try:
                    self.stop(timeout=8.0)
                    port = _read_server_port(self.server_dir)
                    self.start_sleep_proxy(port=port, bedrock_port=self.bedrock_port)
                except (ValueError, FileNotFoundError, RuntimeError, OSError) as exc:
                    self.console.append(f"[idle-watchdog] Hibernate failed: {exc}", stream="stderr")

    def _status_snapshot_locked(self) -> Dict[str, Any]:
        running = self._proc is not None
        uptime_sec = int(time.monotonic() - self._started_at) if (running and self._started_at is not None) else 0
        return {
            "running": running,
            "mode": self._mode,
            "eco_mode": bool(self._eco_mode if running and self._mode == "server" else False),
            "pid": self._proc.pid if running and self._proc is not None else None,
            "uptime_sec": uptime_sec,
            "last_exit_code": self._exit_code,
            "idle_hibernate_minutes": self._idle_hibernate_minutes,
            "empty_for_sec": int(self._empty_for_sec),
        }

    def _read_external_pid_locked(self) -> Optional[int]:
        if not self._pid_file.is_file():
            return None
        try:
            raw = self._pid_file.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            return None
        if not raw.isdigit():
            return None
        pid = int(raw)
        if self._proc is not None and pid == self._proc.pid:
            return None
        if _is_pid_alive(pid):
            return pid
        try:
            self._pid_file.unlink(missing_ok=True)
        except OSError:
            pass
        return None

    def _clear_pid_file_locked(self, expected_pid: Optional[int] = None) -> None:
        if not self._pid_file.is_file():
            return
        if expected_pid is not None:
            try:
                raw = self._pid_file.read_text(encoding="utf-8", errors="replace").strip()
                if raw.isdigit() and int(raw) != int(expected_pid):
                    return
            except OSError:
                return
        try:
            self._pid_file.unlink(missing_ok=True)
        except OSError:
            pass

    def _refresh_locked(self) -> bool:
        """Poll child process; return True if a sleep-proxy wake handoff should start the server."""
        should_wake = False
        if self._proc is not None:
            rc = self._proc.poll()
            if rc is not None:
                prev_mode = self._mode
                prev_pid = self._proc.pid
                wake_flag = self._wake_pending
                self._exit_code = int(rc)
                self.console.append(f"[process] {prev_mode} exited with code {rc}", stream="system")
                self._clear_pid_file_locked(expected_pid=prev_pid)
                self._proc = None
                self._mode = "idle"
                self._eco_mode = False
                self._started_at = None
                self._wake_pending = False
                self._empty_for_sec = 0.0
                self._last_idle_check = None
                if prev_mode == "sleep-proxy" and wake_flag and rc == 0:
                    should_wake = True
        return should_wake

    def status(self) -> Dict[str, Any]:
        with self._lock:
            should_wake = self._refresh_locked()
            if not should_wake:
                return self._status_snapshot_locked()
        self._handle_sleep_proxy_wake()
        with self._lock:
            self._refresh_locked()
            return self._status_snapshot_locked()

    def _handle_sleep_proxy_wake(self) -> None:
        self.console.append("[process] Sleep proxy wake received — starting Minecraft server...", stream="system")
        try:
            self.start_server()
        except (FileNotFoundError, RuntimeError, OSError) as exc:
            self.console.append(f"[process] Auto-wake failed: {exc}", stream="stderr")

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
                    should_wake = self._refresh_locked()
        if should_wake:
            self._handle_sleep_proxy_wake()

    def _spawn_locked(self, cmd: List[str], cwd: Path, mode: str, eco_mode: bool = False) -> Dict[str, Any]:
        self._refresh_locked()
        if self._proc is not None:
            raise RuntimeError(f"Already running ({self._mode}, pid={self._proc.pid}). Stop it first.")
        ext_pid = self._read_external_pid_locked()
        if ext_pid is not None:
            raise RuntimeError(
                f"Another PiScaleMC process (pid={ext_pid}) is already running in this server directory. Stop it first."
            )
        popen_kwargs: Dict[str, Any] = {
            "cwd": str(cwd),
            "stdin": subprocess.PIPE,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "bufsize": 1,
            "shell": False,
        }
        if sys.platform == "win32":
            popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.Popen(cmd, **popen_kwargs)
        self._proc = proc
        self._mode = mode
        try:
            self._pid_file.parent.mkdir(parents=True, exist_ok=True)
            self._pid_file.write_text(f"{proc.pid}\n", encoding="utf-8")
        except OSError:
            pass
        self._eco_mode = eco_mode if mode == "server" else False
        self._started_at = time.monotonic()
        self._exit_code = None
        self._empty_for_sec = 0.0
        self._last_idle_check = time.monotonic() if self._idle_hibernate_minutes > 0 else None
        label = f"{mode} (eco)" if self._eco_mode else mode
        self.console.append(f"[process] Started {label} (pid={proc.pid})", stream="system")
        if proc.stdout is not None:
            threading.Thread(target=self._reader_loop, args=(proc, proc.stdout, "stdout"), daemon=True).start()
        if proc.stderr is not None:
            threading.Thread(target=self._reader_loop, args=(proc, proc.stderr, "stderr"), daemon=True).start()
        return self._status_snapshot_locked()

    def start_server(self, eco_mode: bool = False) -> Dict[str, Any]:
        jar = _resolve_server_jar(self.server_dir)
        if jar is None:
            raise FileNotFoundError(
                f"server.jar (or fabric-server-launch.jar) not found in {self.server_dir}. "
                "Place server.jar there or run setup first."
            )
        java_bin = ms.find_java_binary(self.server_dir)
        if not java_bin:
            raise RuntimeError("Java 21 not found (checked .jre21, JAVA_HOME, standard installs, and PATH).")
        hw = ms.get_hardware_info(self.server_dir)
        recommended = hw["recommended_heap"] if hw["recommended_heap"] != "unknown" else "2G"
        heap = _compute_eco_heap(recommended) if eco_mode else recommended
        cmd = [
            java_bin,
            f"-Xms{heap}",
            f"-Xmx{heap}",
            "-XX:+UseG1GC",
            "-XX:+ParallelRefProcEnabled",
            "-XX:MaxGCPauseMillis=200",
            "-XX:+DisableExplicitGC",
        ]
        if sys.platform == "win32":
            cmd.append("-Djavax.net.ssl.trustStoreType=Windows-ROOT")
        cmd.extend([
            "-jar",
            jar.name,
            "nogui",
        ])
        with self._lock:
            return self._spawn_locked(cmd, cwd=self.server_dir, mode="server", eco_mode=eco_mode)

    def start_sleep_proxy(self, port: Optional[int] = None, bedrock_port: Optional[int] = DEFAULT_BEDROCK_PORT) -> Dict[str, Any]:
        resolved_port = _read_server_port(self.server_dir) if port is None else port
        if not (1 <= resolved_port <= 65535):
            raise ValueError(f"Java TCP port must be between 1 and 65535 (got {resolved_port}).")
        if bedrock_port is not None and not (1 <= bedrock_port <= 65535):
            raise ValueError(f"Bedrock UDP port must be between 1 and 65535 (got {bedrock_port}).")
        proxy_script = LAUNCHER_DIR / "sleep_proxy.py"
        if not proxy_script.is_file():
            raise FileNotFoundError("launcher/sleep_proxy.py not found.")
        cmd = [sys.executable, str(proxy_script), "--port", str(resolved_port)]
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
            return self._status_snapshot_locked()

    def shutdown(self, timeout: float = 5.0) -> None:
        self._watchdog_stop.set()
        if self._watchdog_thread is not None and self._watchdog_thread.is_alive():
            self._watchdog_thread.join(timeout=2.0)
        self.stop(timeout=timeout)
