#!/usr/bin/env python3
"""1-Click Zero-Install Public Setup helpers for PiScaleMC.

Zero external dependencies (Python stdlib only). Reuses manage_server.py for
server.properties updates and 6-point security auditing.

Capabilities:
- Cross-platform portable playit.gg agent download & headless process runner
- SHA-512 verified MCXboxBroadcast Geyser extension install & device-code parser
- Geyser NetherNet + Warden NXS hidden-IP config patcher (with .bak backup)
- 6/6 server.properties hardening enforcement
- Offline 1-tap minecraft://?addExternalServer=... Friend Invite generator
"""

from __future__ import annotations

import collections
import hashlib
import html
import ipaddress
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import urlparse
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional, Tuple
from urllib.parse import quote

LAUNCHER_DIR = Path(__file__).resolve().parent
if str(LAUNCHER_DIR) not in sys.path:
    sys.path.insert(0, str(LAUNCHER_DIR))

import manage_server as ms  # noqa: E402

USER_AGENT = "PiScaleMC/1.3.1"
PLAYIT_RELEASE_API = "https://api.github.com/repos/playit-cloud/playit-agent/releases/latest"
MCXBOX_MODRINTH_API = "https://api.modrinth.com/v2/project/mcxboxbroadcast/version"
MINEKUBE_RELEASE_API = "https://api.github.com/repos/minekube/connect-java/releases/latest"
MINEKUBE_DASHBOARD_URL = "https://connect.minekube.com/"
WARDEN_PANEL_URL = "https://panel.warden.cloud/"
MICROSOFT_LINK_URL = "https://www.microsoft.com/link"

CLAIM_URL_RE = re.compile(r"https://playit\.gg/claim/[A-Za-z0-9_-]+")
TUNNEL_ADDR_RE = re.compile(
    r"\b([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.(?:gl\.joinmc\.link|gl\.at\.ply\.gg|ply\.gg)(?::\d{1,5})?)\b"
)
MINEKUBE_ADDR_RE = re.compile(r"\b([a-z0-9][a-z0-9-]{1,62}\.play\.minekube\.net)\b", re.IGNORECASE)
MINEKUBE_CLAIM_RE = re.compile(r"https://(?:app|connect)\.minekube\.com/[^\s\"'<>]+")
ENDPOINT_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,30}[a-z0-9]$")
WARDEN_URL_RE = re.compile(r"https://[A-Za-z0-9.-]+(?:/[^\s\"'<>]*)?")
MS_CODE_RE = re.compile(r"(?:enter\s+the\s+code|code[:\s]+)\s*([A-Z0-9]{4,12}(?:-[A-Z0-9]{4,8})?)", re.IGNORECASE)
HOSTNAME_RE = re.compile(
    r"^(?=.{1,253}$)(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)*"
    r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$"
)
MAX_LOG_LINES = 200
MAX_BINARY_BYTES = 80 * 1024 * 1024
MAX_EXTENSION_BYTES = 40 * 1024 * 1024
MAX_MINEKUBE_BYTES = 100 * 1024 * 1024
PLAYIT_LOG_STOPWORDS = frozenset({"REQUIRED", "SUCCESS", "PENDING", "LOADING", "STARTED", "STOPPED", "INVALID"})


def _playit_binary_name(platform_name: Optional[str] = None) -> str:
    plat = (platform_name or sys.platform).lower()
    return "playit.exe" if plat.startswith("win") else "playit"


def find_playit_binary(server_dir: Optional[Path] = None) -> Optional[Path]:
    """Locate portable server_dir/.tools/playit(.exe) first, then system PATH."""
    if server_dir is not None:
        local_bin = Path(server_dir) / ".tools" / _playit_binary_name()
        if local_bin.is_file():
            return local_bin
    found = shutil.which("playit")
    if found:
        return Path(found)
    return None


