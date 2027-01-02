#!/usr/bin/env python3
"""PiScaleMC Free Custom-Domain DNS Helper (zero external dependencies).

Generates and verifies standard RFC 2782 SRV + RFC 1034 CNAME DNS records for
pointing a custom domain (e.g. play.example.com) at a FREE playit.gg tunnel
without requiring playit.gg Premium.

Handles:
  - Strict endpoint parsing (host or host:port; rejects URL schemes).
  - Cross-platform `nslookup -type=SRV` parsing (Windows + Linux/BIND).
  - Automatic unwrapping of upstream `*.gl.joinmc.link` / `*.joinmc.link` SRV
    records to avoid the RFC 2782 SRV-to-SRV trap.
  - Exact provider formatting for Name.com, Cloudflare (gray cloud only), and
    generic DNS hosts.
  - Separate `bedrock.<apex>` CNAME subdomain to avoid RFC 1034 CNAME+SRV
    collisions on the Java hostname.
"""

from __future__ import annotations

import re
import subprocess
from typing import Any, Callable, Dict, List, Optional, Tuple

SUPPORTED_PROVIDERS = ("name.com", "cloudflare", "generic")
DEFAULT_TTL = 300
DEFAULT_SRV_PRIORITY = 0
DEFAULT_SRV_WEIGHT = 5
LOOKUP_TIMEOUT_SECONDS = 8.0

_HOSTNAME_RE = re.compile(
    r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$"
)
_FQDN_WITH_UNDERSCORE_RE = re.compile(
    r"^[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?(?:\.[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?)+$"
)
_SCHEME_RE = re.compile(r"^[a-z][a-z0-9+.-]*://", re.IGNORECASE)

_MULTIPART_TLDS = frozenset({
    "co.uk", "org.uk", "ac.uk", "gov.uk",
    "com.au", "net.au", "org.au",
    "co.nz", "net.nz", "org.nz",
    "co.jp", "ne.jp", "or.jp",
    "com.br", "co.za", "co.in",
})

# Linux/BIND nslookup: `_minecraft._tcp.example.com  service = 0 5 25565 target.host.`
_BIND_SRV_RE = re.compile(
    r"\bservice\s*=\s*(\d+)\s+(\d+)\s+(\d+)\s+([A-Za-z0-9._-]+)",
    re.IGNORECASE,
)
# Windows nslookup stanza fields
_WIN_PRI_RE = re.compile(r"\bpriority\s*=\s*(\d+)", re.IGNORECASE)
_WIN_WGT_RE = re.compile(r"\bweight\s*=\s*(\d+)", re.IGNORECASE)
_WIN_PORT_RE = re.compile(r"\bport\s*=\s*(\d+)", re.IGNORECASE)
_WIN_HOST_RE = re.compile(r"\bsvr\s+hostname\s*=\s*([A-Za-z0-9._-]+)", re.IGNORECASE)

_NXDOMAIN_MARKERS = (
    "non-existent domain",
    "can't find",
    "nxdomain",
    "server failed",
    "no answer",
    "no response",
    "timed out",
    "connection refused",
)


def _clean_hostname(raw: str, allow_underscore: bool = False) -> str:
    cleaned = raw.strip().lower().rstrip(".")
    if not cleaned or len(cleaned) > 253:
        raise ValueError(f"Invalid hostname {raw!r}.")
    pattern = _FQDN_WITH_UNDERSCORE_RE if allow_underscore else _HOSTNAME_RE
    if not pattern.match(cleaned):
        raise ValueError(f"Invalid hostname {raw!r}.")
    return cleaned


def is_joinmc_link_host(host: str) -> bool:
    """Return True if host is a playit.gg SRV wrapper domain (*.joinmc.link)."""
    low = host.strip().lower().rstrip(".")
    return low.endswith(".gl.joinmc.link") or low.endswith(".joinmc.link")


