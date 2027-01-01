#!/usr/bin/env python3
"""Headless background launcher for the PiScaleMC Phone Remote (zero deps).

Starts launcher/admin_panel.py with pythonw.exe / CREATE_NO_WINDOW on Windows
(or detached session on POSIX) so no console window or taskbar entry remains
visible while family members use the PC. Completely user-initiated and cleanly
stoppable via stop_background_remote() or Stop-Background-Remote.vbs.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, Optional, Sequence

DESKTOP_DIR = Path(__file__).resolve().parent
REPO_ROOT = DESKTOP_DIR.parent
LAUNCHER_DIR = REPO_ROOT / "launcher"

if str(LAUNCHER_DIR) not in sys.path:
    sys.path.insert(0, str(LAUNCHER_DIR))

import admin_panel as ap  # noqa: E402
import manage_server as ms  # noqa: E402

DEFAULT_REMOTE_PORT = 8787
DEFAULT_IDLE_HIBERNATE_MIN = 10


def _state_dir(server_dir: Path) -> Path:
    return server_dir / "plugins" / "PiScaleMC"


def pid_file_path(server_dir: Path) -> Path:
    return _state_dir(server_dir) / "remote-host.pid"


def pin_file_path(server_dir: Path) -> Path:
    return _state_dir(server_dir) / ".remote-pin"


def meta_file_path(server_dir: Path) -> Path:
    return _state_dir(server_dir) / "remote-host.json"


def _read_pid(server_dir: Path) -> Optional[int]:
    pf = pid_file_path(server_dir)
    if not pf.is_file():
        return None
    raw = pf.read_text(encoding="utf-8", errors="replace").strip()
    if raw.isdigit():
        pid = int(raw)
        return pid if pid > 0 else None
    return None


def _read_meta(server_dir: Path) -> Dict[str, Any]:
    mf = meta_file_path(server_dir)
    if not mf.is_file():
        return {}
    try:
        loaded = json.loads(mf.read_text(encoding="utf-8", errors="replace"))
        return loaded if isinstance(loaded, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def is_pid_running(pid: Optional[int]) -> bool:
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


def _find_windowless_python() -> str:
    if sys.platform == "win32":
        exe = Path(sys.executable)
        if exe.name.lower() == "pythonw.exe":
            return str(exe)
        sibling = exe.with_name("pythonw.exe")
        if sibling.is_file():
            return str(sibling)
        pyw = shutil.which("pyw") or shutil.which("pythonw")
        if pyw:
            return pyw
    return sys.executable


def get_remote_status(server_dir: Path, port: int = DEFAULT_REMOTE_PORT) -> Dict[str, Any]:
    pid = _read_pid(server_dir)
    running = is_pid_running(pid)
    if pid is not None and not running:
        try:
            pid_file_path(server_dir).unlink(missing_ok=True)
        except OSError:
            pass
        pid = None
    meta = _read_meta(server_dir)
    active_port = int(meta.get("port", port)) if running else int(port)
    idle_min = int(meta.get("idle_hibernate_minutes", DEFAULT_IDLE_HIBERNATE_MIN))
    lan_ip = ap.detect_lan_ip()
    pf = pin_file_path(server_dir)
    pin = pf.read_text(encoding="utf-8", errors="replace").strip() if pf.is_file() else ""
    return {
        "running": running,
        "pid": pid if running else None,
        "lan_ip": lan_ip,
        "port": active_port,
        "url": f"http://{lan_ip}:{active_port}/",
        "pin_configured": len(pin) >= ap.MIN_PIN_LENGTH,
        "pin": pin if len(pin) >= ap.MIN_PIN_LENGTH else "",
        "idle_hibernate_minutes": idle_min,
        "pid_file": str(pid_file_path(server_dir)),
    }


def start_background_remote(
    server_dir: Path,
    port: int = DEFAULT_REMOTE_PORT,
    idle_hibernate_minutes: int = DEFAULT_IDLE_HIBERNATE_MIN,
) -> Dict[str, Any]:
    if not (1 <= port <= 65535):
        raise ValueError(f"Port must be between 1 and 65535 (got {port}).")
    if not (0 <= idle_hibernate_minutes <= 240):
        raise ValueError("idle_hibernate_minutes must be between 0 and 240.")
    current = get_remote_status(server_dir, port=port)
    if current["running"]:
        return current

    state_dir = _state_dir(server_dir)
    state_dir.mkdir(parents=True, exist_ok=True)
    pf_pin = pin_file_path(server_dir)
    pf_pid = pid_file_path(server_dir)
    pin = ap.load_or_create_pin_file(pf_pin)
    script = LAUNCHER_DIR / "admin_panel.py"
    if not script.is_file():
        raise FileNotFoundError("launcher/admin_panel.py not found.")

    python_bin = _find_windowless_python()
    cmd = [
        python_bin,
        str(script),
        "--host",
        "0.0.0.0",
        "--allow-lan",
        "--port",
        str(port),
        "--server-dir",
        str(server_dir),
        "--pin-file",
        str(pf_pin),
        "--pid-file",
        str(pf_pid),
        "--idle-hibernate",
        str(idle_hibernate_minutes),
    ]

    popen_kwargs: Dict[str, Any] = {
        "cwd": str(REPO_ROOT),
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "shell": False,
        "close_fds": True,
    }
    if sys.platform == "win32":
        create_no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        detached = getattr(subprocess, "DETACHED_PROCESS", 0)
        popen_kwargs["creationflags"] = create_no_window | detached
    else:
        popen_kwargs["start_new_session"] = True

    proc = subprocess.Popen(cmd, **popen_kwargs)
    ap._atomic_write_text(pf_pid, f"{proc.pid}\n")
    ap._atomic_write_text(
        meta_file_path(server_dir),
        json.dumps({
            "port": port,
            "idle_hibernate_minutes": idle_hibernate_minutes,
            "started_ts": int(time.time()),
        }) + "\n",
    )
    time.sleep(0.25)
    status = get_remote_status(server_dir, port=port)
    status["pin"] = pin
    status["pin_configured"] = True
    return status


def stop_background_remote(server_dir: Path) -> Dict[str, Any]:
    pid = _read_pid(server_dir)
    if pid is not None and is_pid_running(pid):
        if sys.platform == "win32":
            taskkill = shutil.which("taskkill")
            if taskkill:
                subprocess.run(
                    [taskkill, "/PID", str(pid), "/T", "/F"],
                    shell=False,
                    capture_output=True,
                    timeout=10,
                )
        else:
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
            for _ in range(20):
                if not is_pid_running(pid):
                    break
                time.sleep(0.1)
            if is_pid_running(pid):
                try:
                    os.kill(pid, signal.SIGKILL)
                except OSError:
                    pass
    try:
        pid_file_path(server_dir).unlink(missing_ok=True)
    except OSError:
        pass
    return get_remote_status(server_dir)


def rotate_remote_pin(server_dir: Path, port: int = DEFAULT_REMOTE_PORT) -> Dict[str, Any]:
    cur = get_remote_status(server_dir, port=port)
    was_running = cur["running"]
    active_port = cur["port"]
    idle_min = cur["idle_hibernate_minutes"]
    if was_running:
        stop_background_remote(server_dir)
    new_pin = ap.load_or_create_pin_file(pin_file_path(server_dir), force_rotate=True)
    if was_running:
        return start_background_remote(server_dir, port=active_port, idle_hibernate_minutes=idle_min)
    status = get_remote_status(server_dir, port=active_port)
    status["pin"] = new_pin
    status["pin_configured"] = True
    return status


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="PiScaleMC Headless Background Phone Remote")
    parser.add_argument("action", choices=("start", "stop", "status", "rotate-pin"))
    parser.add_argument("--server-dir", type=Path, default=None, help="Minecraft server directory")
    parser.add_argument("--port", type=int, default=DEFAULT_REMOTE_PORT)
    parser.add_argument("--idle-hibernate", type=int, default=DEFAULT_IDLE_HIBERNATE_MIN)
    parser.add_argument("--json", action="store_true", help="Print status as JSON")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    server_dir = args.server_dir or ms.default_server_dir()
    try:
        if args.action == "start":
            res = start_background_remote(server_dir, port=args.port, idle_hibernate_minutes=args.idle_hibernate)
        elif args.action == "stop":
            res = stop_background_remote(server_dir)
        elif args.action == "rotate-pin":
            res = rotate_remote_pin(server_dir, port=args.port)
        else:
            res = get_remote_status(server_dir, port=args.port)
    except (ValueError, FileNotFoundError, OSError) as exc:
        if args.json:
            print(json.dumps({"error": str(exc)}))
        else:
            print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(res))
    else:
        state = "RUNNING" if res["running"] else "STOPPED"
        print(f"Phone Remote: {state}")
        if res["running"]:
            print(f"Phone URL:    {res['url']}")
            print(f"PIN:          {res['pin']}")
            print(f"Auto-Sleep:   {res['idle_hibernate_minutes']} min")
            print(f"PID:          {res['pid']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