def select_playit_asset(
    assets: List[Dict[str, Any]],
    platform_name: Optional[str] = None,
    machine: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Choose the best official playit-agent release asset for this OS/CPU."""
    plat = (platform_name or sys.platform).lower()
    arch = (machine or platform.machine()).lower()

    if plat.startswith("win") or plat == "windows":
        if arch in ("amd64", "x86_64", "x64"):
            preferred = ("playit-windows-x86_64-signed.exe", "playit-windows-x86_64.exe")
        elif arch in ("x86", "i386", "i686"):
            preferred = ("playit-windows-x86-signed.exe", "playit-windows-x86.exe")
        else:
            preferred = ("playit-windows-x86_64-signed.exe", "playit-windows-x86_64.exe")
    elif plat.startswith("linux"):
        if arch in ("aarch64", "arm64"):
            preferred = ("playit-cli-linux-aarch64", "playit-linux-aarch64")
        elif arch in ("x86_64", "amd64", "x64"):
            preferred = ("playit-cli-linux-amd64", "playit-linux-amd64")
        elif arch in ("armv7l", "armv7", "armhf"):
            preferred = ("playit-cli-linux-armv7", "playit-linux-armv7")
        elif arch in ("i386", "i686", "x86"):
            preferred = ("playit-cli-linux-i686", "playit-linux-i686")
        else:
            return None
    elif plat == "darwin" or plat == "macos":
        preferred = ("playit-macos-universal.tar.gz",)
    else:
        return None

    by_name = {
        str(a.get("name", "")): a
        for a in assets
        if isinstance(a, dict) and a.get("browser_download_url")
    }
    for name in preferred:
        if name in by_name:
            return by_name[name]
    return None


def _http_get_json(url: str, timeout: float = 15.0) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _http_download_bytes(url: str, max_bytes: int, timeout: float = 60.0) -> bytes:
    if not url.startswith("https://"):
        raise ValueError(f"Refusing non-HTTPS download URL: {url!r}")
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    chunks: List[bytes] = []
    total = 0
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        while True:
            buf = resp.read(65536)
            if not buf:
                break
            total += len(buf)
            if total > max_bytes:
                raise ValueError(f"Download exceeded {max_bytes // (1024 * 1024)} MB safety limit.")
            chunks.append(buf)
    return b"".join(chunks)


def _extract_playit_from_tar_gz(archive_bytes: bytes, dest_path: Path) -> int:
    """Safely extract only the playit executable from a macOS .tar.gz archive."""
    import io

    with tarfile.open(fileobj=io.BytesIO(archive_bytes), mode="r:gz") as tf:
        target_member: Optional[tarfile.TarInfo] = None
        for member in tf.getmembers():
            raw_name = member.name.replace("\\", "/")
            if raw_name.startswith("/") or ".." in raw_name.split("/"):
                raise ValueError(f"Unsafe path in archive: {member.name!r}")
            if member.issym() or member.islnk():
                raise ValueError(f"Refusing symlink/hardlink in archive: {member.name!r}")
            if member.isfile() and Path(raw_name).name == "playit":
                target_member = member
                break
        if target_member is None:
            raise ValueError("Archive did not contain a 'playit' executable.")
        extracted = tf.extractfile(target_member)
        if extracted is None:
            raise ValueError("Failed to read 'playit' binary from archive.")
        data = extracted.read(MAX_BINARY_BYTES + 1)
        if len(data) > MAX_BINARY_BYTES:
            raise ValueError("Extracted playit binary exceeds safety limit.")
    tmp_path = dest_path.with_suffix(dest_path.suffix + ".tmp")
    tmp_path.write_bytes(data)
    tmp_path.replace(dest_path)
    return len(data)


def install_playit_agent(
    server_dir: Path,
    release_api_url: str = PLAYIT_RELEASE_API,
    platform_name: Optional[str] = None,
    machine: Optional[str] = None,
    timeout: float = 60.0,
) -> Dict[str, Any]:
    """Download the official playit.gg agent into <server_dir>/.tools/."""
    server_dir = Path(server_dir)
    release = _http_get_json(release_api_url, timeout=min(timeout, 20.0))
    if not isinstance(release, dict):
        raise ValueError("Unexpected response from playit.gg GitHub release API.")
    assets = release.get("assets") or []
    asset = select_playit_asset(assets, platform_name=platform_name, machine=machine)
    if asset is None:
        plat = platform_name or sys.platform
        arch = machine or platform.machine()
        raise ValueError(f"No official playit.gg binary found for {plat}/{arch}.")

    asset_name = str(asset["name"])
    download_url = str(asset["browser_download_url"])
    tag = str(release.get("tag_name") or "latest")

    tools_dir = server_dir / ".tools"
    tools_dir.mkdir(parents=True, exist_ok=True)
    dest = tools_dir / _playit_binary_name(platform_name)

    raw = _http_download_bytes(download_url, max_bytes=MAX_BINARY_BYTES, timeout=timeout)
    if asset_name.endswith(".tar.gz"):
        written = _extract_playit_from_tar_gz(raw, dest)
    else:
        tmp_path = dest.with_suffix(dest.suffix + ".tmp")
        tmp_path.write_bytes(raw)
        tmp_path.replace(dest)
        written = len(raw)

    if not (platform_name or sys.platform).lower().startswith("win"):
        mode = dest.stat().st_mode
        dest.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    return {
        "ok": True,
        "path": str(dest),
        "version": tag,
        "asset": asset_name,
        "size_bytes": written,
    }


def _parse_playit_line(line: str, state: Dict[str, Any]) -> None:
    m_claim = CLAIM_URL_RE.search(line)
    if m_claim:
        state["claim_url"] = m_claim.group(0)
    for m_addr in TUNNEL_ADDR_RE.finditer(line):
        addr = m_addr.group(1)
        if addr not in state["tunnels"]:
            state["tunnels"].append(addr)


class PlayitAgentManager:
    """Manages a single headless playit.gg child process (no console window)."""

    def __init__(self, server_dir: Path) -> None:
        self.server_dir = Path(server_dir)
        self._lock = threading.Lock()
        self._proc: Optional[subprocess.Popen[str]] = None
        self._started_at: Optional[float] = None
        self._exit_code: Optional[int] = None
        self._lines: Deque[str] = collections.deque(maxlen=MAX_LOG_LINES)
        self._parsed: Dict[str, Any] = {"claim_url": None, "tunnels": []}
        self._reader_thread: Optional[threading.Thread] = None

    def _refresh_locked(self) -> None:
        if self._proc is not None:
            rc = self._proc.poll()
            if rc is not None:
                self._exit_code = int(rc)
                self._proc = None

    def _reader_loop(self, proc: subprocess.Popen[str]) -> None:
        stream = proc.stdout
        if stream is None:
            return
        try:
            for raw_line in stream:
                line = raw_line.rstrip("\r\n")
                if not line:
                    continue
                with self._lock:
                    self._lines.append(line)
                    _parse_playit_line(line, self._parsed)
        except OSError:
            pass
        finally:
            with self._lock:
                if self._proc is proc:
                    rc = proc.poll()
                    if rc is not None:
                        self._exit_code = int(rc)
                        self._proc = None

    def start(self, auto_install: bool = False) -> Dict[str, Any]:
        with self._lock:
            self._refresh_locked()
            if self._proc is not None:
                return self._status_locked()
        bin_path = find_playit_binary(self.server_dir)
        if bin_path is None:
            if not auto_install:
                raise FileNotFoundError("playit.gg agent not installed yet. Click Install & Start.")
            install_playit_agent(self.server_dir)
            bin_path = find_playit_binary(self.server_dir)
            if bin_path is None:
                raise FileNotFoundError("playit.gg binary missing after install.")

        cmd = [str(bin_path), "--stdout"]
        kwargs: Dict[str, Any] = {
            "cwd": str(self.server_dir),
            "stdout": subprocess.PIPE,
            "stderr": subprocess.STDOUT,
            "stdin": subprocess.DEVNULL,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "bufsize": 1,
            "shell": False,
        }
        if sys.platform == "win32":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

        with self._lock:
            self._refresh_locked()
            if self._proc is not None:
                return self._status_locked()
            self._lines.clear()
            self._parsed = {"claim_url": None, "tunnels": []}
            self._exit_code = None
            proc = subprocess.Popen(cmd, **kwargs)
            self._proc = proc
            self._started_at = time.monotonic()
            self._reader_thread = threading.Thread(
                target=self._reader_loop,
                args=(proc,),
                name="piscalemc-playit-reader",
                daemon=True,
            )
            self._reader_thread.start()
            return self._status_locked()

    def stop(self, timeout: float = 5.0) -> Dict[str, Any]:
        with self._lock:
            proc = self._proc
            self._proc = None
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                proc.kill()
                try:
                    proc.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    pass
            except OSError:
                pass
            with self._lock:
                self._exit_code = proc.poll()
        with self._lock:
            return self._status_locked()

    def _status_locked(self) -> Dict[str, Any]:
        self._refresh_locked()
        bin_path = find_playit_binary(self.server_dir)
        running = self._proc is not None
        uptime = int(time.monotonic() - self._started_at) if (running and self._started_at is not None) else 0
        return {
            "installed": bin_path is not None,
            "binary_path": str(bin_path) if bin_path else None,
            "running": running,
            "pid": self._proc.pid if (running and self._proc is not None) else None,
            "uptime_sec": uptime,
            "exit_code": self._exit_code,
            "claim_url": self._parsed.get("claim_url"),
            "tunnels": list(self._parsed.get("tunnels", [])),
            "recent_lines": list(self._lines)[-12:],
        }

    def status(self) -> Dict[str, Any]:
        with self._lock:
            return self._status_locked()


def _select_mcxbox_file(versions: List[Dict[str, Any]]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Pick newest Geyser MCXboxBroadcastExtension.jar entry with SHA-512 hash."""
    candidates: List[Tuple[int, Dict[str, Any], Dict[str, Any]]] = []
    for ver in versions:
        if not isinstance(ver, dict):
            continue
        loaders = [str(x).lower() for x in (ver.get("loaders") or [])]
        files = ver.get("files") or []
        for fobj in files:
            if not isinstance(fobj, dict):
                continue
            fname = str(fobj.get("filename") or "")
            url = str(fobj.get("url") or "")
            sha512 = str((fobj.get("hashes") or {}).get("sha512") or "").lower()
            if not fname.lower().endswith(".jar") or not url.startswith("https://") or len(sha512) != 128:
                continue
            score = 0
            if "geyser" in loaders:
                score += 4
            if fname == "MCXboxBroadcastExtension.jar":
                score += 2
            if fobj.get("primary"):
                score += 1
            candidates.append((score, ver, fobj))
    if not candidates:
        raise ValueError("No verified MCXboxBroadcast Geyser .jar with SHA-512 hash found on Modrinth.")
    candidates.sort(key=lambda item: item[0], reverse=True)
    _, best_ver, best_file = candidates[0]
    return best_ver, best_file


def install_mcxbox_broadcast(
    server_dir: Path,
    api_url: str = MCXBOX_MODRINTH_API,
    timeout: float = 60.0,
) -> Dict[str, Any]:
    """Install SHA-512 verified MCXboxBroadcastExtension.jar into Geyser extensions/."""
    server_dir = Path(server_dir)
    versions = _http_get_json(api_url, timeout=min(timeout, 20.0))
    if not isinstance(versions, list):
        raise ValueError("Unexpected response from Modrinth API for MCXboxBroadcast.")
    ver, fobj = _select_mcxbox_file(versions)

    raw_name = Path(str(fobj["filename"])).name
    if not raw_name.lower().endswith(".jar") or raw_name in (".", ".."):
        raise ValueError(f"Unsafe extension filename: {raw_name!r}")
    expected_sha512 = str(fobj["hashes"]["sha512"]).lower()
    url = str(fobj["url"])

    ext_dir = server_dir / "plugins" / "Geyser-Spigot" / "extensions"
    ext_dir.mkdir(parents=True, exist_ok=True)
    dest = ext_dir / raw_name
    tmp_path = dest.with_suffix(dest.suffix + ".tmp")

    data = _http_download_bytes(url, max_bytes=MAX_EXTENSION_BYTES, timeout=timeout)
    actual_sha512 = hashlib.sha512(data).hexdigest().lower()
    if actual_sha512 != expected_sha512:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise ValueError(
            f"SHA-512 mismatch for {raw_name}: expected {expected_sha512[:16]}..., got {actual_sha512[:16]}..."
        )
    tmp_path.write_bytes(data)
    tmp_path.replace(dest)

    return {
        "ok": True,
        "filename": raw_name,
        "version": str(ver.get("version_number") or ver.get("name") or "latest"),
        "sha512": expected_sha512,
        "path": str(dest),
        "size_bytes": len(data),
        "restart_required": True,
    }


def read_mcxbox_status(server_dir: Path) -> Dict[str, Any]:
    """Inspect MCXboxBroadcast installation and scan latest.log for device login code."""
    server_dir = Path(server_dir)
    ext_dir = server_dir / "plugins" / "Geyser-Spigot" / "extensions"
    jars = sorted(ext_dir.glob("*MCXboxBroadcast*.jar")) if ext_dir.is_dir() else []
    jar_path = str(jars[0]) if jars else None
    config_path = ext_dir / "mcxboxbroadcast" / "config.yml"

    device_url: Optional[str] = None
    device_code: Optional[str] = None
    authenticated = False

    log_path = server_dir / "logs" / "latest.log"
    if log_path.is_file():
        try:
            lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-300:]
        except OSError:
            lines = []
        for line in lines:
            low = line.lower()
            if "microsoft.com/link" in low or "microsoft.com/devicelogin" in low:
                device_url = MICROSOFT_LINK_URL
                m_code = MS_CODE_RE.search(line)
                if m_code:
                    cand = m_code.group(1).upper()
                    if cand not in PLAYIT_LOG_STOPWORDS:
                        device_code = cand
            elif "mcxboxbroadcast" in low and ("code" in low):
                m_code = MS_CODE_RE.search(line)
                if m_code:
                    cand = m_code.group(1).upper()
                    if cand not in PLAYIT_LOG_STOPWORDS:
                        device_code = cand
                        if device_url is None:
                            device_url = MICROSOFT_LINK_URL
            if "created xbox live session" in low or "successfully authenticated" in low:
                authenticated = True

    return {
        "installed": bool(jars),
        "jar_path": jar_path,
        "jar_name": jars[0].name if jars else None,
        "config_exists": config_path.is_file(),
        "config_path": str(config_path) if config_path.is_file() else None,
        "device_url": device_url,
        "device_code": device_code,
        "authenticated": authenticated,
    }