def parse_tunnel_endpoint(raw: str) -> Dict[str, Any]:
    """Parse a tunnel endpoint of the form `host:port` or `host`.

    Strips whitespace and optional trailing dot, rejects URL schemes such as
    `tcp://` or `udp://`, validates RFC 1123 hostname and port range 1..65535.
    """
    text = (raw or "").strip()
    if not text:
        raise ValueError("Tunnel endpoint cannot be empty.")
    if _SCHEME_RE.match(text):
        raise ValueError("Enter only host or host:port (do not include tcp://, udp://, or http://).")
    if "/" in text or any(ch.isspace() for ch in text):
        raise ValueError(f"Invalid tunnel endpoint {raw!r} (must be host or host:port).")
    if text.count(":") > 1:
        raise ValueError(f"Invalid tunnel endpoint {raw!r} (unexpected extra ':').")

    normalized = text.rstrip(".")
    port: Optional[int] = None
    if ":" in normalized:
        host_part, port_part = normalized.split(":", 1)
        if not port_part.isdigit():
            raise ValueError(f"Invalid port {port_part!r} in endpoint {raw!r}.")
        port = int(port_part)
        if not (1 <= port <= 65535):
            raise ValueError(f"Port must be between 1 and 65535 (got {port}).")
    else:
        host_part = normalized

    host = _clean_hostname(host_part, allow_underscore=False)
    return {"host": host, "port": port, "raw": text}


def split_domain_parts(custom_domain: str) -> Tuple[str, str]:
    """Split `custom_domain` into `(subdomain, apex)`.

    Examples:
      `play.example.com` -> `("play", "example.com")`
      `example.com` -> `("", "example.com")`
      `play.example.co.uk` -> `("play", "example.co.uk")`
    """
    clean = _clean_hostname(custom_domain, allow_underscore=False)
    labels = clean.split(".")
    apex_len = 2
    if len(labels) >= 3 and ".".join(labels[-2:]) in _MULTIPART_TLDS:
        apex_len = 3
    if len(labels) <= apex_len:
        return "", clean
    return ".".join(labels[:-apex_len]), ".".join(labels[-apex_len:])


def _default_nslookup_runner(args: List[str], timeout_sec: float) -> Tuple[int, str]:
    proc = subprocess.run(
        args,
        shell=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_sec,
    )
    combined = (proc.stdout or "") + "\n" + (proc.stderr or "")
    return int(proc.returncode), combined


def _parse_srv_output(output: str) -> List[Dict[str, Any]]:
    records: List[Dict[str, Any]] = []
    seen: set[Tuple[int, int, int, str]] = set()

    def _add(priority: int, weight: int, port: int, target: str) -> None:
        clean_target = target.strip().lower().rstrip(".")
        if not clean_target or not (1 <= port <= 65535):
            return
        if not _HOSTNAME_RE.match(clean_target):
            return
        key = (priority, weight, port, clean_target)
        if key not in seen:
            seen.add(key)
            records.append({
                "priority": priority,
                "weight": weight,
                "port": port,
                "target": clean_target,
            })

    # 1. Linux / BIND single-line format
    for match in _BIND_SRV_RE.finditer(output):
        _add(int(match.group(1)), int(match.group(2)), int(match.group(3)), match.group(4))

    # 2. Windows multi-line stanza format
    cur_pri: Optional[int] = None
    cur_wgt: Optional[int] = None
    cur_port: Optional[int] = None
    cur_host: Optional[str] = None

    def _flush_win() -> None:
        nonlocal cur_pri, cur_wgt, cur_port, cur_host
        if cur_pri is not None and cur_wgt is not None and cur_port is not None and cur_host is not None:
            _add(cur_pri, cur_wgt, cur_port, cur_host)
        cur_pri = cur_wgt = cur_port = None
        cur_host = None

    for line in output.splitlines():
        if "srv service location" in line.lower():
            _flush_win()
            continue
        m_pri = _WIN_PRI_RE.search(line)
        if m_pri:
            cur_pri = int(m_pri.group(1))
            continue
        m_wgt = _WIN_WGT_RE.search(line)
        if m_wgt:
            cur_wgt = int(m_wgt.group(1))
            continue
        m_port = _WIN_PORT_RE.search(line)
        if m_port:
            cur_port = int(m_port.group(1))
            continue
        m_host = _WIN_HOST_RE.search(line)
        if m_host:
            cur_host = m_host.group(1)
            _flush_win()
    _flush_win()

    records.sort(key=lambda r: (r["priority"], -r["weight"], r["port"], r["target"]))
    return records


def lookup_srv_records(
    fqdn: str,
    timeout_sec: float = LOOKUP_TIMEOUT_SECONDS,
    runner: Optional[Callable[[List[str], float], Tuple[int, str]]] = None,
) -> List[Dict[str, Any]]:
    """Run `nslookup -type=SRV <fqdn>` (shell=False) and return sorted SRV records.

    Returns an empty list on missing `nslookup`, timeout, or lookup error.
    """
    try:
        clean_fqdn = _clean_hostname(fqdn, allow_underscore=True)
    except ValueError:
        return []
    exec_fn = runner or _default_nslookup_runner
    try:
        _, output = exec_fn(["nslookup", "-type=SRV", clean_fqdn], timeout_sec)
    except (FileNotFoundError, OSError, subprocess.TimeoutExpired):
        return []
    return _parse_srv_output(output)


