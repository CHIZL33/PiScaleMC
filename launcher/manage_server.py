#!/usr/bin/env python3
"""PiScaleMC All-in-One Cross-Platform Control Panel (zero external dependencies).

Works on Windows 11, macOS (Intel & Apple Silicon), Linux PCs, and Raspberry Pi 5.
Provides:
  [1] First-Time Setup Wizard
  [2] Start Server (auto-RAM; uses caffeinate on macOS)
  [3] Turn Features On / Off (atomic server.properties editor)
  [4] Manage Owners, Admins & Whitelist (ops.json / whitelist.json)
  [5] Built-in Tutorials & Guides
  [6] Backups (USB Vault / delta_prune.py)
  [7] Live Telemetry Dashboard (benchmark/serve_dashboard.py)
  [8] Hardware Check (OS, arch, cores, RAM, recommended heap, Java 21)
  [9] Public Tunnel Mode (playit.gg — Zero Port Forwarding)
  [10] Sleep-on-Empty Auto-Hibernate Proxy
"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

LAUNCHER_DIR = Path(__file__).resolve().parent
REPO_ROOT = LAUNCHER_DIR.parent

VALID_USERNAME_RE = re.compile(r"^[A-Za-z0-9_]{3,16}$")

BOOL_FEATURES: Tuple[Tuple[str, str], ...] = (
    ("pvp", "PvP Combat"),
    ("white-list", "Whitelist Only"),
    ("online-mode", "Online Mode (Mojang Auth)"),
    ("allow-flight", "Allow Flight"),
    ("spawn-animals", "Spawn Animals"),
    ("spawn-monsters", "Spawn Monsters"),
)

VALUE_FEATURES: Tuple[Tuple[str, str], ...] = (
    ("difficulty", "Difficulty (peaceful/easy/normal/hard)"),
    ("gamemode", "Default Gamemode (survival/creative/adventure)"),
    ("max-players", "Max Players"),
    ("view-distance", "View Distance (chunks)"),
    ("simulation-distance", "Simulation Distance (chunks)"),
    ("motd", "Server MOTD"),
)

TUTORIALS: Dict[str, Tuple[str, str]] = {
    "setup": (
        "First-Time Setup",
        "\n".join([
            "1. Install OpenJDK 21 (setup-pi.sh / setup-mac.sh / winget Temurin 21).",
            "2. Run option [1] First-Time Setup Wizard or run the OS setup script.",
            "3. Open eula.txt, review https://aka.ms/MinecraftEULA, and set eula=true.",
            "4. Run option [2] Start Server. PiScaleMC auto-sizes your RAM heap safely.",
        ]),
    ),
    "join": (
        "Java + Bedrock Join Info",
        "\n".join([
            "- Java Edition:    <server-ip>:25565 (or play.example.com)",
            "- Bedrock Edition: <server-ip>:19132 (UDP, via Geyser + Floodgate)",
            "Bedrock players do NOT need a Java account when Floodgate is installed.",
        ]),
    ),
    "playit": (
        "playit.gg (No Port Forwarding)",
        "\n".join([
            "1. On Pi 5 / Linux: sudo ./deploy/setup-pi.sh --install-playit --enable-firewall",
            "2. Run `playit setup` once to claim the tunnel in your browser.",
            "3. Create a TCP tunnel -> 127.0.0.1:25565 (Java) and UDP -> 127.0.0.1:19132 (Bedrock).",
            "4. Your home IP stays hidden and no router port-forwarding is needed!",
        ]),
    ),
    "admins": (
        "Owner & Admin Commands",
        "\n".join([
            "- Owner = OP level 4 (full server + stop/op control).",
            "- Admin = OP level 3 (kick/ban/gamemode/tp, no stop/op).",
            "- IMPORTANT: For online-mode servers, after a player joins for the first time,",
            "  prefer running `op <Name>` in the live server console so Mojang's exact UUID",
            "  is recorded (offline UUIDs generated pre-join may differ in online-mode=true).",
            "- In-game PiScaleMC admin commands: /piscalemc status|profile|telemetry|flush",
        ]),
    ),
    "custom_domain": (
        "Free Custom Domain (No playit.gg Premium)",
        "\n".join([
            "Use your own domain (e.g. play.example.com) with a FREE playit.gg tunnel:",
            "1. Unwrap playit.gg's hidden relay host + port (RFC 2782 forbids SRV -> SRV):",
            "     nslookup -type=SRV _minecraft._tcp.<your-tunnel>.gl.joinmc.link",
            "   (Or paste it into Desktop App -> Tunnel -> Custom Domain to auto-unwrap.)",
            "2. Name.com DNS (Java, NO port number needed):",
            "     Type: SRV | Host: _minecraft._tcp.play | Priority: 0 | TTL: 300",
            "     Answer: 5 <UNWRAPPED_PORT> <UNWRAPPED_HOST>  (NO leading 0!)",
            "   Cloudflare DNS: set Proxy Status to DNS only (gray cloud).",
            "3. Bedrock Edition (ignores SRV, must use a separate subdomain!):",
            "     Type: CNAME | Host: bedrock | Answer: <your-playit-bedrock-host>",
            "   Bedrock players enter bedrock.example.com + the assigned UDP port.",
            "4. Click 'Verify Live DNS' in the Tunnel tab. Full guide: docs/DOMAIN_SETUP.md",
        ]),
    ),
    "no_domain_fallback": (
        "No Domain, Phone, or Can't Run playit.gg (Fallbacks)",
        "\n".join([
            "Pick the option that fits your setup:",
            "- No domain, playit.gg works:",
            "  Share your free *.gl.joinmc.link (Java) and *.gl.at.ply.gg:<port> (Bedrock)",
            "  directly, or grab a free DuckDNS subdomain (yourname.duckdns.org).",
            "- Friends playing on phones (iOS / Android):",
            "  Phone players NEVER need playit.gg — only the host runs it. Phones join",
            "  with Minecraft Bedrock using Server Address + Port.",
            "- Can't run playit.gg (blocked firewall, Termux/Android host, or outage):",
            "  1. Tailscale (BEST fallback — Windows/macOS/Linux/Pi/Android/iOS):",
            "     Install free Tailscale on host + friends, share ONLY the host machine,",
            "     and join via 100.x.y.z:25565 (Java) / 100.x.y.z:19132 (Bedrock).",
            "  2. Same Wi-Fi / Mobile Hotspot (zero tunnel):",
            "     Join directly via the host LAN IP shown in the Tunnel tab.",
            "  3. Router Port Forward + Free DuckDNS (if not behind CGNAT):",
            "     Forward TCP 25565 + UDP 19132 to your host's static LAN IP.",
            "  4. Free open-source tunnels: zrok (TCP/UDP) or SSH -R / FRP to an Oracle",
            "     Cloud Always Free ARM VM (static IPv4, default ports).",
            "- Hosting on iPhone? iOS suspends background servers — use iPhone as the",
            "  Phone Remote controller for a PC, MacBook, or Pi running at home.",
            "Full guide: docs/NO_DOMAIN_AND_FALLBACK_GUIDE.md",
        ]),
    ),
    "backups": (
        "Backups & Restore",
        "\n".join([
            "- Pi 5 / Linux USB Vault: ./deploy/usb-vault-backup.sh --usb-mount /mnt/piscalemc-vault",
            "- Manual pack: python3 tools/delta-prune/delta_prune.py pack --manifest ... --regions ... --output backup.tar.gz",
            "- Restore:     python3 tools/delta-prune/delta_prune.py restore --archive backup.tar.gz --output world --expected-mc-version 4189",
            "- Keep swap in zram on a 16 GB Pi 5 — never put swap on a USB flash drive.",
        ]),
    ),
}


def validate_username(name: str) -> str:
    """Validate and return a clean Minecraft username ([A-Za-z0-9_]{3,16})."""
    cleaned = name.strip()
    if not VALID_USERNAME_RE.match(cleaned):
        raise ValueError(f"Invalid Minecraft username {name!r} (must be 3-16 chars: letters, digits, underscore).")
    return cleaned


def offline_uuid_for_name(username: str) -> str:
    """Compute Mojang's standard deterministic offline-player UUIDv3 string."""
    digest = bytearray(hashlib.md5(f"OfflinePlayer:{username}".encode("utf-8")).digest())
    digest[6] = (digest[6] & 0x0F) | 0x30
    digest[8] = (digest[8] & 0x3F) | 0x80
    return str(uuid.UUID(bytes=bytes(digest)))