def validate_host_port(endpoint: str) -> Tuple[str, int]:
    """Strictly validate a host:port string (no spaces, quotes, YAML chars)."""
    raw = str(endpoint or "").strip()
    if not raw or any(ch in raw for ch in ("\r", "\n", "\x00", " ", "\t", "'", '"', "[", "]", "{", "}", "#")):
        raise ValueError("Endpoint must be formatted as host:port (e.g. 203.0.113.10:37178).")
    if ":" not in raw:
        raise ValueError("Endpoint must include a port (host:port).")
    host, port_str = raw.rsplit(":", 1)
    host = host.strip()
    port_str = port_str.strip()
    if not host or not port_str.isdigit():
        raise ValueError("Endpoint must be formatted as host:port with a numeric port.")
    port = int(port_str)
    if not (1 <= port <= 65535):
        raise ValueError("Port must be between 1 and 65535.")
    is_valid_ip = False
    try:
        ipaddress.IPv4Address(host)
        is_valid_ip = True
    except ipaddress.AddressValueError:
        pass
    if not is_valid_ip and not HOSTNAME_RE.match(host):
        raise ValueError(f"Invalid hostname or IPv4 address: {host!r}.")
    return host, port


def _find_top_level_block(lines: List[str], key: str) -> Tuple[int, int]:
    """Return [start_idx, end_idx) for a top-level YAML key block."""
    start = -1
    prefix = f"{key}:"
    for i, line in enumerate(lines):
        if line.startswith(prefix):
            start = i
            break
    if start < 0:
        return -1, -1
    end = len(lines)
    for j in range(start + 1, len(lines)):
        stripped = lines[j].strip()
        if not stripped or stripped.startswith("#"):
            continue
        if len(lines[j]) - len(lines[j].lstrip(" ")) == 0:
            end = j
            break
    return start, end


