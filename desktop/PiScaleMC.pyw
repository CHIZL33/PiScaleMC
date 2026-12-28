#!/usr/bin/env python3
"""PiScaleMC Desktop App windowed launcher (no black console window on Windows).

Starts desktop/app_server.py on an ephemeral loopback port and opens Microsoft
Edge or Google Chrome in chromeless standalone app-window mode (--app=<url>)
with an isolated temporary profile directory. Cleanly shuts down the backend
server and any managed child process when the window exits.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
from pathlib import Path
from typing import List, Optional

DESKTOP_DIR = Path(__file__).resolve().parent
if str(DESKTOP_DIR) not in sys.path:
    sys.path.insert(0, str(DESKTOP_DIR))

import app_server  # noqa: E402


def find_app_browser() -> Optional[str]:
    """Locate Edge or Chrome for chromeless --app= window mode."""
    candidates: List[str] = []
    if sys.platform == "win32":
        program_files = os.environ.get("ProgramFiles", r"C:\Program Files")
        program_files_x86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
        local_app_data = os.environ.get("LOCALAPPDATA", "")
        candidates.extend([
            str(Path(program_files_x86) / "Microsoft" / "Edge" / "Application" / "msedge.exe"),
            str(Path(program_files) / "Microsoft" / "Edge" / "Application" / "msedge.exe"),
            str(Path(program_files) / "Google" / "Chrome" / "Application" / "chrome.exe"),
            str(Path(program_files_x86) / "Google" / "Chrome" / "Application" / "chrome.exe"),
        ])
        if local_app_data:
            candidates.append(str(Path(local_app_data) / "Google" / "Chrome" / "Application" / "chrome.exe"))
    elif sys.platform == "darwin":
        candidates.extend([
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
        ])
    else:
        for name in ("google-chrome", "chromium", "chromium-browser", "microsoft-edge"):
            found = shutil.which(name)
            if found:
                return found

    for path in candidates:
        if Path(path).is_file():
            return path
    return None


def main() -> int:
    httpd, state = app_server.create_server(host="127.0.0.1", port=0)
    port = httpd.server_address[1]
    url = f"http://127.0.0.1:{port}/"

    server_thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    server_thread.start()

    browser_bin = find_app_browser()
    profile_dir: Optional[str] = None
    try:
        if browser_bin:
            profile_dir = tempfile.mkdtemp(prefix="piscalemc-app-")
            proc = subprocess.Popen(
                [
                    browser_bin,
                    f"--app={url}",
                    "--window-size=1180,760",
                    f"--user-data-dir={profile_dir}",
                    "--no-first-run",
                    "--no-default-browser-check",
                ],
                shell=False,
            )
            proc.wait()
        else:
            webbrowser.open(url)
            # Keep backend alive until process is interrupted when falling back to system browser
            while server_thread.is_alive():
                time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        state.procs.stop(timeout=5.0)
        httpd.shutdown()
        httpd.server_close()
        if profile_dir:
            shutil.rmtree(profile_dir, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