def _atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def read_properties(path: Path) -> Tuple[List[str], Dict[str, str]]:
    """Read server.properties preserving raw lines and returning key->value map."""
    if not path.is_file():
        return [], {}
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    props: Dict[str, str] = {}
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        props[k.strip()] = v.strip()
    return lines, props


def update_properties(path: Path, updates: Dict[str, str]) -> Dict[str, str]:
    """Update keys in server.properties atomically, preserving comments & untouched lines."""
    lines, props = read_properties(path)
    remaining = dict(updates)
    new_lines: List[str] = []
    for line in lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in line:
            k = line.split("=", 1)[0].strip()
            if k in remaining:
                new_lines.append(f"{k}={remaining.pop(k)}")
                continue
        new_lines.append(line)
    for k, v in remaining.items():
        new_lines.append(f"{k}={v}")
    _atomic_write_text(path, "\n".join(new_lines) + "\n")
    props.update(updates)
    return props


def _load_json_list(path: Path) -> List[Dict[str, Any]]:
    if not path.is_file():
        return []
    text = path.read_text(encoding="utf-8", errors="replace").strip()
    if not text:
        return []
    data = json.loads(text)
    if not isinstance(data, list):
        raise ValueError(f"Expected JSON array in {path}")
    return [item for item in data if isinstance(item, dict)]


def _save_json_list(path: Path, entries: List[Dict[str, Any]]) -> None:
    _atomic_write_text(path, json.dumps(entries, indent=2) + "\n")