def _set_yaml_key_in_range(
    lines: List[str],
    start: int,
    end: int,
    indent: int,
    key: str,
    value_text: str,
    drop_list_items: bool = False,
) -> Tuple[List[str], int]:
    """Set or insert a YAML key at exact indentation inside lines[start:end]."""
    pad = " " * indent
    key_prefix = f"{pad}{key}:"
    for i in range(start, end):
        if lines[i].startswith(key_prefix):
            lines[i] = f"{key_prefix} {value_text}".rstrip()
            if drop_list_items:
                j = i + 1
                while j < end:
                    lst = lines[j].lstrip(" ")
                    cur_indent = len(lines[j]) - len(lst)
                    if lst.strip() == "" or lst.startswith("#"):
                        break
                    if cur_indent > indent or (cur_indent == indent and lst.startswith("- ")):
                        del lines[j]
                        end -= 1
                        continue
                    break
            return lines, end
    insert_at = end
    lines.insert(insert_at, f"{key_prefix} {value_text}".rstrip())
    return lines, end + 1


def _find_nested_block(lines: List[str], start: int, end: int, indent: int, key: str) -> Tuple[int, int]:
    pad = " " * indent
    key_prefix = f"{pad}{key}:"
    blk_start = -1
    for i in range(start, end):
        if lines[i].startswith(key_prefix):
            blk_start = i
            break
    if blk_start < 0:
        return -1, -1
    blk_end = end
    for j in range(blk_start + 1, end):
        stripped = lines[j].strip()
        if not stripped or stripped.startswith("#"):
            continue
        cur_indent = len(lines[j]) - len(lines[j].lstrip(" "))
        if cur_indent <= indent:
            blk_end = j
            break
    return blk_start, blk_end


def configure_geyser_hidden_ip(
    server_dir: Path,
    playit_udp_endpoint: str,
    webrtc_port: int = 19133,
) -> Dict[str, Any]:
    """Patch Geyser-Spigot/config.yml for NetherNet + Warden NXS + hidden IP."""
    host, port = validate_host_port(playit_udp_endpoint)
    if isinstance(webrtc_port, bool) or not isinstance(webrtc_port, int) or not (1 <= webrtc_port <= 65535):
        raise ValueError("webrtc_port must be an integer between 1 and 65535.")

    cfg_path = Path(server_dir) / "plugins" / "Geyser-Spigot" / "config.yml"
    if not cfg_path.is_file():
        raise FileNotFoundError(f"Geyser config not found at {cfg_path}")

    original = cfg_path.read_text(encoding="utf-8", errors="replace")
    bak_path = cfg_path.with_name("config.yml.bak")
    if not bak_path.is_file():
        bak_path.write_text(original, encoding="utf-8", newline="\n")

    lines = original.splitlines()
    b_start, b_end = _find_top_level_block(lines, "bedrock")
    if b_start < 0:
        lines.append("bedrock:")
        b_start = len(lines) - 1
        b_end = len(lines)

    endpoint_str = f"{host}:{port}"
    lines, b_end = _set_yaml_key_in_range(lines, b_start + 1, b_end, 2, "webrtc-port", str(webrtc_port))
    lines, b_end = _set_yaml_key_in_range(lines, b_start + 1, b_end, 2, "transport", "both")

    for i in range(b_start + 1, b_end):
        if lines[i].startswith("  enable-proxy-protocol:"):
            lines[i] = "  enable-proxy-protocol: false"

    s_start, s_end = _find_nested_block(lines, b_start + 1, b_end, 2, "signaling")
    if s_start < 0:
        lines.insert(b_end, "  signaling:")
        s_start = b_end
        s_end = b_end + 1
        b_end += 1

    lines, s_end = _set_yaml_key_in_range(lines, s_start + 1, s_end, 4, "mode", "nxs")
    lines, s_end = _set_yaml_key_in_range(
        lines,
        s_start + 1,
        s_end,
        4,
        "advertise-addresses",
        f'["{endpoint_str}"]',
        drop_list_items=True,
    )
    lines, s_end = _set_yaml_key_in_range(lines, s_start + 1, s_end, 4, "stun-discovery", "false")

    updated_text = "\n".join(lines) + "\n"
    tmp_path = cfg_path.with_suffix(".yml.tmp")
    tmp_path.write_text(updated_text, encoding="utf-8", newline="\n")
    tmp_path.replace(cfg_path)

    return {
        "ok": True,
        "backup": str(bak_path),
        "applied": {
            "transport": "both",
            "webrtc_port": webrtc_port,
            "signaling_mode": "nxs",
            "advertise_addresses": [endpoint_str],
            "stun_discovery": False,
        },
        "restart_required": True,
    }