def resolve_playit_target(
    host: str,
    port: Optional[int],
    lookup_fn: Optional[Callable[[str], List[Dict[str, Any]]]] = None,
) -> Dict[str, Any]:
    """Unwrap upstream `*.joinmc.link` SRV records to their real A-record host + port.

    RFC 2782 forbids pointing an SRV record at another SRV-only hostname.
    """
    clean_host = _clean_hostname(host, allow_underscore=False)
    should_unwrap = port is None or is_joinmc_link_host(clean_host)
    if not should_unwrap:
        return {
            "host": clean_host,
            "port": port,
            "unwrapped": False,
            "original_host": clean_host,
            "original_port": port,
            "note": "Direct host:port endpoint provided (no upstream SRV unwrap needed).",
        }

    query = f"_minecraft._tcp.{clean_host}"
    fn = lookup_fn or lookup_srv_records
    records = fn(query)
    if records:
        top = records[0]
        target = str(top["target"]).strip().lower().rstrip(".")
        target_port = int(top["port"])
        if is_joinmc_link_host(target):
            return {
                "host": target,
                "port": target_port,
                "unwrapped": False,
                "original_host": clean_host,
                "original_port": port,
                "note": (
                    f"Upstream SRV {query} still points to a joinmc.link wrapper ({target}:{target_port}); "
                    "verify the real allocation target in your playit.gg dashboard."
                ),
            }
        return {
            "host": target,
            "port": target_port,
            "unwrapped": True,
            "original_host": clean_host,
            "original_port": port,
            "note": f"Unwrapped upstream SRV {query} -> {target}:{target_port} (RFC 2782 safe).",
        }

    note = (
        f"No upstream SRV record found for {query}. "
        "Enter the underlying allocation host:port (e.g. from your playit.gg tunnel details) "
        "to avoid the RFC 2782 SRV-to-SRV trap."
    )
    return {
        "host": clean_host,
        "port": port,
        "unwrapped": False,
        "original_host": clean_host,
        "original_port": port,
        "note": note,
    }