def set_op_entry(ops_path: Path, username: str, level: int = 4, bypasses_limit: bool = True) -> List[Dict[str, Any]]:
    """Add or update an Owner (level 4) or Admin (level 3) in ops.json."""
    clean = validate_username(username)
    if level not in (1, 2, 3, 4):
        raise ValueError("OP level must be 1, 2, 3, or 4.")
    entries = _load_json_list(ops_path)
    lower = clean.lower()
    updated = False
    for entry in entries:
        if str(entry.get("name", "")).lower() == lower:
            entry["name"] = clean
            entry["level"] = level
            entry["bypassesPlayerLimit"] = bypasses_limit
            updated = True
            break
    if not updated:
        entries.append({
            "uuid": offline_uuid_for_name(clean),
            "name": clean,
            "level": level,
            "bypassesPlayerLimit": bypasses_limit,
        })
    _save_json_list(ops_path, entries)
    return entries


def remove_op_entry(ops_path: Path, username: str) -> Tuple[List[Dict[str, Any]], bool]:
    """Remove a player from ops.json (case-insensitive). Returns (new_list, removed_flag)."""
    clean = validate_username(username)
    lower = clean.lower()
    entries = _load_json_list(ops_path)
    kept = [e for e in entries if str(e.get("name", "")).lower() != lower]
    removed = len(kept) != len(entries)
    if removed:
        _save_json_list(ops_path, kept)
    return kept, removed


def add_whitelist_entry(wl_path: Path, username: str) -> List[Dict[str, Any]]:
    """Add a player to whitelist.json if not already present."""
    clean = validate_username(username)
    lower = clean.lower()
    entries = _load_json_list(wl_path)
    if not any(str(e.get("name", "")).lower() == lower for e in entries):
        entries.append({"uuid": offline_uuid_for_name(clean), "name": clean})
        _save_json_list(wl_path, entries)
    return entries


def remove_whitelist_entry(wl_path: Path, username: str) -> Tuple[List[Dict[str, Any]], bool]:
    """Remove a player from whitelist.json (case-insensitive)."""
    clean = validate_username(username)
    lower = clean.lower()
    entries = _load_json_list(wl_path)
    kept = [e for e in entries if str(e.get("name", "")).lower() != lower]
    removed = len(kept) != len(entries)
    if removed:
        _save_json_list(wl_path, kept)
    return kept, removed


GITHUB_REPO = "CHIZL33/PiScaleMC"
RELEASE_API_URL = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"


def verify_sha256_file(file_path: Path, sums_text: str) -> bool:
    """Return True if file_path's SHA-256 matches its entry in a SHA256SUMS.txt string."""
    target_name = file_path.name
    expected: Optional[str] = None
    for line in sums_text.splitlines():
        parts = line.strip().split()
        if len(parts) >= 2:
            name = parts[1].lstrip("*")
            if Path(name).name == target_name:
                expected = parts[0].lower()
                break
    if not expected:
        return False
    h = hashlib.sha256()
    with file_path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest().lower() == expected