def configure_mcxbox_remote(server_dir: Path, bedrock_endpoint: str) -> Dict[str, Any]:
    """Update MCXboxBroadcast remote-address/remote-port if config.yml exists."""
    host, port = validate_host_port(bedrock_endpoint)
    cfg_path = Path(server_dir) / "plugins" / "Geyser-Spigot" / "extensions" / "mcxboxbroadcast" / "config.yml"
    if not cfg_path.is_file():
        return {
            "ok": False,
            "pending_first_boot": True,
            "message": "Restart server once so MCXboxBroadcast generates config.yml.",
        }
    lines = cfg_path.read_text(encoding="utf-8", errors="replace").splitlines()
    found_addr = False
    found_port = False
    for i, line in enumerate(lines):
        stripped = line.lstrip(" ")
        indent = " " * (len(line) - len(stripped))
        if stripped.startswith("remote-address:"):
            lines[i] = f"{indent}remote-address: {host}"
            found_addr = True
        elif stripped.startswith("remote-port:"):
            lines[i] = f"{indent}remote-port: {port}"
            found_port = True
    if not found_addr:
        lines.append(f"remote-address: {host}")
    if not found_port:
        lines.append(f"remote-port: {port}")
    tmp_path = cfg_path.with_suffix(".yml.tmp")
    tmp_path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    tmp_path.replace(cfg_path)
    return {
        "ok": True,
        "config_path": str(cfg_path),
        "remote_address": host,
        "remote_port": port,
    }


def read_geyser_nxs_status(server_dir: Path) -> Dict[str, Any]:
    """Read key Geyser NetherNet/NXS/STUN fields and Warden operator-link.txt."""
    server_dir = Path(server_dir)
    cfg_path = server_dir / "plugins" / "Geyser-Spigot" / "config.yml"
    op_link_path = server_dir / "plugins" / "Geyser-Spigot" / "nethernet" / "operator-link.txt"

    operator_link: Optional[str] = None
    if op_link_path.is_file():
        try:
            op_text = op_link_path.read_text(encoding="utf-8", errors="replace")
            m = WARDEN_URL_RE.search(op_text)
            if m:
                operator_link = m.group(0).strip()
        except OSError:
            pass

    if not cfg_path.is_file():
        return {
            "exists": False,
            "transport": None,
            "webrtc_port": None,
            "signaling_mode": None,
            "stun_discovery": None,
            "advertise_addresses": [],
            "auth_type": None,
            "ip_leak_risk": False,
            "operator_link": operator_link,
        }

    lines = cfg_path.read_text(encoding="utf-8", errors="replace").splitlines()
    transport: Optional[str] = None
    webrtc_port: Optional[int] = None
    signaling_mode: Optional[str] = None
    stun_discovery: Optional[bool] = None
    advertise_addresses: List[str] = []
    auth_type: Optional[str] = None

    b_start, b_end = _find_top_level_block(lines, "bedrock")
    if b_start >= 0:
        for i in range(b_start + 1, b_end):
            line = lines[i]
            if line.startswith("  transport:"):
                transport = line.split(":", 1)[1].strip().strip("'\"")
            elif line.startswith("  webrtc-port:"):
                val = line.split(":", 1)[1].strip()
                if val.isdigit():
                    webrtc_port = int(val)
        s_start, s_end = _find_nested_block(lines, b_start + 1, b_end, 2, "signaling")
        if s_start >= 0:
            for i in range(s_start + 1, s_end):
                line = lines[i]
                if line.startswith("    mode:"):
                    signaling_mode = line.split(":", 1)[1].strip().strip("'\"")
                elif line.startswith("    stun-discovery:"):
                    raw_bool = line.split(":", 1)[1].strip().lower()
                    if raw_bool == "true":
                        stun_discovery = True
                    elif raw_bool == "false":
                        stun_discovery = False
                elif line.startswith("    advertise-addresses:"):
                    rhs = line.split(":", 1)[1].strip()
                    if rhs.startswith("[") and rhs.endswith("]"):
                        inner = rhs[1:-1].strip()
                        if inner:
                            advertise_addresses = [
                                item.strip().strip("'\"")
                                for item in inner.split(",")
                                if item.strip().strip("'\"")
                            ]
                    else:
                        j = i + 1
                        while j < s_end:
                            lst = lines[j].lstrip(" ")
                            if lst.startswith("- "):
                                val = lst[2:].strip().strip("'\"")
                                if val:
                                    advertise_addresses.append(val)
                                j += 1
                                continue
                            break

    j_start, j_end = _find_top_level_block(lines, "java")
    if j_start >= 0:
        for i in range(j_start + 1, j_end):
            if lines[i].startswith("  auth-type:"):
                auth_type = lines[i].split(":", 1)[1].strip().strip("'\"")

    return {
        "exists": True,
        "transport": transport,
        "webrtc_port": webrtc_port,
        "signaling_mode": signaling_mode,
        "stun_discovery": stun_discovery,
        "advertise_addresses": advertise_addresses,
        "auth_type": auth_type,
        "ip_leak_risk": bool(stun_discovery is True),
        "operator_link": operator_link,
    }