def generate_dns_records(
    custom_domain: str,
    java_endpoint: str,
    bedrock_endpoint: str = "",
    provider: str = "name.com",
    resolve_upstream: bool = True,
    lookup_fn: Optional[Callable[[str], List[Dict[str, Any]]]] = None,
) -> Dict[str, Any]:
    """Generate RFC 2782/1034 DNS records for using a custom domain with free playit.gg."""
    prov = (provider or "name.com").strip().lower()
    if prov not in SUPPORTED_PROVIDERS:
        raise ValueError(f"Unsupported provider {provider!r}; expected one of {SUPPORTED_PROVIDERS}.")

    clean_domain = _clean_hostname(custom_domain, allow_underscore=False)
    sub, apex = split_domain_parts(clean_domain)
    java_parsed = parse_tunnel_endpoint(java_endpoint)

    if resolve_upstream:
        upstream = resolve_playit_target(java_parsed["host"], java_parsed["port"], lookup_fn=lookup_fn)
    else:
        upstream = {
            "host": java_parsed["host"],
            "port": java_parsed["port"],
            "unwrapped": False,
            "original_host": java_parsed["host"],
            "original_port": java_parsed["port"],
            "note": "Upstream SRV resolution disabled.",
        }

    resolved_host = str(upstream["host"])
    resolved_port = upstream["port"]
    warnings: List[str] = []

    if resolved_port is None:
        raise ValueError(
            f"Could not determine Java tunnel port for {java_parsed['host']}. "
            "Include ':PORT' or ensure upstream SRV lookup is reachable."
        )

    if is_joinmc_link_host(resolved_host):
        warnings.append(
            f"SRV-to-SRV warning (RFC 2782): target {resolved_host!r} is a joinmc.link wrapper, "
            "not a guaranteed A/AAAA host. Unwrap its underlying host:port from playit.gg before saving."
        )

    srv_rel_host = f"_minecraft._tcp.{sub}" if sub else "_minecraft._tcp"
    srv_fqdn = f"_minecraft._tcp.{clean_domain}"
    if prov == "generic":
        srv_display_host = srv_fqdn
    else:
        srv_display_host = srv_rel_host

    namecom_answer = f"{DEFAULT_SRV_WEIGHT} {resolved_port} {resolved_host}"
    if prov == "name.com":
        answer_value = namecom_answer
        answer_note = (
            f"Name.com: enter Host as '{srv_display_host}' (NOT full domain, to avoid double-domain suffix). "
            "Put Priority (0) in its own field; Answer is '<weight> <port> <target>'."
        )
    elif prov == "cloudflare":
        answer_value = f"{DEFAULT_SRV_PRIORITY} {DEFAULT_SRV_WEIGHT} {resolved_port} {resolved_host}"
        answer_note = "Cloudflare: set Service=_minecraft, Protocol=_tcp, DNS only (gray cloud)."
    else:
        answer_value = f"{DEFAULT_SRV_PRIORITY} {DEFAULT_SRV_WEIGHT} {resolved_port} {resolved_host}."
        answer_note = "Include trailing dot on target if your DNS host expects full FQDNs."

    records: List[Dict[str, Any]] = [
        {
            "purpose": "Java Edition (TCP)",
            "type": "SRV",
            "host": srv_rel_host,
            "display_host": srv_display_host,
            "fqdn": srv_fqdn,
            "priority": DEFAULT_SRV_PRIORITY,
            "weight": DEFAULT_SRV_WEIGHT,
            "port": int(resolved_port),
            "target": resolved_host,
            "ttl": DEFAULT_TTL,
            "answer": answer_value,
            "namecom_answer": namecom_answer,
            "proxy_status": "DNS only (gray)" if prov == "cloudflare" else "N/A",
            "note": answer_note,
        }
    ]

    bedrock_connect = ""
    if bedrock_endpoint and bedrock_endpoint.strip():
        bedrock_parsed = parse_tunnel_endpoint(bedrock_endpoint)
        bedrock_host = str(bedrock_parsed["host"])
        bedrock_port = bedrock_parsed["port"]

        # Avoid RFC 1034 CNAME+SRV collision on the exact Java hostname
        bedrock_sub = "bedrock"
        bedrock_fqdn = f"{bedrock_sub}.{apex}"
        if bedrock_fqdn == clean_domain:
            bedrock_sub = "mc-bedrock"
            bedrock_fqdn = f"{bedrock_sub}.{apex}"

        bedrock_display_host = bedrock_fqdn if prov == "generic" else bedrock_sub
        bedrock_answer = f"{bedrock_host}." if prov == "generic" else bedrock_host
        records.append({
            "purpose": "Bedrock Edition (UDP via Geyser)",
            "type": "CNAME",
            "host": bedrock_sub,
            "display_host": bedrock_display_host,
            "fqdn": bedrock_fqdn,
            "priority": None,
            "weight": None,
            "port": bedrock_port,
            "target": bedrock_host,
            "ttl": DEFAULT_TTL,
            "answer": bedrock_answer,
            "namecom_answer": bedrock_host,
            "proxy_status": "DNS only (gray)" if prov == "cloudflare" else "N/A",
            "note": (
                "Separate subdomain avoids RFC 1034 CNAME+SRV collision with Java. "
                "Gray cloud only on Cloudflare."
            ),
        })
        if bedrock_port is not None:
            bedrock_connect = f"{bedrock_fqdn}:{bedrock_port}"
            warnings.append(
                f"Bedrock ignores _minecraft._tcp SRV records: Bedrock players must enter address "
                f"{bedrock_fqdn} AND port {bedrock_port}."
            )
        else:
            bedrock_connect = bedrock_fqdn
            warnings.append(
                f"Bedrock ignores _minecraft._tcp SRV records: Bedrock players must enter address "
                f"{bedrock_fqdn} AND your playit.gg UDP port."
            )

    warnings.append(
        "Free playit.gg tunnels can change host/port if deleted or recreated. "
        "Keep TTL at 300s and re-run Verify Live DNS after any tunnel change."
    )
    if prov == "cloudflare":
        warnings.append(
            "Cloudflare warning: set every Minecraft DNS record to DNS only (gray cloud). "
            "Orange-cloud proxying breaks TCP 25565 and UDP 19132."
        )

    return {
        "custom_domain": clean_domain,
        "apex": apex,
        "subdomain": sub,
        "provider": prov,
        "records": records,
        "warnings": warnings,
        "java_connect": clean_domain,
        "bedrock_connect": bedrock_connect,
        "upstream_resolution": upstream,
    }