def find_local_plugin_jar(search_roots: Optional[Sequence[Path]] = None) -> Optional[Path]:
    """Locate a built local PiScaleMC-*.jar (ignoring sources/javadoc jars)."""
    roots = list(search_roots) if search_roots is not None else [
        REPO_ROOT / "plugins-prebuilt",
        REPO_ROOT / "plugin" / "build" / "libs",
    ]
    for root in roots:
        if not root.is_dir():
            continue
        jars = sorted(
            (
                p for p in root.glob("PiScaleMC-*.jar")
                if p.is_file() and not p.name.endswith(("-sources.jar", "-javadoc.jar"))
            ),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        if jars:
            return jars[0]
    return None


def download_latest_release_jar(
    dest_dir: Path,
    search_roots: Optional[Sequence[Path]] = None,
    api_url: str = RELEASE_API_URL,
    timeout: int = 10,
) -> Dict[str, Any]:
    """Return local PiScaleMC JAR if present; otherwise fetch latest GitHub Release + verify SHA-256."""
    local = find_local_plugin_jar(search_roots)
    if local is not None:
        return {"status": "local", "jar_path": str(local), "sha256_verified": False}

    dest_dir.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(api_url, headers={"User-Agent": "PiScaleMC-Launcher/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            release = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
        return {
            "status": "offline_fallback",
            "jar_path": None,
            "sha256_verified": False,
            "message": f"Could not reach GitHub Releases ({exc}). Place PiScaleMC-*.jar in plugins-prebuilt/ or build via Gradle.",
        }

    assets = release.get("assets") if isinstance(release, dict) else []
    jar_asset = None
    sums_asset = None
    for a in assets or []:
        name = str(a.get("name", ""))
        if name.startswith("PiScaleMC-") and name.endswith(".jar") and "-sources" not in name and "-javadoc" not in name:
            jar_asset = a
        elif name == "SHA256SUMS.txt":
            sums_asset = a

    if not jar_asset or not jar_asset.get("browser_download_url"):
        return {
            "status": "not_found",
            "jar_path": None,
            "sha256_verified": False,
            "message": "Latest GitHub Release does not contain a PiScaleMC-*.jar asset.",
        }
    if not sums_asset or not sums_asset.get("browser_download_url"):
        return {
            "status": "missing_checksums",
            "jar_path": None,
            "sha256_verified": False,
            "message": "Refusing unverified download: SHA256SUMS.txt missing from release.",
        }

    jar_dest = dest_dir / str(jar_asset["name"])
    tmp_dest = jar_dest.with_suffix(".jar.tmp")
    try:
        sums_req = urllib.request.Request(str(sums_asset["browser_download_url"]), headers={"User-Agent": "PiScaleMC-Launcher/1.0"})
        with urllib.request.urlopen(sums_req, timeout=timeout) as resp:
            sums_text = resp.read().decode("utf-8", errors="replace")

        jar_req = urllib.request.Request(str(jar_asset["browser_download_url"]), headers={"User-Agent": "PiScaleMC-Launcher/1.0"})
        with urllib.request.urlopen(jar_req, timeout=timeout * 3) as resp:
            payload = resp.read()
        if len(payload) < 2 or payload[:2] != b"PK":
            return {
                "status": "bad_jar",
                "jar_path": None,
                "sha256_verified": False,
                "message": "Downloaded file is not a valid JAR/ZIP archive.",
            }
        tmp_dest.write_bytes(payload)
        if not verify_sha256_file(tmp_dest, sums_text):
            tmp_dest.unlink(missing_ok=True)
            return {
                "status": "checksum_mismatch",
                "jar_path": None,
                "sha256_verified": False,
                "message": f"SHA-256 verification FAILED for {jar_dest.name}; download discarded.",
            }
        os.replace(tmp_dest, jar_dest)
        return {
            "status": "downloaded",
            "jar_path": str(jar_dest),
            "sha256_verified": True,
            "tag": release.get("tag_name"),
        }
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        tmp_dest.unlink(missing_ok=True)
        return {
            "status": "offline_fallback",
            "jar_path": None,
            "sha256_verified": False,
            "message": f"Download failed ({exc}). Place PiScaleMC-*.jar in plugins-prebuilt/ or build via Gradle.",
        }


def recommended_heap(mem_mb: int) -> str:
    """Match deploy/start.sh's safe thrifted-hardware RAM -> JVM heap ladder."""
    if mem_mb >= 18944:
        return "12G"
    if mem_mb >= 12800:
        return "11G"
    if mem_mb >= 8704:
        return "7G"
    if mem_mb >= 6656:
        return "5G"
    if mem_mb >= 4608:
        return "3G"
    return "2G"


def detect_total_ram_mb() -> int:
    """Detect total physical RAM in MB across Windows, macOS, and Linux."""
    system = platform.system()
    if system == "Linux" and Path("/proc/meminfo").is_file():
        for line in Path("/proc/meminfo").read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("MemTotal:"):
                parts = line.split()
                if len(parts) >= 2 and parts[1].isdigit():
                    return int(parts[1]) // 1024
    if system == "Darwin":
        try:
            out = subprocess.check_output(["sysctl", "-n", "hw.memsize"], text=True, stderr=subprocess.DEVNULL).strip()
            if out.isdigit():
                return int(out) // (1024 * 1024)
        except (OSError, subprocess.CalledProcessError):
            pass
    if system == "Windows":
        try:
            class _MemoryStatusEx(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]
            status = _MemoryStatusEx()
            status.dwLength = ctypes.sizeof(_MemoryStatusEx)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):  # type: ignore[attr-defined]
                return int(status.ullTotalPhys // (1024 * 1024))
        except Exception:
            pass
    return 0


def find_java_binary(server_dir: Optional[Path] = None) -> Optional[str]:
    """Locate a Java 21+ binary, preferring portable `.jre21` bundles over PATH."""
    exe_name = "java.exe" if platform.system() == "Windows" else "java"
    candidates: List[Path] = []

    if server_dir is not None:
        candidates.append(server_dir / ".jre21" / "bin" / exe_name)
    candidates.append(REPO_ROOT / "local-server" / ".jre21" / "bin" / exe_name)

    java_home = os.environ.get("JAVA_HOME")
    if java_home:
        candidates.append(Path(java_home) / "bin" / exe_name)

    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)

    if platform.system() == "Windows":
        for root_env in ("ProgramFiles", "ProgramW6432"):
            pf = os.environ.get(root_env)
            if not pf:
                continue
            pf_path = Path(pf)
            for vendor_glob in (
                "Eclipse Adoptium/jre-21*",
                "Eclipse Adoptium/jdk-21*",
                "Microsoft/jdk-21*",
                "Java/jdk-21*",
            ):
                for match in sorted(pf_path.glob(vendor_glob), reverse=True):
                    bin_path = match / "bin" / exe_name
                    if bin_path.is_file():
                        return str(bin_path)

    return shutil.which("java")


def detect_java_version(server_dir: Optional[Path] = None) -> Tuple[Optional[str], Optional[int]]:
    """Return (first_version_line, major_version) for discovered Java binary, or (None, None)."""
    java_bin = find_java_binary(server_dir)
    if not java_bin:
        return None, None
    try:
        proc = subprocess.run([java_bin, "-version"], capture_output=True, text=True, timeout=5)
        text = (proc.stderr or proc.stdout).strip()
        first = text.splitlines()[0] if text else ""
        m = re.search(r'"(\d+)(?:\.(\d+))?', first)
        major = int(m.group(1)) if m else None
        return first, major
    except Exception:
        return None, None


def get_hardware_info(server_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Return structured hardware summary suitable for display or JSON tests."""
    ram_mb = detect_total_ram_mb()
    java_line, java_major = detect_java_version(server_dir)
    return {
        "os": platform.system(),
        "release": platform.release(),
        "arch": platform.machine(),
        "cpu_cores": os.cpu_count() or 1,
        "ram_mb": ram_mb,
        "recommended_heap": recommended_heap(ram_mb) if ram_mb > 0 else "unknown",
        "recommended_gc": "g1gc",
        "java_banner": java_line,
        "java_major": java_major,
        "java_21_ok": bool(java_major is not None and java_major >= 21),
        "python_version": platform.python_version(),
        "server_dir": str(server_dir or default_server_dir()),
    }


def default_server_dir() -> Path:
    if Path("/opt/piscalemc/server.jar").is_file():
        return Path("/opt/piscalemc")
    mac_dir = Path.home() / "piscalemc-server"
    if (mac_dir / "server.jar").is_file():
        return mac_dir
    return REPO_ROOT / "local-server"


SECURITY_HARDENING_CHECKS: Tuple[Tuple[str, str, str], ...] = (
    ("online-mode", "true", "Blocks cracked or spoofed player accounts."),
    ("white-list", "true", "Blocks uninvited scanners and grief bots."),
    ("enforce-whitelist", "true", "Kicks removed players immediately on whitelist reload."),
    ("enable-rcon", "false", "Prevents exposing the remote admin console port."),
    ("enable-query", "false", "Prevents full player and plugin fingerprinting via UDP query."),
    ("hide-online-players", "true", "Hides online player names from public status pings."),
)


def audit_server_security(server_dir: Path) -> Dict[str, Any]:
    """Audit 6 essential hardening settings in `server_dir/server.properties`."""
    _, props = read_properties(server_dir / "server.properties")
    checks: List[Dict[str, Any]] = []
    score = 0
    for key, expected, reason in SECURITY_HARDENING_CHECKS:
        actual = props.get(key, "(unset)").strip().lower()
        ok = actual == expected
        if ok:
            score += 1
        checks.append({
            "key": key,
            "expected": expected,
            "actual": props.get(key, "(unset)"),
            "ok": ok,
            "reason": reason,
        })
    max_score = len(SECURITY_HARDENING_CHECKS)
    return {
        "safe": score == max_score,
        "score": score,
        "max_score": max_score,
        "checks": checks,
    }


def list_tutorials() -> List[Tuple[str, str]]:
    return [(k, v[0]) for k, v in TUTORIALS.items()]


def get_tutorial(key: str) -> Optional[Tuple[str, str]]:
    return TUTORIALS.get(key)


def get_playit_tunnel_info(
    system: Optional[str] = None,
    which_fn: Any = shutil.which,
    server_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Detect OS and playit.gg binary, returning install instructions and 2-tunnel setup."""
    detected_os = system or platform.system()
    playit_bin: Optional[str] = None
    if server_dir is not None:
        bin_name = "playit.exe" if detected_os == "Windows" else "playit"
        local_bin = Path(server_dir) / ".tools" / bin_name
        if local_bin.is_file():
            playit_bin = str(local_bin)
    if not playit_bin:
        playit_bin = which_fn("playit")

    if detected_os == "Linux":
        install_method = "Linux APT keyring"
        install_cmd = (
            "curl -SsL https://playit-cloud.github.io/ppa/key.gpg | gpg --dearmor "
            "| sudo tee /etc/apt/trusted.gpg.d/playit.gpg >/dev/null "
            "&& echo \"deb [signed-by=/etc/apt/trusted.gpg.d/playit.gpg] "
            "https://playit-cloud.github.io/ppa/data ./\" "
            "| sudo tee /etc/apt/sources.list.d/playit-cloud.list "
            "&& sudo apt update && sudo apt install -y playit"
        )
        alt_hint = "Or run: sudo ./deploy/setup-pi.sh --install-playit"
    elif detected_os == "Darwin":
        install_method = "macOS Homebrew / download"
        install_cmd = "brew install playit"
        alt_hint = "Or download directly from https://playit.gg/download"
    elif detected_os == "Windows":
        install_method = "Windows winget / download"
        install_cmd = "winget install playit.gg"
        alt_hint = "Or download the installer from https://playit.gg/download"
    else:
        install_method = "Direct download"
        install_cmd = "https://playit.gg/download"
        alt_hint = "Download the playit agent for your platform."

    return {
        "os": detected_os,
        "installed": bool(playit_bin),
        "playit_bin": playit_bin,
        "install_method": install_method,
        "install_cmd": install_cmd,
        "alt_hint": alt_hint,
        "tunnels": [
            {
                "name": "Minecraft Java",
                "protocol": "TCP",
                "port": 25565,
                "target": "127.0.0.1:25565",
            },
            {
                "name": "Minecraft Bedrock (Geyser)",
                "protocol": "UDP",
                "port": 19132,
                "target": "127.0.0.1:19132",
            },
        ],
    }


def format_playit_guide(info: Dict[str, Any]) -> str:
    """Format a clear, user-friendly playit.gg setup and 2-tunnel guide."""
    lines = [
        "\n--- Public Tunnel Mode (playit.gg — Zero Port Forwarding) ---",
        f"Detected OS: {info['os']} ({info['install_method']})",
    ]
    if info["installed"]:
        lines.append(f"playit binary: FOUND ({info['playit_bin']})")
    else:
        lines.extend([
            "playit binary: NOT FOUND",
            "1-step install:",
            f"  {info['install_cmd']}",
            f"  {info['alt_hint']}",
        ])
    lines.extend([
        "",
        "2-Tunnel Setup (in playit.gg dashboard after claiming agent):",
        "  1) Java TCP 25565    -> 127.0.0.1:25565  (Minecraft Java Edition)",
        "  2) Bedrock UDP 19132 -> 127.0.0.1:19132  (Minecraft Bedrock via Geyser)",
        "Your home IP stays hidden and no router port forwarding is required.",
    ])
    return "\n".join(lines)


def _menu_playit_tunnel() -> None:
    info = get_playit_tunnel_info()
    print(format_playit_guide(info))
    if info["installed"] and info["playit_bin"]:
        launch = _prompt("\nLaunch playit tunnel agent now? (yes/no)", "yes").lower()
        if launch in ("y", "yes", "true"):
            subprocess.run([str(info["playit_bin"])])


def _menu_sleep_proxy(server_dir: Path) -> None:
    import sleep_proxy as sp

    _, props = read_properties(server_dir / "server.properties")
    default_port = props.get("server-port", str(sp.DEFAULT_PORT))
    default_max = props.get("max-players", str(sp.DEFAULT_MAX_PLAYERS))

    print("\n--- Sleep-on-Empty Auto-Hibernate Proxy ---")
    port_raw = _prompt("Listen Java TCP port", default_port)
    port = int(port_raw) if port_raw.isdigit() else sp.DEFAULT_PORT
    bedrock_raw = _prompt("Listen Bedrock UDP port (0 to disable)", str(sp.DEFAULT_BEDROCK_PORT))
    bedrock_port: Optional[int] = None
    if bedrock_raw.isdigit() and int(bedrock_raw) > 0:
        bedrock_port = int(bedrock_raw)
    max_raw = _prompt("Displayed max players", default_max)
    max_players = int(max_raw) if max_raw.isdigit() else sp.DEFAULT_MAX_PLAYERS
    motd = _prompt("Sleeping MOTD", sp.DEFAULT_MOTD)
    allow_raw = _prompt("Optional wake allowlist (comma-separated, blank = anyone)", "")
    allowlist = sp.parse_allowlist(allow_raw) if allow_raw else None
    dry_run = _prompt("Dry-run only (do not start server on wake)? (yes/no)", "no").lower() in ("y", "yes", "true")

    bedrock_label = f" + Bedrock UDP {bedrock_port}" if bedrock_port is not None else ""
    print(
        f"\nStarting Sleep Proxy on 0.0.0.0:{port}{bedrock_label} (~10 MB RAM). "
        "Pings show the sleeping MOTD; any authorized join wakes the server. Press Ctrl+C to cancel."
    )
    proxy = sp.SleepProxy(
        host="0.0.0.0",
        port=port,
        motd=motd,
        max_players=max_players,
        wake_allowlist=allowlist,
        bedrock_port=bedrock_port,
    )
    try:
        result = proxy.serve_until_wake()
    except KeyboardInterrupt:
        print("\nSleep Proxy stopped by user.")
        return

    if result.get("woken"):
        if dry_run:
            print(f"[Dry-Run] Wake triggered by {result['player']} (proto={result['protocol_version']}).")
        else:
            print(f"Wake triggered by {result['player']}! Starting PiScaleMC server...")
            _start_server(server_dir)


def _prompt(label: str, default: str = "") -> str:
    suffix = f" [{default}]" if default else ""
    try:
        val = input(f"{label}{suffix}: ").strip()
    except EOFError:
        return default
    return val if val else default


def _wizard_setup(server_dir: Path) -> None:
    print("\n--- First-Time Setup Wizard ---")
    chosen = Path(_prompt("Server directory", str(server_dir))).expanduser()
    motd = _prompt("Server MOTD", "play.chez.games | PiScaleMC 1.21.x")
    profile = _prompt("Profile (vanilla-faithful or extreme)", "vanilla-faithful").lower()
    if profile not in ("vanilla-faithful", "extreme"):
        profile = "vanilla-faithful"
    eula = _prompt("Do you agree to Mojang's EULA (https://aka.ms/MinecraftEULA)? (yes/no)", "no").lower()

    chosen.mkdir(parents=True, exist_ok=True)
    _atomic_write_text(chosen / "eula.txt", f"eula={'true' if eula in ('y', 'yes', 'true') else 'false'}\n")
    update_properties(chosen / "server.properties", {"motd": motd})

    system = platform.system()
    print("\nSetup helper saved eula.txt & server.properties MOTD.")
    if system == "Darwin":
        print(f"Next: bash deploy/setup-mac.sh --engine folia --profile {profile} --install-dir \"{chosen}\"")
    elif system == "Windows":
        print(f"Next: powershell -ExecutionPolicy Bypass -File deploy\\build-and-run-windows.ps1 -CheckOnly -Profile {profile} -ServerDir \"{chosen}\"")
    else:
        print(f"Next: sudo ./deploy/setup-pi.sh --engine folia --profile {profile} --install-dir \"{chosen}\"")


def _menu_features(server_dir: Path) -> None:
    prop_path = server_dir / "server.properties"
    while True:
        _, props = read_properties(prop_path)
        print(f"\n--- Server Features ({prop_path}) ---")
        idx = 1
        keys: List[Tuple[str, str, str]] = []
        for k, label in BOOL_FEATURES:
            cur = props.get(k, "(unset)")
            print(f"  [{idx:2d}] {label:<30s} : {cur}  (toggle)")
            keys.append((k, label, "bool"))
            idx += 1
        for k, label in VALUE_FEATURES:
            cur = props.get(k, "(unset)")
            print(f"  [{idx:2d}] {label:<30s} : {cur}")
            keys.append((k, label, "val"))
            idx += 1
        print("  [ 0] Back")
        choice = _prompt("Select feature to change", "0")
        if choice == "0":
            return
        if not choice.isdigit() or not (1 <= int(choice) <= len(keys)):
            print("Invalid selection.")
            continue
        k, label, kind = keys[int(choice) - 1]
        cur = props.get(k, "false" if kind == "bool" else "")
        if kind == "bool":
            new_val = "false" if cur.lower() == "true" else "true"
        else:
            new_val = _prompt(f"New value for {label}", cur)
        update_properties(prop_path, {k: new_val})
        print(f"Updated {k}={new_val} (restart server for changes to take effect).")


def _menu_admins(server_dir: Path) -> None:
    ops_path = server_dir / "ops.json"
    wl_path = server_dir / "whitelist.json"
    while True:
        print("\n--- Owners, Admins & Whitelist ---")
        print("  [1] List Owners / Admins (ops.json)")
        print("  [2] Add Owner (level 4)")
        print("  [3] Add Admin (level 3)")
        print("  [4] Remove Owner / Admin")
        print("  [5] List Whitelist")
        print("  [6] Add to Whitelist")
        print("  [7] Remove from Whitelist")
        print("  [0] Back")
        choice = _prompt("Choice", "0")
        try:
            if choice == "0":
                return
            elif choice == "1":
                ops = _load_json_list(ops_path)
                if not ops:
                    print("  (ops.json is empty)")
                for e in ops:
                    role = "Owner" if int(e.get("level", 0)) >= 4 else f"Admin(lvl {e.get('level')})"
                    print(f"  - {e.get('name')} [{role}] uuid={e.get('uuid')}")
            elif choice in ("2", "3"):
                name = _prompt("Minecraft username")
                lvl = 4 if choice == "2" else 3
                set_op_entry(ops_path, name, level=lvl)
                print(f"Added {name} as {'Owner (lvl 4)' if lvl == 4 else 'Admin (lvl 3)'} in ops.json.")
                print("NOTE: If online-mode=true and the server is running, prefer `op " + name + "` in the live console so Mojang's exact UUID is used.")
            elif choice == "4":
                name = _prompt("Minecraft username to remove")
                _, removed = remove_op_entry(ops_path, name)
                print(f"{'Removed' if removed else 'Not found'}: {name}")
                print("If server is running, also run `deop " + name + "` in the live console.")
            elif choice == "5":
                wl = _load_json_list(wl_path)
                if not wl:
                    print("  (whitelist.json is empty)")
                for e in wl:
                    print(f"  - {e.get('name')} uuid={e.get('uuid')}")
            elif choice == "6":
                name = _prompt("Minecraft username to whitelist")
                add_whitelist_entry(wl_path, name)
                print(f"Added {name} to whitelist.json. (If running, run `whitelist reload`.)")
            elif choice == "7":
                name = _prompt("Minecraft username to remove")
                _, removed = remove_whitelist_entry(wl_path, name)
                print(f"{'Removed' if removed else 'Not found'}: {name}")
            else:
                print("Invalid choice.")
        except ValueError as exc:
            print(f"Error: {exc}")


def _menu_tutorials() -> None:
    items = list_tutorials()
    while True:
        print("\n--- Built-in Tutorials & Guides ---")
        for i, (_, title) in enumerate(items, start=1):
            print(f"  [{i}] {title}")
        print("  [0] Back")
        choice = _prompt("Choose guide", "0")
        if choice == "0":
            return
        if choice.isdigit() and 1 <= int(choice) <= len(items):
            key = items[int(choice) - 1][0]
            title, body = TUTORIALS[key]
            print(f"\n=== {title} ===\n{body}\n")
        else:
            print("Invalid choice.")


def _start_server(server_dir: Path) -> None:
    system = platform.system()
    if system == "Windows":
        ps_script = REPO_ROOT / "deploy" / "build-and-run-windows.ps1"
        subprocess.run([
            "powershell", "-ExecutionPolicy", "Bypass", "-File", str(ps_script),
            "-Run", "-Engine", "folia", "-Profile", "vanilla-faithful", "-Gc", "auto", "-ServerDir", str(server_dir),
        ])
        return
    start_sh = REPO_ROOT / "deploy" / "start.sh"
    if not (server_dir / "server.jar").is_file():
        print(f"server.jar not found in {server_dir}. Run Setup first (option [1]).")
        return
    cmd = ["bash", str(start_sh), "--profile", "vanilla-faithful", "--gc", "auto", "--jar", "server.jar"]
    if system == "Darwin" and shutil.which("caffeinate"):
        cmd = ["caffeinate", "-dimsu"] + cmd
    subprocess.run(cmd, cwd=str(server_dir))


def _print_hw(server_dir: Path) -> None:
    import hardware_protocol as hp

    info = get_hardware_info(server_dir)
    proto = hp.detect_and_select()
    print("\n--- Hardware Check & Recommended Protocol ---")
    print(f"OS:               {info['os']} {info['release']} ({info['arch']})")
    print(f"CPU cores:        {info['cpu_cores']}")
    print(f"Total RAM:        {info['ram_mb']} MB")
    print(f"Java:             {info['java_banner'] or 'NOT FOUND (install OpenJDK 21)'}")
    print(f"Python:           {info['python_version']}")
    print(f"Server dir:       {info['server_dir']}")
    print(f"\nRecommended:      {proto['name']}")
    print(f"  Engine/Profile: {proto['engine']} / {proto['profile']} | GC: {proto['gc']} | Heap: {proto['heap_gb']}G")
    print(f"  Distances:      view={proto['view_distance']} sim={proto['simulation_distance']} | Max Players: {proto['max_players']}")
    print(f"  Redstone hint:  {proto['redstone_hint']}")
    for r in proto["reasons"]:
        print(f"  - {r}")
    apply_ans = _prompt("\nApply view/sim/max-players to server.properties now? (yes/no)", "no").lower()
    if apply_ans in ("y", "yes", "true"):
        hp.apply_protocol_to_properties(server_dir, proto)
        print(f"Applied {proto['name']} settings to {server_dir / 'server.properties'}.")


def run_interactive(server_dir: Path) -> int:
    while True:
        print("\n========================================")
        print("  PiScaleMC Control Panel")
        print(f"  Server: {server_dir}")
        print("========================================")
        print("  [1] First-Time Setup Wizard")
        print("  [2] Start Server (auto-RAM)")
        print("  [3] Turn Features On / Off")
        print("  [4] Manage Owners, Admins & Whitelist")
        print("  [5] Built-in Tutorials & Guides")
        print("  [6] Backups (USB Vault / Delta)")
        print("  [7] Live Telemetry Dashboard")
        print("  [8] Hardware Check & Apply Recommended Protocol")
        print("  [9] Public Tunnel Mode (playit.gg — Zero Port Forwarding)")
        print("  [10] Sleep-on-Empty Auto-Hibernate Proxy")
        print("  [0] Exit")
        choice = _prompt("Choose an option [0-10]", "0")
        if choice == "0":
            print("Bye!")
            return 0
        elif choice == "1":
            _wizard_setup(server_dir)
        elif choice == "2":
            _start_server(server_dir)
        elif choice == "3":
            _menu_features(server_dir)
        elif choice == "4":
            _menu_admins(server_dir)
        elif choice == "5":
            _menu_tutorials()
        elif choice == "6":
            if platform.system() == "Linux":
                usb = _prompt("USB mount path", "/mnt/piscalemc-vault")
                subprocess.run(["bash", str(REPO_ROOT / "deploy" / "usb-vault-backup.sh"), "--usb-mount", usb, "--server-dir", str(server_dir)])
            else:
                print(TUTORIALS["backups"][1])
        elif choice == "7":
            dash = REPO_ROOT / "benchmark" / "serve_dashboard.py"
            subprocess.run([sys.executable, str(dash), "--telemetry", str(server_dir / "plugins" / "PiScaleMC" / "telemetry.json"), "--port", "8765"])
        elif choice == "8":
            _print_hw(server_dir)
        elif choice == "9":
            _menu_playit_tunnel()
        elif choice == "10":
            _menu_sleep_proxy(server_dir)
        else:
            print(f"Invalid option: {choice}")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="PiScaleMC All-in-One Control Panel")
    p.add_argument("--server-dir", type=Path, default=None, help="Minecraft server directory")
    p.add_argument("--hardware-check", action="store_true", help="Print JSON hardware check and exit")
    p.add_argument("--non-interactive", action="store_true", help="Exit 0 immediately after validating flags")
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    server_dir = args.server_dir or default_server_dir()
    if args.hardware_check:
        print(json.dumps(get_hardware_info(server_dir), indent=2))
        return 0
    if args.non_interactive:
        return 0
    return run_interactive(server_dir)


if __name__ == "__main__":
    raise SystemExit(main())