def enforce_public_hardening(server_dir: Path) -> Dict[str, Any]:
    """Enforce all 6 hardened server.properties settings for public sharing."""
    server_dir = Path(server_dir)
    updates = {
        "online-mode": "true",
        "white-list": "true",
        "enforce-whitelist": "true",
        "enable-rcon": "false",
        "enable-query": "false",
        "hide-online-players": "true",
    }
    ms.update_properties(server_dir / "server.properties", updates)
    return ms.audit_server_security(server_dir)


def _clean_text(raw: str, max_len: int = 80) -> str:
    cleaned = re.sub(r"[\r\n\x00-\x1f\x7f]+", " ", str(raw or "")).strip()
    return cleaned[:max_len]


def build_friend_invite(
    server_name: str,
    java_address: str = "",
    bedrock_address: str = "",
    bedrock_port: int = 19132,
    xbox_gamertag: str = "",
) -> Dict[str, Any]:
    """Generate 1-tap minecraft:// URI, plain-text invite, and offline invite.html."""
    clean_name = _clean_text(server_name or "Minecraft Server", 48) or "Minecraft Server"
    clean_java = _clean_text(java_address, 160)
    clean_bhost = _clean_text(bedrock_address, 160)
    clean_tag = _clean_text(xbox_gamertag, 32)
    if isinstance(bedrock_port, bool) or not isinstance(bedrock_port, int) or not (1 <= bedrock_port <= 65535):
        raise ValueError("bedrock_port must be an integer between 1 and 65535.")

    # If user pasted host:port into bedrock_address, split it cleanly.
    if clean_bhost and ":" in clean_bhost:
        h, p_str = clean_bhost.rsplit(":", 1)
        if p_str.strip().isdigit() and 1 <= int(p_str.strip()) <= 65535:
            clean_bhost = h.strip()
            bedrock_port = int(p_str.strip())

    bedrock_uri = ""
    if clean_bhost:
        bedrock_uri = f"minecraft://?addExternalServer={quote(clean_name, safe='')}|{clean_bhost}:{bedrock_port}"

    lines = [f"Join {clean_name}! (No app install needed)"]
    if clean_java:
        lines.append(f"Java Edition: {clean_java}")
    if clean_bhost:
        lines.append(f"Bedrock (Phone / PC): {clean_bhost} (Port: {bedrock_port})")
    if bedrock_uri:
        lines.append(f"1-Tap Add (Bedrock): {bedrock_uri}")
    if clean_tag:
        lines.append(f"Consoles (Xbox / Switch / PS): Add Xbox friend '{clean_tag}' and join from the Friends tab!")
    copy_text = "\n".join(lines)

    esc_name = html.escape(clean_name)
    esc_java = html.escape(clean_java)
    esc_bhost = html.escape(clean_bhost)
    esc_tag = html.escape(clean_tag)
    esc_uri = html.escape(bedrock_uri, quote=True)

    sections: List[str] = []
    if clean_java:
        sections.append(
            f'<div class="card"><h2>Java Edition (PC / Mac / Linux)</h2>'
            f'<div class="addr">{esc_java}</div></div>'
        )
    if clean_bhost:
        btn = f'<a class="btn" href="{esc_uri}">Tap to Add in Minecraft Bedrock</a>' if bedrock_uri else ""
        sections.append(
            f'<div class="card"><h2>Bedrock Edition (iPhone / Android / Windows)</h2>'
            f'<div class="addr">{esc_bhost} : {bedrock_port}</div>{btn}</div>'
        )
    if clean_tag:
        sections.append(
            f'<div class="card"><h2>Consoles (Xbox / PlayStation / Switch)</h2>'
            f'<p>Add Xbox friend <strong>{esc_tag}</strong>, open Minecraft, and tap Join under the Friends tab.</p></div>'
        )
    body_html = "\n".join(sections) if sections else '<div class="card"><p>No addresses configured yet.</p></div>'

    invite_html = (
        "<!doctype html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width,initial-scale=1">\n'
        f"<title>Join {esc_name}</title>\n"
        "<style>\n"
        "body{margin:0;padding:24px;background:#0B0C0E;color:#E6E8EC;font-family:system-ui,-apple-system,sans-serif;max-width:520px;margin-inline:auto;}\n"
        "h1{font-size:22px;margin:0 0 6px;}\n"
        ".sub{color:#8E95A2;font-size:13px;margin:0 0 18px;}\n"
        ".card{background:#121417;border:1px solid #23272E;border-radius:8px;padding:14px 16px;margin-bottom:12px;}\n"
        ".card h2{font-size:12px;text-transform:uppercase;letter-spacing:.04em;color:#8E95A2;margin:0 0 8px;}\n"
        ".addr{font-family:ui-monospace,Consolas,monospace;font-size:15px;word-break:break-all;}\n"
        ".btn{display:inline-block;margin-top:12px;padding:10px 14px;background:#22C55E;color:#052E16;font-weight:700;border-radius:6px;text-decoration:none;}\n"
        "p{margin:0;font-size:14px;line-height:20px;}\n"
        "</style>\n"
        "</head>\n"
        "<body>\n"
        f"<h1>{esc_name}</h1>\n"
        '<p class="sub">Zero-install cross-play invite (Java + Bedrock)</p>\n'
        f"{body_html}\n"
        "</body>\n"
        "</html>\n"
    )

    return {
        "ok": True,
        "server_name": clean_name,
        "bedrock_uri": bedrock_uri,
        "bedrock_port": bedrock_port,
        "copy_text": copy_text,
        "invite_html": invite_html,
    }


