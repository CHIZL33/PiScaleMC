#!/usr/bin/env python3
"""Mod, plugin, datapack, and modpack manager for PiScaleMC (zero external deps).

Supports:
  - Local import of Paper/Folia plugin JARs, Fabric/NeoForge mod JARs,
    vanilla datapack ZIPs, Modrinth .mrpack modpacks, and CurseForge ZIPs
    (with ZIP magic checks, path-traversal/symlink rejection, atomic writes,
    and SHA-512 hash verification for .mrpack downloads).
  - Official Modrinth v2 API search and SHA-512 verified installation.
  - Listing, enabling/disabling (.jar <-> .jar.disabled), and removing addons.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

MODRINTH_API_BASE = "https://api.modrinth.com/v2"
USER_AGENT = "PiScaleMC/1.3.1 (https://github.com/CHIZL33/PiScaleMC)"
ALLOWED_SORT_INDEXES = frozenset({"downloads", "relevance", "updated", "newest"})
BROWSE_CATEGORIES = (
    "optimization",
    "worldgen",
    "utility",
    "management",
    "adventure",
    "technology",
    "storage",
    "equipment",
)
ALLOWED_DOWNLOAD_HOSTS = frozenset({
    "cdn.modrinth.com",
    "github.com",
    "objects.githubusercontent.com",
    "raw.githubusercontent.com",
})

ZIP_MAGIC = b"PK\x03\x04"
MAX_LOCAL_IMPORT_BYTES = 100 * 1024 * 1024
MAX_UPLOAD_BYTES = 32 * 1024 * 1024
MAX_OVERRIDE_TOTAL_BYTES = 128 * 1024 * 1024
MAX_OVERRIDE_FILES = 2000

ALLOWED_EXTENSIONS = (".jar", ".jar.disabled", ".zip", ".zip.disabled", ".mrpack")
KIND_TO_SUBDIR = {"plugins": "plugins", "mods": "mods", "datapacks": "datapacks"}

CURATED_ADDONS: List[Dict[str, str]] = [
    {"slug": "chunky", "name": "Chunky", "loader": "paper", "summary": "Pre-generate chunks safely to eliminate exploration lag spikes."},
    {"slug": "spark", "name": "spark", "loader": "paper", "summary": "Lightweight CPU and memory profiler for diagnosing TPS drops."},
    {"slug": "viaversion", "name": "ViaVersion", "loader": "paper", "summary": "Allow newer Minecraft clients to connect to your server."},
    {"slug": "luckperms", "name": "LuckPerms", "loader": "paper", "summary": "Role and permission manager for friend groups and admins."},
    {"slug": "lithium", "name": "Lithium", "loader": "fabric", "summary": "Physics, AI, and tick-loop optimizer for Fabric servers."},
    {"slug": "ferrite-core", "name": "FerriteCore", "loader": "fabric", "summary": "Cuts Minecraft RAM usage sharply on low-memory hosts."},
    {"slug": "krypton", "name": "Krypton", "loader": "fabric", "summary": "Optimizes network stack compression and packet handling."},
    {"slug": "modernfix", "name": "ModernFix", "loader": "fabric", "summary": "Reduces boot time and idle memory footprint on Fabric."},
]

FetchJsonFn = Callable[[str], Any]
DownloadBytesFn = Callable[[str], bytes]


def _default_fetch_json(url: str) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=15.0) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _validate_download_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url.strip())
    if parsed.scheme != "https":
        raise ValueError(f"Refusing non-HTTPS download URL: {url!r}")
    host = (parsed.hostname or "").lower()
    if host not in ALLOWED_DOWNLOAD_HOSTS:
        raise ValueError(f"Refusing download from non-allowlisted host {host!r}.")
    return url.strip()


def _default_download_bytes(url: str, max_bytes: int = MAX_LOCAL_IMPORT_BYTES) -> bytes:
    safe_url = _validate_download_url(url)
    req = urllib.request.Request(safe_url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=60.0) as resp:
        chunks: List[bytes] = []
        total = 0
        while True:
            chunk = resp.read(65536)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise ValueError(f"Downloaded file exceeds {max_bytes} byte limit.")
            chunks.append(chunk)
        return b"".join(chunks)


def _atomic_write_bytes(target: Path, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, target)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _resolve_world_name(server_dir: Path) -> str:
    props_path = server_dir / "server.properties"
    if props_path.is_file():
        for line in props_path.read_text(encoding="utf-8", errors="replace").splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k.strip() == "level-name":
                candidate = Path(v.strip()).name.strip()
                if candidate and candidate not in (".", ".."):
                    return candidate
    return "world"


def _resolve_kind_dir(server_dir: Path, kind: str) -> Path:
    norm = kind.strip().lower()
    if norm not in KIND_TO_SUBDIR:
        raise ValueError(f"Invalid addon kind {kind!r}. Expected plugins, mods, or datapacks.")
    if norm == "datapacks":
        return server_dir / _resolve_world_name(server_dir) / "datapacks"
    return server_dir / KIND_TO_SUBDIR[norm]


def sanitize_filename(raw_name: str, allow_disabled: bool = True) -> str:
    if not raw_name or "\x00" in raw_name or "\r" in raw_name or "\n" in raw_name:
        raise ValueError("Invalid addon filename.")
    # Reject path traversal explicitly before stripping components
    if "/" in raw_name or "\\" in raw_name or ".." in raw_name:
        raise ValueError("Addon filename must not contain path separators or '..'.")
    name = raw_name.strip()
    if not name or name in (".", ".."):
        raise ValueError("Invalid addon filename.")
    low = name.lower()
    valid_exts = ALLOWED_EXTENSIONS if allow_disabled else (".jar", ".zip", ".mrpack")
    if not any(low.endswith(ext) for ext in valid_exts):
        raise ValueError(f"Unsupported addon file type for {name!r}.")
    return name


def _parse_simple_yaml_fields(text: str) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for line in text.splitlines():
        if not line or line.startswith((" ", "\t", "#")) or ":" not in line:
            continue
        k, v = line.split(":", 1)
        key = k.strip().lower()
        val = v.strip().strip('"').strip("'")
        if key in ("name", "version", "description", "author", "main") and val:
            out[key] = val
    return out


def _parse_simple_toml_fields(text: str) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith(("#", "[")) or "=" not in stripped:
            continue
        k, v = stripped.split("=", 1)
        key = k.strip().lower()
        val = v.strip().strip('"').strip("'")
        if key in ("modid", "displayname", "version", "description") and val and key not in out:
            out[key] = val
    return out


def _check_is_zip_bytes(raw_bytes: bytes) -> None:
    if len(raw_bytes) < 4 or raw_bytes[:4] != ZIP_MAGIC:
        raise ValueError("File is not a valid ZIP/JAR/MRPACK archive (bad PK header).")


def inspect_archive_bytes(raw_bytes: bytes, filename: str) -> Dict[str, Any]:
    """Inspect a JAR/ZIP/MRPACK archive in memory without extracting anything."""
    _check_is_zip_bytes(raw_bytes)
    low_name = filename.lower()
    stem = re.sub(r"\.(jar|zip|mrpack)(\.disabled)?$", "", filename, flags=re.IGNORECASE)
    info: Dict[str, Any] = {
        "filename": filename,
        "name": stem,
        "version": "unknown",
        "description": "",
        "kind": "unknown",
        "loader": "unknown",
    }
    try:
        zf = zipfile.ZipFile(io.BytesIO(raw_bytes), "r")
    except zipfile.BadZipFile as exc:
        raise ValueError(f"Corrupt archive: {exc}") from exc

    with zf:
        names = set(zf.namelist())
        if low_name.endswith(".mrpack") or "modrinth.index.json" in names:
            if "modrinth.index.json" not in names:
                raise ValueError(".mrpack archive is missing modrinth.index.json.")
            index_data = json.loads(zf.read("modrinth.index.json").decode("utf-8", errors="replace"))
            deps = index_data.get("dependencies") if isinstance(index_data.get("dependencies"), dict) else {}
            loader = "fabric" if "fabric-loader" in deps else (
                "neoforge" if "neoforge" in deps else (
                    "forge" if "forge" in deps else (
                        "quilt" if "quilt-loader" in deps else "unknown"
                    )
                )
            )
            info.update({
                "kind": "modpack",
                "loader": loader,
                "name": str(index_data.get("name") or stem),
                "version": str(index_data.get("versionId") or "unknown"),
                "description": str(index_data.get("summary") or ""),
                "mc_version": str(deps.get("minecraft") or ""),
                "file_count": len(index_data.get("files") or []),
            })
            return info

        for yml_name in ("paper-plugin.yml", "plugin.yml"):
            if yml_name in names:
                fields = _parse_simple_yaml_fields(zf.read(yml_name).decode("utf-8", errors="replace"))
                info.update({
                    "kind": "plugin",
                    "loader": "paper",
                    "name": fields.get("name", stem),
                    "version": fields.get("version", "unknown"),
                    "description": fields.get("description", ""),
                })
                return info

        if "fabric.mod.json" in names:
            data = json.loads(zf.read("fabric.mod.json").decode("utf-8", errors="replace"))
            info.update({
                "kind": "mod",
                "loader": "fabric",
                "name": str(data.get("name") or data.get("id") or stem),
                "version": str(data.get("version") or "unknown"),
                "description": str(data.get("description") or ""),
            })
            return info

        for toml_name in ("META-INF/neoforge.mods.toml", "META-INF/mods.toml"):
            if toml_name in names:
                fields = _parse_simple_toml_fields(zf.read(toml_name).decode("utf-8", errors="replace"))
                info.update({
                    "kind": "mod",
                    "loader": "neoforge" if "neoforge" in toml_name else "forge",
                    "name": fields.get("displayname") or fields.get("modid") or stem,
                    "version": fields.get("version", "unknown"),
                    "description": fields.get("description", ""),
                })
                return info

        if "manifest.json" in names and low_name.endswith(".zip"):
            try:
                manifest = json.loads(zf.read("manifest.json").decode("utf-8", errors="replace"))
            except json.JSONDecodeError:
                manifest = {}
            if isinstance(manifest, dict) and isinstance(manifest.get("minecraft"), dict) and isinstance(manifest.get("files"), list):
                mc = manifest["minecraft"]
                loaders = mc.get("modLoaders") or []
                loader_id = str(loaders[0].get("id", "unknown")) if loaders and isinstance(loaders[0], dict) else "unknown"
                info.update({
                    "kind": "curseforge_modpack",
                    "loader": loader_id,
                    "name": str(manifest.get("name") or stem),
                    "version": str(manifest.get("version") or "unknown"),
                    "mc_version": str(mc.get("version") or ""),
                    "file_count": len(manifest["files"]),
                })
                return info

        if "pack.mcmeta" in names and low_name.endswith(".zip"):
            desc = ""
            try:
                meta = json.loads(zf.read("pack.mcmeta").decode("utf-8", errors="replace"))
                raw_desc = meta.get("pack", {}).get("description", "")
                desc = raw_desc if isinstance(raw_desc, str) else ""
            except (json.JSONDecodeError, AttributeError):
                pass
            info.update({
                "kind": "datapack",
                "loader": "vanilla",
                "name": stem,
                "description": desc,
            })
            return info

    return info


def inspect_archive_file(path: Path) -> Dict[str, Any]:
    data = path.read_bytes()
    return inspect_archive_bytes(data, path.name)


def _is_safe_rel_path(rel: str) -> bool:
    if not rel or "\x00" in rel or "\\" in rel:
        return False
    if rel.startswith("/") or re.match(r"^[A-Za-z]:", rel):
        return False
    parts = rel.split("/")
    return all(part not in ("", ".", "..") for part in parts)


def _safe_extract_zip_prefix(zf: zipfile.ZipFile, prefix: str, dest_root: Path) -> int:
    extracted = 0
    total_bytes = 0
    resolved_root = dest_root.resolve()
    dest_root.mkdir(parents=True, exist_ok=True)
    for member in zf.infolist():
        if not member.filename.startswith(prefix) or member.is_dir():
            continue
        # Reject Unix symlinks
        mode = (member.external_attr >> 16) & 0o170000
        if mode == 0o120000:
            raise ValueError(f"Refusing symlink inside archive: {member.filename!r}")
        rel = member.filename[len(prefix):]
        if not _is_safe_rel_path(rel):
            raise ValueError(f"Refusing unsafe path inside archive: {member.filename!r}")
        target = (dest_root / Path(*rel.split("/"))).resolve()
        if not target.is_relative_to(resolved_root):
            raise ValueError(f"Archive path escapes server directory: {member.filename!r}")
        extracted += 1
        if extracted > MAX_OVERRIDE_FILES:
            raise ValueError(f"Archive exceeds maximum override file count ({MAX_OVERRIDE_FILES}).")
        data = zf.read(member)
        total_bytes += len(data)
        if total_bytes > MAX_OVERRIDE_TOTAL_BYTES:
            raise ValueError("Archive overrides exceed safety size limit.")
        _atomic_write_bytes(target, data)
    return extracted


def _list_dir(directory: Path, kind: str) -> List[Dict[str, Any]]:
    if not directory.is_dir():
        return []
    entries: List[Dict[str, Any]] = []
    for p in sorted(directory.iterdir(), key=lambda f: f.name.lower()):
        if not p.is_file():
            continue
        low = p.name.lower()
        if not any(low.endswith(ext) for ext in (".jar", ".jar.disabled", ".zip", ".zip.disabled")):
            continue
        enabled = not low.endswith(".disabled")
        st = p.stat()
        meta: Dict[str, Any] = {
            "filename": p.name,
            "kind": kind,
            "enabled": enabled,
            "size_bytes": int(st.st_size),
            "name": re.sub(r"\.(jar|zip)(\.disabled)?$", "", p.name, flags=re.IGNORECASE),
            "version": "unknown",
            "loader": "unknown",
            "description": "",
        }
        if st.st_size <= MAX_LOCAL_IMPORT_BYTES:
            try:
                parsed = inspect_archive_file(p)
                meta["name"] = parsed.get("name", meta["name"])
                meta["version"] = parsed.get("version", "unknown")
                meta["loader"] = parsed.get("loader", "unknown")
                meta["description"] = parsed.get("description", "")
            except (OSError, ValueError, json.JSONDecodeError):
                pass
        entries.append(meta)
    return entries


def list_addons(server_dir: Path) -> Dict[str, Any]:
    world_name = _resolve_world_name(server_dir)
    return {
        "plugins": _list_dir(server_dir / "plugins", "plugins"),
        "mods": _list_dir(server_dir / "mods", "mods"),
        "datapacks": _list_dir(server_dir / world_name / "datapacks", "datapacks"),
        "world_name": world_name,
        "curated": CURATED_ADDONS,
    }


def _import_mrpack(
    server_dir: Path,
    raw_bytes: bytes,
    download_pack_files: bool,
    download_fn: DownloadBytesFn,
) -> Dict[str, Any]:
    resolved_root = server_dir.resolve()
    overrides_count = 0
    imported = 0
    skipped_client = 0
    warnings: List[str] = []
    with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as zf:
        index_data = json.loads(zf.read("modrinth.index.json").decode("utf-8", errors="replace"))
        pack_name = str(index_data.get("name") or "Modrinth Modpack")
        deps = index_data.get("dependencies") if isinstance(index_data.get("dependencies"), dict) else {}
        files = index_data.get("files") if isinstance(index_data.get("files"), list) else []

        overrides_count += _safe_extract_zip_prefix(zf, "overrides/", server_dir)
        overrides_count += _safe_extract_zip_prefix(zf, "server-overrides/", server_dir)

        for entry in files:
            if not isinstance(entry, dict):
                continue
            env = entry.get("env") if isinstance(entry.get("env"), dict) else {}
            if str(env.get("server", "required")).lower() == "unsupported":
                skipped_client += 1
                continue
            rel_path = str(entry.get("path") or "")
            if not _is_safe_rel_path(rel_path):
                raise ValueError(f"Refusing unsafe .mrpack file path: {rel_path!r}")
            target = (server_dir / Path(*rel_path.split("/"))).resolve()
            if not target.is_relative_to(resolved_root):
                raise ValueError(f".mrpack file path escapes server directory: {rel_path!r}")
            if not download_pack_files:
                warnings.append(f"Skipped download (offline mode): {rel_path}")
                continue
            hashes = entry.get("hashes") if isinstance(entry.get("hashes"), dict) else {}
            expected_sha512 = str(hashes.get("sha512") or "").lower()
            if not expected_sha512 or not re.fullmatch(r"[0-9a-f]{128}", expected_sha512):
                raise ValueError(f".mrpack entry missing valid sha512 hash: {rel_path!r}")
            downloads = entry.get("downloads") if isinstance(entry.get("downloads"), list) else []
            if not downloads:
                warnings.append(f"No download URLs listed for {rel_path}")
                continue
            url = _validate_download_url(str(downloads[0]))
            payload = download_fn(url)
            actual_sha512 = hashlib.sha512(payload).hexdigest().lower()
            if actual_sha512 != expected_sha512:
                raise ValueError(f"SHA-512 mismatch for {rel_path}: expected {expected_sha512[:12]}..., got {actual_sha512[:12]}...")
            if target.suffix.lower() in (".jar", ".zip"):
                _check_is_zip_bytes(payload)
            _atomic_write_bytes(target, payload)
            imported += 1

    return {
        "ok": True,
        "kind": "modpack",
        "name": pack_name,
        "dependencies": deps,
        "imported_count": imported,
        "skipped_client_only": skipped_client,
        "overrides_extracted": overrides_count,
        "warnings": warnings,
        "message": (
            f"Imported {pack_name}: {imported} server file(s), "
            f"{overrides_count} override(s), skipped {skipped_client} client-only."
        ),
    }


def _import_curseforge_zip(server_dir: Path, raw_bytes: bytes, info: Dict[str, Any]) -> Dict[str, Any]:
    with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as zf:
        overrides_count = _safe_extract_zip_prefix(zf, "overrides/", server_dir)
    return {
        "ok": True,
        "kind": "curseforge_modpack",
        "name": info["name"],
        "mc_version": info.get("mc_version", ""),
        "mod_count": info.get("file_count", 0),
        "overrides_extracted": overrides_count,
        "warnings": [
            "CurseForge API keys are required to auto-download third-party mod JARs. "
            "Export the server pack's mods/ folder and import those JARs directly, "
            "or use a Modrinth .mrpack for one-click verified downloads."
        ],
        "message": (
            f"Extracted {overrides_count} override(s) from CurseForge pack {info['name']} "
            f"({info.get('file_count', 0)} mods listed in manifest.json)."
        ),
    }


def import_addon_bytes(
    server_dir: Path,
    filename: str,
    raw_bytes: bytes,
    target_kind: str = "auto",
    download_pack_files: bool = True,
    download_fn: Optional[DownloadBytesFn] = None,
) -> Dict[str, Any]:
    if len(raw_bytes) > MAX_LOCAL_IMPORT_BYTES:
        raise ValueError(f"File exceeds {MAX_LOCAL_IMPORT_BYTES} byte import limit.")
    safe_name = sanitize_filename(filename, allow_disabled=False)
    info = inspect_archive_bytes(raw_bytes, safe_name)
    dl = download_fn or _default_download_bytes

    if info["kind"] == "modpack":
        return _import_mrpack(server_dir, raw_bytes, download_pack_files, dl)
    if info["kind"] == "curseforge_modpack":
        return _import_curseforge_zip(server_dir, raw_bytes, info)

    norm_target = (target_kind or "auto").strip().lower()
    if norm_target == "auto":
        if info["kind"] == "plugin":
            dest_kind = "plugins"
        elif info["kind"] == "mod":
            dest_kind = "mods"
        elif info["kind"] == "datapack":
            dest_kind = "datapacks"
        elif safe_name.lower().endswith(".zip"):
            dest_kind = "datapacks"
        else:
            raise ValueError(
                f"Could not auto-detect whether {safe_name!r} is a Paper plugin or Fabric/NeoForge mod. "
                "Select 'Plugin' or 'Mod' manually."
            )
    elif norm_target in ("plugin", "plugins"):
        dest_kind = "plugins"
    elif norm_target in ("mod", "mods"):
        dest_kind = "mods"
    elif norm_target in ("datapack", "datapacks"):
        dest_kind = "datapacks"
    else:
        raise ValueError(f"Unsupported target_kind {target_kind!r}.")

    dest_dir = _resolve_kind_dir(server_dir, dest_kind)
    dest_path = (dest_dir / safe_name).resolve()
    if not dest_path.is_relative_to(dest_dir.resolve()):
        raise ValueError("Target path escapes addon directory.")
    _atomic_write_bytes(dest_path, raw_bytes)
    return {
        "ok": True,
        "kind": dest_kind,
        "filename": safe_name,
        "name": info["name"],
        "version": info["version"],
        "loader": info["loader"],
        "imported_count": 1,
        "message": f"Installed {info['name']} ({info['version']}) into {dest_kind}/{safe_name}.",
    }


def import_local_addon(
    server_dir: Path,
    src_path: str | Path,
    target_kind: str = "auto",
    download_pack_files: bool = True,
    download_fn: Optional[DownloadBytesFn] = None,
) -> Dict[str, Any]:
    path = Path(src_path).expanduser()
    if not path.is_file():
        raise FileNotFoundError(f"File not found: {path}")
    size = path.stat().st_size
    if size > MAX_LOCAL_IMPORT_BYTES:
        raise ValueError(f"File exceeds {MAX_LOCAL_IMPORT_BYTES} byte import limit.")
    raw_bytes = path.read_bytes()
    return import_addon_bytes(
        server_dir=server_dir,
        filename=path.name,
        raw_bytes=raw_bytes,
        target_kind=target_kind,
        download_pack_files=download_pack_files,
        download_fn=download_fn,
    )


def toggle_addon(server_dir: Path, kind: str, filename: str, enabled: bool) -> Dict[str, Any]:
    dest_dir = _resolve_kind_dir(server_dir, kind)
    safe_name = sanitize_filename(filename, allow_disabled=True)
    src = (dest_dir / safe_name).resolve()
    if not src.is_relative_to(dest_dir.resolve()) or not src.is_file():
        raise FileNotFoundError(f"Addon not found: {kind}/{safe_name}")
    is_disabled = safe_name.lower().endswith(".disabled")
    if enabled and is_disabled:
        new_name = safe_name[:-len(".disabled")]
    elif not enabled and not is_disabled:
        new_name = safe_name + ".disabled"
    else:
        return {"ok": True, "filename": safe_name, "enabled": enabled}
    dst = (dest_dir / new_name).resolve()
    if not dst.is_relative_to(dest_dir.resolve()):
        raise ValueError("Target path escapes addon directory.")
    os.replace(src, dst)
    return {"ok": True, "filename": new_name, "enabled": enabled}


def remove_addon(server_dir: Path, kind: str, filename: str) -> Dict[str, Any]:
    dest_dir = _resolve_kind_dir(server_dir, kind)
    safe_name = sanitize_filename(filename, allow_disabled=True)
    target = (dest_dir / safe_name).resolve()
    if not target.is_relative_to(dest_dir.resolve()) or not target.is_file():
        raise FileNotFoundError(f"Addon not found: {kind}/{safe_name}")
    target.unlink()
    return {"ok": True, "removed": safe_name, "kind": kind}


def _resolve_project_type(project_type: str, loader: str) -> str:
    norm_type = (project_type or "auto").strip().lower()
    if norm_type in ("plugin", "mod", "modpack", "datapack"):
        return norm_type
    clean_loader = (loader or "paper").strip().lower()
    if clean_loader in ("paper", "folia", "purpur", "spigot"):
        return "plugin"
    if clean_loader == "datapack":
        return "datapack"
    return "mod"


def _validate_modrinth_id(value: str, label: str = "project ID") -> str:
    clean = (value or "").strip()
    if not clean or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", clean):
        raise ValueError(f"Invalid Modrinth {label} {value!r}.")
    return clean


def search_modrinth(
    query: str = "",
    loader: str = "paper",
    mc_version: str = "1.21.4",
    limit: int = 12,
    fetch_fn: Optional[FetchJsonFn] = None,
    project_type: str = "auto",
    sort: str = "downloads",
    category: str = "",
    offset: int = 0,
    server_only: bool = True,
) -> Dict[str, Any]:
    fetcher = fetch_fn or _default_fetch_json
    clean_loader = (loader or "paper").strip().lower() or "paper"
    clean_version = (mc_version or "").strip()
    resolved_type = _resolve_project_type(project_type, clean_loader)
    clean_sort = (sort or "downloads").strip().lower()
    if clean_sort not in ALLOWED_SORT_INDEXES:
        clean_sort = "downloads"
    clean_cat = (category or "").strip().lower()
    if clean_cat and not re.fullmatch(r"[a-z0-9_-]{1,40}", clean_cat):
        raise ValueError(f"Invalid category filter {category!r}.")
    clamped_limit = max(1, min(25, int(limit)))
    clamped_offset = max(0, int(offset))

    facets: List[List[str]] = [[f"project_type:{resolved_type}"]]
    if resolved_type == "plugin":
        if clean_loader in ("paper", "folia", "purpur", "spigot"):
            facets.append([f"categories:{clean_loader}", "categories:paper"])
    elif resolved_type == "mod":
        if clean_loader in ("fabric", "neoforge", "forge", "quilt"):
            facets.append([f"categories:{clean_loader}"])
    elif resolved_type == "modpack":
        if clean_loader in ("fabric", "neoforge", "forge", "quilt"):
            facets.append([f"categories:{clean_loader}"])
    if clean_cat:
        facets.append([f"categories:{clean_cat}"])
    if clean_version:
        facets.append([f"versions:{clean_version}"])
    if server_only and resolved_type in ("mod", "plugin"):
        facets.append(["server_side:required", "server_side:optional"])

    params = {
        "query": (query or "").strip(),
        "limit": str(clamped_limit),
        "offset": str(clamped_offset),
        "index": clean_sort,
        "facets": json.dumps(facets),
    }
    url = f"{MODRINTH_API_BASE}/search?{urllib.parse.urlencode(params)}"
    payload = fetcher(url)
    hits_raw = payload.get("hits", []) if isinstance(payload, dict) else []
    total_hits = int(payload.get("total_hits", len(hits_raw))) if isinstance(payload, dict) else len(hits_raw)
    hits: List[Dict[str, Any]] = []
    for item in hits_raw:
        if not isinstance(item, dict):
            continue
        hits.append({
            "project_id": str(item.get("project_id") or item.get("slug") or ""),
            "slug": str(item.get("slug") or ""),
            "title": str(item.get("title") or item.get("slug") or "Unknown"),
            "description": str(item.get("description") or ""),
            "author": str(item.get("author") or ""),
            "downloads": int(item.get("downloads") or 0),
            "project_type": str(item.get("project_type") or resolved_type),
            "categories": list(item.get("categories") or []),
            "server_side": str(item.get("server_side") or "unknown"),
            "client_side": str(item.get("client_side") or "unknown"),
            "latest_version": str(item.get("latest_version") or ""),
            "date_modified": str(item.get("date_modified") or ""),
        })
    return {
        "query": (query or "").strip(),
        "loader": clean_loader,
        "mc_version": clean_version,
        "project_type": resolved_type,
        "sort": clean_sort,
        "category": clean_cat,
        "offset": clamped_offset,
        "limit": clamped_limit,
        "total_hits": total_hits,
        "hits": hits,
    }


def _normalize_version_summary(ver: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    files = ver.get("files") if isinstance(ver.get("files"), list) else []
    if not files:
        return None
    primary = next((f for f in files if isinstance(f, dict) and f.get("primary")), files[0])
    return {
        "version_id": str(ver.get("id") or ""),
        "version_number": str(ver.get("version_number") or ""),
        "name": str(ver.get("name") or ver.get("version_number") or "Release"),
        "version_type": str(ver.get("version_type") or "release"),
        "game_versions": list(ver.get("game_versions") or []),
        "loaders": list(ver.get("loaders") or []),
        "date_published": str(ver.get("date_published") or ""),
        "filename": str(primary.get("filename") or ""),
        "size_bytes": int(primary.get("size") or 0),
    }


def get_modrinth_project(
    project_id: str,
    loader: str = "paper",
    mc_version: str = "1.21.4",
    project_type: str = "auto",
    fetch_fn: Optional[FetchJsonFn] = None,
) -> Dict[str, Any]:
    clean_id = _validate_modrinth_id(project_id, "project ID")
    fetcher = fetch_fn or _default_fetch_json
    clean_loader = (loader or "paper").strip().lower() or "paper"
    clean_version = (mc_version or "").strip()
    resolved_type = _resolve_project_type(project_type, clean_loader)

    proj_url = f"{MODRINTH_API_BASE}/project/{urllib.parse.quote(clean_id)}"
    proj_raw = fetcher(proj_url)
    if not isinstance(proj_raw, dict):
        raise ValueError(f"Project {clean_id!r} not found on Modrinth.")

    query_params: Dict[str, str] = {}
    if resolved_type != "modpack" and clean_loader in ("paper", "folia", "purpur", "spigot", "fabric", "neoforge", "forge", "quilt", "datapack"):
        query_params["loaders"] = json.dumps([clean_loader])
    if clean_version:
        query_params["game_versions"] = json.dumps([clean_version])

    ver_base = f"{MODRINTH_API_BASE}/project/{urllib.parse.quote(clean_id)}/version"
    ver_url = f"{ver_base}?{urllib.parse.urlencode(query_params)}" if query_params else ver_base
    versions_raw = fetcher(ver_url)
    exact_match = True
    if (not isinstance(versions_raw, list) or not versions_raw) and clean_version:
        exact_match = False
        fallback_params: Dict[str, str] = {}
        if "loaders" in query_params:
            fallback_params["loaders"] = query_params["loaders"]
        fb_url = f"{ver_base}?{urllib.parse.urlencode(fallback_params)}" if fallback_params else ver_base
        versions_raw = fetcher(fb_url)

    versions: List[Dict[str, Any]] = []
    if isinstance(versions_raw, list):
        for ver in versions_raw[:15]:
            if isinstance(ver, dict):
                summary = _normalize_version_summary(ver)
                if summary is not None:
                    versions.append(summary)

    lic_raw = proj_raw.get("license")
    license_id = str(lic_raw.get("id") or "") if isinstance(lic_raw, dict) else str(lic_raw or "")
    project = {
        "project_id": str(proj_raw.get("id") or clean_id),
        "slug": str(proj_raw.get("slug") or clean_id),
        "title": str(proj_raw.get("title") or clean_id),
        "description": str(proj_raw.get("description") or ""),
        "project_type": str(proj_raw.get("project_type") or resolved_type),
        "server_side": str(proj_raw.get("server_side") or "unknown"),
        "client_side": str(proj_raw.get("client_side") or "unknown"),
        "downloads": int(proj_raw.get("downloads") or 0),
        "license": license_id,
        "categories": list(proj_raw.get("categories") or []),
    }
    return {
        "project": project,
        "versions": versions,
        "exact_version_match": exact_match,
    }


def install_from_modrinth(
    server_dir: Path,
    project_id: str,
    loader: str = "paper",
    mc_version: str = "1.21.4",
    fetch_fn: Optional[FetchJsonFn] = None,
    download_fn: Optional[DownloadBytesFn] = None,
    version_id: str = "",
    project_type: str = "auto",
) -> Dict[str, Any]:
    clean_id = _validate_modrinth_id(project_id, "project ID")
    clean_ver_id = _validate_modrinth_id(version_id, "version ID") if (version_id or "").strip() else ""
    fetcher = fetch_fn or _default_fetch_json
    dl = download_fn or _default_download_bytes
    clean_loader = (loader or "paper").strip().lower() or "paper"
    resolved_type = _resolve_project_type(project_type, clean_loader)

    if clean_ver_id:
        ver_url = f"{MODRINTH_API_BASE}/version/{urllib.parse.quote(clean_ver_id)}"
        chosen = fetcher(ver_url)
        if not isinstance(chosen, dict):
            raise ValueError(f"Modrinth version {clean_ver_id!r} not found.")
    else:
        query_params: Dict[str, str] = {}
        if resolved_type != "modpack" and clean_loader in ("paper", "folia", "purpur", "spigot", "fabric", "neoforge", "forge", "quilt", "datapack"):
            query_params["loaders"] = json.dumps([clean_loader])
        if (mc_version or "").strip():
            query_params["game_versions"] = json.dumps([mc_version.strip()])

        url = f"{MODRINTH_API_BASE}/project/{urllib.parse.quote(clean_id)}/version"
        if query_params:
            url += f"?{urllib.parse.urlencode(query_params)}"
        versions = fetcher(url)
        if not isinstance(versions, list) or not versions:
            raise ValueError(
                f"No Modrinth release found for {clean_id!r} ({clean_loader} / {mc_version or 'any'})."
            )
        chosen = versions[0]

    files = chosen.get("files") if isinstance(chosen, dict) else []
    if not files:
        raise ValueError(f"Modrinth version for {clean_id!r} has no downloadable files.")
    primary = next((f for f in files if isinstance(f, dict) and f.get("primary")), files[0])
    dl_url = _validate_download_url(str(primary.get("url") or ""))
    filename = sanitize_filename(str(primary.get("filename") or ""), allow_disabled=False)
    hashes = primary.get("hashes") if isinstance(primary.get("hashes"), dict) else {}
    expected_sha512 = str(hashes.get("sha512") or "").lower()
    if not expected_sha512 or not re.fullmatch(r"[0-9a-f]{128}", expected_sha512):
        raise ValueError("Modrinth release file missing valid SHA-512 hash.")

    raw_bytes = dl(dl_url)
    actual_sha512 = hashlib.sha512(raw_bytes).hexdigest().lower()
    if actual_sha512 != expected_sha512:
        raise ValueError(
            f"SHA-512 verification failed for {filename} "
            f"(expected {expected_sha512[:12]}..., got {actual_sha512[:12]}...)."
        )

    target_kind = "auto" if filename.lower().endswith(".mrpack") else (
        "datapacks" if resolved_type == "datapack" else (
            "plugins" if resolved_type == "plugin" else "mods"
        )
    )
    result = import_addon_bytes(
        server_dir=server_dir,
        filename=filename,
        raw_bytes=raw_bytes,
        target_kind=target_kind,
        download_fn=dl,
    )
    result["sha512_verified"] = True
    result["source"] = "modrinth"
    return result