def _host_resolves(
    fqdn: str,
    timeout_sec: float,
    runner: Optional[Callable[[List[str], float], Tuple[int, str]]] = None,
) -> Tuple[bool, str]:
    clean = _clean_hostname(fqdn, allow_underscore=False)
    exec_fn = runner or _default_nslookup_runner
    try:
        rc, output = exec_fn(["nslookup", clean], timeout_sec)
    except (FileNotFoundError, OSError, subprocess.TimeoutExpired) as exc:
        return False, f"Lookup failed: {exc}"
    low = output.lower()
    if any(marker in low for marker in _NXDOMAIN_MARKERS):
        return False, f"{clean} did not resolve (NXDOMAIN / lookup error)."
    if rc != 0:
        return False, f"nslookup returned exit code {rc} for {clean}."
    # Expect an Answer/Address line after the DNS server header block
    lines = [ln.strip() for ln in output.splitlines() if ln.strip()]
    address_lines = [ln for ln in lines if ln.lower().startswith("address") or "canonical name" in ln.lower()]
    if len(address_lines) >= 2 or any("canonical name" in ln.lower() for ln in lines):
        return True, f"{clean} resolves."
    return False, f"No A/CNAME answer detected for {clean}."


def verify_custom_domain_dns(
    custom_domain: str,
    expected_java_host: str = "",
    expected_java_port: Optional[int] = None,
    bedrock_domain: str = "",
    runner: Optional[Callable[[List[str], float], Tuple[int, str]]] = None,
) -> Dict[str, Any]:
    """Verify live SRV (and optional Bedrock CNAME/A) DNS records via `nslookup`."""
    clean_domain = _clean_hostname(custom_domain, allow_underscore=False)
    srv_fqdn = f"_minecraft._tcp.{clean_domain}"
    srv_records = lookup_srv_records(srv_fqdn, runner=runner)
    checks: List[Dict[str, Any]] = []

    if not srv_records:
        checks.append({
            "name": "Java SRV Record",
            "ok": False,
            "detail": (
                f"No SRV record found for {srv_fqdn}. Check Host/Answer syntax, keep TTL at 300s, "
                "and wait if your resolver cached a prior NXDOMAIN (negative cache)."
            ),
        })
    else:
        top = srv_records[0]
        checks.append({
            "name": "Java SRV Record",
            "ok": True,
            "detail": f"Found {srv_fqdn} -> {top['target']}:{top['port']} (pri={top['priority']}, weight={top['weight']}).",
        })

        # RFC 2782 SRV-to-SRV trap check
        is_trap = is_joinmc_link_host(top["target"])
        checks.append({
            "name": "RFC 2782 Target Check",
            "ok": not is_trap,
            "detail": (
                f"Target {top['target']} is a joinmc.link SRV wrapper (unwrap to underlying A-record host!)."
                if is_trap
                else f"Target {top['target']} is not a joinmc.link wrapper."
            ),
        })

        if expected_java_host and expected_java_host.strip():
            exp_host = _clean_hostname(expected_java_host, allow_underscore=False)
            matches = top["target"] == exp_host
            checks.append({
                "name": "Java Target Host Match",
                "ok": matches,
                "detail": (
                    f"Matches expected host {exp_host}."
                    if matches
                    else f"Expected {exp_host}, got {top['target']}."
                ),
            })

        if expected_java_port is not None:
            exp_port = int(expected_java_port)
            matches_port = top["port"] == exp_port
            checks.append({
                "name": "Java Target Port Match",
                "ok": matches_port,
                "detail": (
                    f"Matches expected port {exp_port}."
                    if matches_port
                    else f"Expected port {exp_port}, got {top['port']}."
                ),
            })

    if bedrock_domain and bedrock_domain.strip():
        clean_bedrock = _clean_hostname(bedrock_domain, allow_underscore=False)
        b_ok, b_detail = _host_resolves(clean_bedrock, LOOKUP_TIMEOUT_SECONDS, runner=runner)
        checks.append({
            "name": "Bedrock Host Resolution",
            "ok": b_ok,
            "detail": b_detail,
        })

    all_ok = bool(checks) and all(bool(c["ok"]) for c in checks)
    passed = sum(1 for c in checks if c["ok"])
    summary = (
        f"PASS ({passed}/{len(checks)} checks passed for {clean_domain})"
        if all_ok
        else f"FAIL ({passed}/{len(checks)} checks passed for {clean_domain})"
    )
    return {
        "ok": all_ok,
        "custom_domain": clean_domain,
        "checks": checks,
        "srv_records": srv_records,
        "summary": summary,
    }