def install_minekube_connect(
    server_dir: Path,
    disable_local_geyser: bool = True,
    endpoint_name: str = "",
    api_url: str = MINEKUBE_RELEASE_API,
    timeout: float = 120.0,
) -> Dict[str, Any]:
    """Install SHA-256 verified connect-spigot.jar and configure Paper cleanly."""
    server_dir = Path(server_dir)
    clean_ep = str(endpoint_name or "").strip().lower()
    if clean_ep and not ENDPOINT_NAME_RE.match(clean_ep):
        raise ValueError(
            "endpoint_name must be 3-32 lowercase letters, digits, or hyphens (not starting/ending with '-')."
        )

    release = _http_get_json(api_url, timeout=min(timeout, 20.0))
    if not isinstance(release, dict):
        raise ValueError("Unexpected response from Minekube Connect GitHub release API.")
    assets = release.get("assets") or []
    asset: Optional[Dict[str, Any]] = None
    for item in assets:
        if isinstance(item, dict) and item.get("name") == "connect-spigot.jar":
            asset = item
            break
    if asset is None or not str(asset.get("browser_download_url") or "").startswith("https://"):
        raise ValueError("connect-spigot.jar asset not found in Minekube Connect release.")

    tag = str(release.get("tag_name") or "latest")
    url = str(asset["browser_download_url"])
    digest_raw = str(asset.get("digest") or "").strip().lower()
    expected_sha256 = digest_raw[7:] if digest_raw.startswith("sha256:") else ""

    data = _http_download_bytes(url, max_bytes=MAX_MINEKUBE_BYTES, timeout=timeout)
    actual_sha256 = hashlib.sha256(data).hexdigest().lower()
    if expected_sha256 and actual_sha256 != expected_sha256:
        raise ValueError(
            f"SHA-256 mismatch for connect-spigot.jar: expected {expected_sha256[:16]}..., got {actual_sha256[:16]}..."
        )

    plugins_dir = server_dir / "plugins"
    plugins_dir.mkdir(parents=True, exist_ok=True)
    dest = plugins_dir / "connect-spigot.jar"
    tmp_path = dest.with_suffix(".jar.tmp")
    tmp_path.write_bytes(data)
    tmp_path.replace(dest)

    # Mandatory for 1.19+ players tunneling through Minekube Connect edge.
    props_path = server_dir / "server.properties"
    if props_path.is_file():
        ms.update_properties(props_path, {"enforce-secure-profile": "false"})

    disabled_plugins: List[str] = []
    if disable_local_geyser:
        for pattern in ("Geyser-*.jar", "floodgate-*.jar"):
            for p in sorted(plugins_dir.glob(pattern)):
                if not p.is_file():
                    continue
                target = p.with_name(p.name + ".disabled")
                if target.exists():
                    continue
                p.rename(target)
                disabled_plugins.append(p.name)

    if clean_ep:
        cfg_path = plugins_dir / "connect" / "config.yml"
        if not cfg_path.is_file():
            cfg_path.parent.mkdir(parents=True, exist_ok=True)
            cfg_path.write_text(
                "config:\n"
                "  bind: 0.0.0.0:25565\n"
                "  connect:\n"
                "    enabled: true\n"
                f'    name: "{clean_ep}"\n',
                encoding="utf-8",
                newline="\n",
            )

    return {
        "ok": True,
        "filename": "connect-spigot.jar",
        "version": tag,
        "sha256": actual_sha256,
        "path": str(dest),
        "size_bytes": len(data),
        "disabled_plugins": disabled_plugins,
        "restart_required": True,
    }


def read_minekube_status(server_dir: Path) -> Dict[str, Any]:
    """Inspect Minekube Connect installation, conflicts, and latest.log address."""
    server_dir = Path(server_dir)
    plugins_dir = server_dir / "plugins"
    jar_path = plugins_dir / "connect-spigot.jar"
    geyser_conflict = bool(list(plugins_dir.glob("Geyser-*.jar"))) if plugins_dir.is_dir() else False

    secure_profile_ok = False
    props_path = server_dir / "server.properties"
    if props_path.is_file():
        _, props = ms.read_properties(props_path)
        secure_profile_ok = props.get("enforce-secure-profile", "true").strip().lower() == "false"

    public_address: Optional[str] = None
    claim_url: Optional[str] = None
    connected = False

    log_path = server_dir / "logs" / "latest.log"
    if log_path.is_file():
        try:
            lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-400:]
        except OSError:
            lines = []
        for line in lines:
            m_addr = MINEKUBE_ADDR_RE.search(line)
            if m_addr:
                public_address = m_addr.group(1).lower()
            m_claim = MINEKUBE_CLAIM_RE.search(line)
            if m_claim:
                claim_url = m_claim.group(0).rstrip(".,);]")
            low = line.lower()
            if "[connect]" in low and (
                "your public address" in low
                or "connected to" in low
                or "endpoint name" in low
            ):
                connected = True

    return {
        "installed": jar_path.is_file(),
        "jar_path": str(jar_path) if jar_path.is_file() else None,
        "geyser_conflict": geyser_conflict,
        "secure_profile_ok": secure_profile_ok,
        "public_address": public_address,
        "claim_url": claim_url,
        "dashboard_url": MINEKUBE_DASHBOARD_URL,
        "connected": connected or bool(public_address),
    }


PISCALE_CONNECT_OFFICIAL_URL = "https://connect.piscale.net"
PISCALE_CONNECT_STATES = frozenset({"CONNECTED", "AUTH_ERROR", "CONNECTING", "OFFLINE"})


def _validate_relay_url(relay_url: str) -> str:
    """Require https:// for remote relays; permit http:// only on loopback for tests."""
    raw = str(relay_url or "").strip().rstrip("/")
    parsed = urlparse(raw)
    if parsed.scheme == "https" and parsed.netloc:
        return raw
    if parsed.scheme == "http" and parsed.hostname in ("127.0.0.1", "localhost", "::1"):
        return raw
    raise ValueError("relay_url must use https:// (http:// is allowed only for localhost testing).")


def configure_piscale_connect(
    server_dir: Path,
    endpoint_name: str,
    relay_url: str = PISCALE_CONNECT_OFFICIAL_URL,
    bearer_token: str = "",
    enforcement: str = "warn",
    disable_local_geyser: bool = True,
) -> Dict[str, Any]:
    """Write non-secret config.yml and optional token.json for PiScale Connect.

    Never writes secrets to config.yml and never returns plaintext tokens.
    """
    server_dir = Path(server_dir)
    clean_ep = str(endpoint_name or "").strip().lower()
    if not ENDPOINT_NAME_RE.match(clean_ep):
        raise ValueError(
            "endpoint_name must be 3-32 lowercase letters, digits, or hyphens (not starting/ending with '-')."
        )
    clean_relay = _validate_relay_url(relay_url)
    clean_enforcement = str(enforcement or "warn").strip().lower()
    if clean_enforcement not in ("warn", "require"):
        raise ValueError("enforcement must be 'warn' or 'require'.")

    plugins_dir = server_dir / "plugins"
    data_dir = plugins_dir / "PiScaleConnect"
    data_dir.mkdir(parents=True, exist_ok=True)

    cfg_path = data_dir / "config.yml"
    jwks_url = f"{clean_relay}/.well-known/piscale-connect/keys.json"
    cfg_text = (
        f'endpoint: "{clean_ep}"\n'
        f'relay-url: "{clean_relay}"\n'
        "bedrock-identity:\n"
        f'  enforcement: "{clean_enforcement}"\n'
        f'  jwks-url: "{jwks_url}"\n'
    )
    tmp_cfg = cfg_path.with_suffix(".yml.tmp")
    tmp_cfg.write_text(cfg_text, encoding="utf-8", newline="\n")
    tmp_cfg.replace(cfg_path)

    token_saved = False
    clean_tok = str(bearer_token or "").strip()
    if clean_tok:
        tok_path = data_dir / "token.json"
        tmp_tok = tok_path.with_suffix(".json.tmp")
        tmp_tok.write_text(json.dumps({"token": clean_tok}, indent=2) + "\n", encoding="utf-8", newline="\n")
        tmp_tok.replace(tok_path)
        token_saved = True

    props_path = server_dir / "server.properties"
    if props_path.is_file():
        ms.update_properties(props_path, {"enforce-secure-profile": "false"})

    disabled_plugins: List[str] = []
    if disable_local_geyser and plugins_dir.is_dir():
        for pattern in ("Geyser-*.jar", "floodgate-*.jar"):
            for p in sorted(plugins_dir.glob(pattern)):
                if not p.is_file():
                    continue
                target = p.with_name(p.name + ".disabled")
                if target.exists():
                    continue
                p.rename(target)
                disabled_plugins.append(p.name)

    return {
        "ok": True,
        "endpoint": clean_ep,
        "relay_url": clean_relay,
        "config_path": str(cfg_path),
        "token_saved": token_saved,
        "disabled_plugins": disabled_plugins,
        "restart_required": True,
    }


def read_piscale_connect_status(server_dir: Path) -> Dict[str, Any]:
    """Read honest PiScale Connect status from plugins/PiScaleConnect/status.json.

    Never reads or returns bearer token contents.
    """
    server_dir = Path(server_dir)
    plugins_dir = server_dir / "plugins"
    data_dir = plugins_dir / "PiScaleConnect"
    jar_path = plugins_dir / "PiScaleConnect.jar"
    token_path = data_dir / "token.json"
    status_path = data_dir / "status.json"
    geyser_conflict = bool(list(plugins_dir.glob("Geyser-*.jar"))) if plugins_dir.is_dir() else False

    secure_profile_ok = False
    props_path = server_dir / "server.properties"
    if props_path.is_file():
        _, props = ms.read_properties(props_path)
        secure_profile_ok = props.get("enforce-secure-profile", "true").strip().lower() == "false"

    state = "OFFLINE"
    endpoint = ""
    public_address: Optional[str] = None
    custom_domains: List[str] = []
    last_error = ""
    active_sessions = 0
    if status_path.is_file():
        try:
            raw = json.loads(status_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            raw = {}
        if isinstance(raw, dict):
            cand_state = str(raw.get("state") or "OFFLINE").strip().upper()
            state = cand_state if cand_state in PISCALE_CONNECT_STATES else "OFFLINE"
            endpoint = str(raw.get("endpoint") or "").strip()
            addr = str(raw.get("public_address") or "").strip()
            public_address = addr or None
            if isinstance(raw.get("custom_domains"), list):
                custom_domains = [str(d) for d in raw["custom_domains"] if str(d).strip()]
            last_error = str(raw.get("last_error") or "").strip()
            try:
                active_sessions = max(0, int(raw.get("active_sessions") or 0))
            except (TypeError, ValueError):
                active_sessions = 0

    return {
        "installed": jar_path.is_file(),
        "jar_path": str(jar_path) if jar_path.is_file() else None,
        "configured": (data_dir / "config.yml").is_file(),
        "token_present": token_path.is_file(),
        "state": state,
        "connected": state == "CONNECTED",
        "auth_error": state == "AUTH_ERROR",
        "endpoint": endpoint or None,
        "public_address": public_address,
        "custom_domains": custom_domains,
        "last_error": last_error or None,
        "active_sessions": active_sessions,
        "geyser_conflict": geyser_conflict,
        "secure_profile_ok": secure_profile_ok,
    }


def get_public_share_status(
    server_dir: Path,
    playit_status: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Aggregate PiScale Connect, Minekube Connect, playit, Geyser NXS, MCXboxBroadcast, and security status."""
    server_dir = Path(server_dir)
    if playit_status is None:
        bin_path = find_playit_binary(server_dir)
        playit_info: Dict[str, Any] = {
            "installed": bin_path is not None,
            "binary_path": str(bin_path) if bin_path else None,
            "running": False,
            "pid": None,
            "uptime_sec": 0,
            "exit_code": None,
            "claim_url": None,
            "tunnels": [],
            "recent_lines": [],
        }
    else:
        playit_info = dict(playit_status)

    return {
        "piscale_connect": read_piscale_connect_status(server_dir),
        "minekube": read_minekube_status(server_dir),
        "playit": playit_info,
        "geyser": read_geyser_nxs_status(server_dir),
        "mcxbox": read_mcxbox_status(server_dir),
        "security_audit": ms.audit_server_security(server_dir),
        "warden_panel_url": WARDEN_PANEL_URL,
    }
