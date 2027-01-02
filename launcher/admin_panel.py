#!/usr/bin/env python3
"""PIN-Protected Mobile Host Controls for PiScaleMC (zero external dependencies).

Defaults strictly to 127.0.0.1:8787. Refuses non-loopback bind addresses unless
both --allow-lan AND a PIN of at least 6 characters (--pin or
PISCALEMC_ADMIN_PIN) are provided.

Security guarantees:
  - Constant-time PIN verification via hmac.compare_digest (X-PiScale-PIN or
    Authorization: Bearer <pin>).
  - Per-IP brute-force lockout after 5 failed attempts (HTTP 429 + Retry-After)
    with a bounded tracking map (no unbounded memory growth).
  - Strict Origin / Sec-Fetch-Site validation on POST requests.
  - Zero external JS/CSS CDNs; textContent-only DOM rendering (no innerHTML).
  - Zero shell=True subprocess invocations.
"""

from __future__ import annotations

import argparse
import hmac
import ipaddress
import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Sequence, Tuple
from urllib.parse import urlparse

LAUNCHER_DIR = Path(__file__).resolve().parent
REPO_ROOT = LAUNCHER_DIR.parent

if str(LAUNCHER_DIR) not in sys.path:
    sys.path.insert(0, str(LAUNCHER_DIR))

from process_runner import ProcessManager, _read_server_port  # noqa: E402

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8787
MIN_PIN_LENGTH = 6
MAX_FAILED_ATTEMPTS = 5
LOCKOUT_SECONDS = 300.0
MAX_TRACKED_IPS = 1024
MAX_REQUEST_BODY_BYTES = 65536

ALLOWED_BOOL_KEYS = frozenset({"pvp", "white-list"})
ALLOWED_DIFFICULTIES = frozenset({"peaceful", "easy", "normal", "hard"})
ALLOWED_PROPERTY_KEYS = ALLOWED_BOOL_KEYS | {"difficulty"}

CSP_HEADER = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-inline'; "
    "style-src 'self' 'unsafe-inline'; "
    "connect-src 'self'; "
    "img-src 'self' data:; "
    "frame-ancestors 'none'; "
    "base-uri 'none'"
)

INDEX_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>PiScaleMC Host Controls</title>
<style>
  :root {
    --bg: #0f172a; --card: #1e293b; --border: #334155;
    --text: #f1f5f9; --muted: #94a3b8; --accent: #22c55e;
    --danger: #ef4444; --warn: #f59e0b;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0; padding: 16px; font-family: system-ui, -apple-system, sans-serif;
    background: var(--bg); color: var(--text); max-width: 560px; margin-inline: auto;
  }
  h1 { font-size: 1.3rem; margin: 0 0 4px; }
  .sub { color: var(--muted); font-size: 0.85rem; margin-bottom: 16px; }
  .card {
    background: var(--card); border: 1px solid var(--border);
    border-radius: 12px; padding: 14px; margin-bottom: 12px;
  }
  .card h2 { font-size: 0.95rem; margin: 0 0 10px; color: var(--muted); text-transform: uppercase; letter-spacing: 0.04em; }
  .grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }
  .metric { background: rgba(15, 23, 42, 0.6); border-radius: 8px; padding: 10px; }
  .metric .label { font-size: 0.72rem; color: var(--muted); }
  .metric .val { font-size: 1.15rem; font-weight: 700; margin-top: 2px; word-break: break-word; }
  .row { display: flex; justify-content: space-between; align-items: center; gap: 10px; padding: 8px 0; border-bottom: 1px solid var(--border); }
  .row:last-child { border-bottom: none; }
  .power-head { display: flex; justify-content: space-between; align-items: center; gap: 8px; margin-bottom: 10px; }
  .state-pill {
    display: inline-block; padding: 4px 10px; border-radius: 999px; font-size: 0.78rem;
    font-weight: 700; letter-spacing: 0.03em; background: #334155; color: var(--text);
  }
  .state-pill.run { background: rgba(34, 197, 94, 0.2); color: #86efac; }
  .state-pill.sleep { background: rgba(245, 158, 11, 0.2); color: #fcd34d; }
  .power-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; }
  input[type="password"], select {
    background: #0f172a; color: var(--text); border: 1px solid var(--border);
    border-radius: 8px; padding: 10px 12px; font-size: 1rem; width: 100%;
  }
  button {
    background: var(--accent); color: #052e16; border: none; border-radius: 8px;
    padding: 12px 14px; font-weight: 700; font-size: 0.92rem; cursor: pointer; min-width: 88px;
  }
  button.secondary { background: #334155; color: var(--text); }
  button.warn { background: var(--warn); color: #1c1917; }
  button.danger { background: var(--danger); color: #fff; }
  button:disabled { opacity: 0.5; cursor: not-allowed; }
  .msg { font-size: 0.85rem; margin-top: 8px; min-height: 1.2em; color: var(--muted); }
  .msg.err { color: #fca5a5; }
  .msg.ok { color: #86efac; }
  .hidden { display: none; }
  .pin-row { display: flex; gap: 8px; }
</style>
</head>
<body>
  <h1>PiScaleMC Host Controls</h1>
  <div class="sub">Local PIN-protected mobile control panel</div>

  <div id="auth-card" class="card">
    <h2>Unlock Panel</h2>
    <div class="pin-row">
      <input id="pin-input" type="password" inputmode="text" autocomplete="off" placeholder="Enter host PIN">
      <button id="unlock-btn" type="button">Unlock</button>
    </div>
    <div id="auth-msg" class="msg"></div>
  </div>

  <div id="panel" class="hidden">
    <div class="card">
      <div class="power-head">
        <h2 style="margin:0;">Power &amp; RAM Control</h2>
        <span id="power-badge" class="state-pill">STOPPED (0 MB)</span>
      </div>
      <div class="power-grid">
        <button id="pw-start" type="button">Start</button>
        <button id="pw-eco" class="secondary" type="button">Eco Start</button>
        <button id="pw-sleep" class="warn" type="button">Sleep (~10 MB)</button>
        <button id="pw-stop" class="danger" type="button">Stop (Free RAM)</button>
      </div>
      <div class="row" style="margin-top:8px;">
        <span>Auto-Sleep When Empty</span>
        <select id="idle-select" aria-label="Auto-sleep timeout" style="max-width:140px;">
          <option value="0">Off</option>
          <option value="5">5 min</option>
          <option value="10">10 min</option>
          <option value="15">15 min</option>
          <option value="30">30 min</option>
        </select>
      </div>
      <div id="power-msg" class="msg"></div>
    </div>

    <div class="card">
      <h2>Live Telemetry</h2>
      <div class="grid">
        <div class="metric"><div class="label">TPS</div><div id="m-tps" class="val">--</div></div>
        <div class="metric"><div class="label">Temp</div><div id="m-temp" class="val">--</div></div>
        <div class="metric"><div class="label">RAM</div><div id="m-ram" class="val">--</div></div>
        <div class="metric"><div class="label">Profile</div><div id="m-profile" class="val">--</div></div>
        <div class="metric"><div class="label">Governor</div><div id="m-gov" class="val">--</div></div>
        <div class="metric"><div class="label">Culprits</div><div id="m-culprits" class="val">--</div></div>
      </div>
      <div style="margin-top:10px;display:flex;gap:8px;">
        <button id="refresh-btn" class="secondary" type="button">Refresh</button>
        <button id="lock-btn" class="secondary" type="button">Lock</button>
      </div>
    </div>

    <div class="card">
      <h2>Server Controls</h2>
      <div class="row">
        <span>PvP Combat</span>
        <button id="pvp-btn" type="button" data-key="pvp">--</button>
      </div>
      <div class="row">
        <span>Whitelist Only</span>
        <button id="wl-btn" type="button" data-key="white-list">--</button>
      </div>
      <div class="row">
        <span>Difficulty</span>
        <select id="diff-select" aria-label="Difficulty" style="max-width:160px;">
          <option value="peaceful">peaceful</option>
          <option value="easy">easy</option>
          <option value="normal">normal</option>
          <option value="hard">hard</option>
        </select>
      </div>
      <div id="ctrl-msg" class="msg"></div>
    </div>

    <div class="card">
      <h2>Safety Backup</h2>
      <button id="backup-btn" type="button" style="width:100%;">Run Delta Backup Now</button>
      <div id="backup-msg" class="msg"></div>
    </div>
  </div>

<script>
(function () {
  "use strict";
  var sessionPin = "";
  var currentProps = {};
  var pollTimer = null;

  function el(id) { return document.getElementById(id); }

  function setMsg(id, text, kind) {
    var node = el(id);
    node.textContent = text;
    node.className = "msg" + (kind ? " " + kind : "");
  }

  function authHeaders(extra) {
    var h = { "X-PiScale-PIN": sessionPin };
    if (extra) {
      Object.keys(extra).forEach(function (k) { h[k] = extra[k]; });
    }
    return h;
  }

  function stopPolling() {
    if (pollTimer !== null) {
      window.clearInterval(pollTimer);
      pollTimer = null;
    }
  }

  function startPolling() {
    stopPolling();
    pollTimer = window.setInterval(function () {
      if (!sessionPin) { return; }
      fetchStatus().then(renderStatus).catch(function () {});
    }, 5000);
  }

  function renderProcess(p) {
    var proc = p || {};
    var badge = el("power-badge");
    var running = Boolean(proc.running);
    var mode = proc.mode || "idle";
    if (running && mode === "server") {
      badge.textContent = proc.eco_mode ? "ECO RUNNING" : "RUNNING";
      badge.className = "state-pill run";
    } else if (running && mode === "sleep-proxy") {
      badge.textContent = "SLEEPING (~10 MB)";
      badge.className = "state-pill sleep";
    } else {
      badge.textContent = "STOPPED (0 MB)";
      badge.className = "state-pill";
    }
    el("pw-start").disabled = running;
    el("pw-eco").disabled = running;
    el("pw-sleep").disabled = running && mode === "sleep-proxy";
    el("pw-stop").disabled = !running;
    if (proc.idle_hibernate_minutes !== undefined) {
      var val = String(proc.idle_hibernate_minutes);
      var sel = el("idle-select");
      if (sel.querySelector("option[value='" + val + "']")) {
        sel.value = val;
      }
    }
  }

  function renderStatus(data) {
    renderProcess(data.process);
    var t = data.telemetry || {};
    el("m-tps").textContent = t.tps !== undefined && t.tps !== null ? String(t.tps) : "--";
    el("m-temp").textContent = t.temp_c !== undefined && t.temp_c !== null ? String(t.temp_c) + " C" : "--";
    el("m-ram").textContent = t.ram_pct !== undefined && t.ram_pct !== null ? String(t.ram_pct) + "%" : "--";
    el("m-profile").textContent = t.profile ? String(t.profile) : "--";
    el("m-gov").textContent = t.governor ? String(t.governor) : "--";
    el("m-culprits").textContent = t.culprit_count !== undefined && t.culprit_count !== null ? String(t.culprit_count) : "0";

    currentProps = data.properties || {};
    var pvpOn = String(currentProps["pvp"] || "false").toLowerCase() === "true";
    var wlOn = String(currentProps["white-list"] || "false").toLowerCase() === "true";
    el("pvp-btn").textContent = pvpOn ? "ON" : "OFF";
    el("pvp-btn").className = pvpOn ? "" : "secondary";
    el("wl-btn").textContent = wlOn ? "ON" : "OFF";
    el("wl-btn").className = wlOn ? "" : "secondary";
    if (currentProps["difficulty"]) {
      el("diff-select").value = String(currentProps["difficulty"]).toLowerCase();
    }
  }

  function fetchStatus() {
    return fetch("/api/status", { headers: authHeaders() }).then(function (res) {
      if (!res.ok) {
        return res.json().catch(function () { return {}; }).then(function (body) {
          throw new Error(body.error || ("HTTP " + res.status));
        });
      }
      return res.json();
    });
  }

  function powerAction(payload, pendingMsg) {
    setMsg("power-msg", pendingMsg || "Sending...", "");
    return fetch("/api/power", {
      method: "POST",
      headers: authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify(payload)
    }).then(function (res) {
      return res.json().then(function (body) {
        if (!res.ok) { throw new Error(body.error || ("HTTP " + res.status)); }
        return body;
      });
    }).then(function (body) {
      renderProcess(body.process);
      setMsg("power-msg", body.message || "Updated.", "ok");
    }).catch(function (err) {
      setMsg("power-msg", err.message || "Action failed.", "err");
    });
  }

  function unlock() {
    var candidate = el("pin-input").value.trim();
    if (!candidate) {
      setMsg("auth-msg", "Enter your PIN first.", "err");
      return;
    }
    sessionPin = candidate;
    fetchStatus().then(function (data) {
      el("pin-input").value = "";
      el("auth-card").classList.add("hidden");
      el("panel").classList.remove("hidden");
      setMsg("auth-msg", "", "");
      renderStatus(data);
      startPolling();
    }).catch(function (err) {
      sessionPin = "";
      setMsg("auth-msg", err.message || "Unlock failed.", "err");
    });
  }

  function updateProp(key, value) {
    fetch("/api/properties", {
      method: "POST",
      headers: authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({ key: key, value: value })
    }).then(function (res) {
      return res.json().then(function (body) {
        if (!res.ok) { throw new Error(body.error || ("HTTP " + res.status)); }
        return body;
      });
    }).then(function () {
      setMsg("ctrl-msg", "Saved " + key + "=" + value + " (restart to apply).", "ok");
      return fetchStatus().then(renderStatus);
    }).catch(function (err) {
      setMsg("ctrl-msg", err.message || "Update failed.", "err");
    });
  }

  el("unlock-btn").addEventListener("click", unlock);
  el("pin-input").addEventListener("keydown", function (ev) {
    if (ev.key === "Enter") { unlock(); }
  });
  el("pw-start").addEventListener("click", function () {
    powerAction({ action: "start" }, "Starting server...");
  });
  el("pw-eco").addEventListener("click", function () {
    powerAction({ action: "start_eco" }, "Starting in Eco Low-RAM mode...");
  });
  el("pw-sleep").addEventListener("click", function () {
    powerAction({ action: "sleep" }, "Switching to Sleep Proxy (~10 MB)...");
  });
  el("pw-stop").addEventListener("click", function () {
    powerAction({ action: "stop" }, "Stopping server and freeing RAM...");
  });
  el("idle-select").addEventListener("change", function () {
    powerAction(
      { action: "set_idle_hibernate", minutes: Number(el("idle-select").value) },
      "Updating auto-sleep timer..."
    );
  });
  el("refresh-btn").addEventListener("click", function () {
    fetchStatus().then(renderStatus).catch(function (err) {
      setMsg("ctrl-msg", err.message || "Refresh failed.", "err");
    });
  });
  el("lock-btn").addEventListener("click", function () {
    stopPolling();
    sessionPin = "";
    el("panel").classList.add("hidden");
    el("auth-card").classList.remove("hidden");
  });
  el("pvp-btn").addEventListener("click", function () {
    var cur = String(currentProps["pvp"] || "false").toLowerCase() === "true";
    updateProp("pvp", cur ? "false" : "true");
  });
  el("wl-btn").addEventListener("click", function () {
    var cur = String(currentProps["white-list"] || "false").toLowerCase() === "true";
    updateProp("white-list", cur ? "false" : "true");
  });
  el("diff-select").addEventListener("change", function () {
    updateProp("difficulty", el("diff-select").value);
  });
  el("backup-btn").addEventListener("click", function () {
    el("backup-btn").disabled = true;
    setMsg("backup-msg", "Starting backup...", "");
    fetch("/api/backup", {
      method: "POST",
      headers: authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({})
    }).then(function (res) {
      return res.json().then(function (body) {
        if (!res.ok) { throw new Error(body.error || ("HTTP " + res.status)); }
        setMsg("backup-msg", body.message || "Backup finished.", "ok");
      });
    }).catch(function (err) {
      setMsg("backup-msg", err.message || "Backup failed.", "err");
    }).finally(function () {
      el("backup-btn").disabled = false;
    });
  });
})();
</script>
</body>
</html>
"""


def detect_lan_ip() -> str:
    """Detect primary LAN IPv4 without sending any network packets."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("192.0.2.1", 80))
        ip = sock.getsockname()[0]
        if ip and not ip.startswith("127."):
            return str(ip)
    except OSError:
        pass
    finally:
        sock.close()
    try:
        resolved = socket.gethostbyname(socket.gethostname())
        if resolved and not resolved.startswith("127."):
            return str(resolved)
    except OSError:
        pass
    return "127.0.0.1"


def is_loopback_host(host: str) -> bool:
    """Return True if host resolves syntactically to a loopback address."""
    cleaned = host.strip().lower()
    if cleaned == "localhost":
        return True
    try:
        return ipaddress.ip_address(cleaned).is_loopback
    except ValueError:
        return False


def validate_bind_config(host: str, allow_lan: bool, pin: Optional[str]) -> str:
    """Validate bind host/LAN flag/PIN rules; raise ValueError on unsafe configs."""
    if not is_loopback_host(host):
        if not allow_lan:
            raise ValueError(
                f"Refusing non-loopback bind address {host!r} without --allow-lan."
            )
        if not pin or len(pin.strip()) < MIN_PIN_LENGTH:
            raise ValueError(
                f"Refusing non-loopback bind address {host!r}: "
                f"a PIN of at least {MIN_PIN_LENGTH} characters is required "
                "(set --pin or PISCALEMC_ADMIN_PIN)."
            )
    if pin is not None and pin.strip() and len(pin.strip()) < MIN_PIN_LENGTH:
        raise ValueError(f"PIN must be at least {MIN_PIN_LENGTH} characters.")
    if pin and pin.strip():
        return pin.strip()
    return secrets.token_urlsafe(6)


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


def load_or_create_pin_file(pin_file: Path, force_rotate: bool = False) -> str:
    """Load an existing >=6-char PIN from pin_file, or generate and save one safely."""
    if not force_rotate and pin_file.is_file():
        existing = pin_file.read_text(encoding="utf-8", errors="replace").strip()
        if len(existing) >= MIN_PIN_LENGTH:
            return existing
    new_pin = secrets.token_urlsafe(6)
    _atomic_write_text(pin_file, new_pin + "\n")
    try:
        os.chmod(pin_file, 0o600)
    except OSError:
        pass
    return new_pin


def read_properties_map(path: Path) -> Dict[str, str]:
    if not path.is_file():
        return {}
    props: Dict[str, str] = {}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        props[k.strip()] = v.strip()
    return props


def update_single_property(path: Path, key: str, value: str) -> Dict[str, str]:
    if key not in ALLOWED_PROPERTY_KEYS:
        raise ValueError(f"Property {key!r} is not allowed via admin panel.")
    norm_val = value.strip().lower()
    if key in ALLOWED_BOOL_KEYS:
        if norm_val not in ("true", "false"):
            raise ValueError(f"Property {key!r} requires 'true' or 'false'.")
    elif key == "difficulty":
        if norm_val not in ALLOWED_DIFFICULTIES:
            raise ValueError(f"Invalid difficulty {value!r}.")

    lines = path.read_text(encoding="utf-8", errors="replace").splitlines() if path.is_file() else []
    updated = False
    new_lines = []
    for line in lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in line:
            existing_k = line.split("=", 1)[0].strip()
            if existing_k == key:
                new_lines.append(f"{key}={norm_val}")
                updated = True
                continue
        new_lines.append(line)
    if not updated:
        new_lines.append(f"{key}={norm_val}")
    _atomic_write_text(path, "\n".join(new_lines) + "\n")
    return {"key": key, "value": norm_val}


def normalize_telemetry(raw: Dict[str, Any]) -> Dict[str, Any]:
    """Extract safe, UI-ready fields from PiScaleMC telemetry.json."""
    culprits = raw.get("culprits") or raw.get("hot_chunks")
    if isinstance(culprits, list):
        culprit_count = len(culprits)
    elif isinstance(raw.get("culprit_count"), (int, float)):
        culprit_count = int(raw["culprit_count"])
    else:
        culprit_count = 0

    ram_pct = raw.get("ram_pct")
    if ram_pct is None and isinstance(raw.get("memory_used_mb"), (int, float)) and isinstance(raw.get("memory_max_mb"), (int, float)):
        if raw["memory_max_mb"] > 0:
            ram_pct = round(100.0 * float(raw["memory_used_mb"]) / float(raw["memory_max_mb"]), 1)
    if ram_pct is None and isinstance(raw.get("jvm_mb"), dict):
        jvm_used = raw["jvm_mb"].get("used")
        jvm_max = raw["jvm_mb"].get("max") or raw["jvm_mb"].get("total")
        if isinstance(jvm_used, (int, float)) and isinstance(jvm_max, (int, float)) and jvm_max > 0:
            ram_pct = round(100.0 * float(jvm_used) / float(jvm_max), 1)
    if ram_pct is None and isinstance(raw.get("memory_kb"), dict):
        kb_pct = raw["memory_kb"].get("used_percent")
        if isinstance(kb_pct, (int, float)):
            ram_pct = round(float(kb_pct), 1)

    return {
        "tps": raw.get("tps"),
        "temp_c": raw.get("temp_c", raw.get("cpu_temp_c")),
        "ram_pct": ram_pct,
        "profile": raw.get("profile", raw.get("active_profile")),
        "governor": raw.get("governor", raw.get("governor_state")),
        "culprit_count": culprit_count,
    }


class RateLimiter:
    """Bounded per-IP failed-PIN lockout tracker (prevents brute-force & memory leaks)."""

    def __init__(
        self,
        max_attempts: int = MAX_FAILED_ATTEMPTS,
        lockout_seconds: float = LOCKOUT_SECONDS,
        max_tracked_ips: int = MAX_TRACKED_IPS,
    ) -> None:
        self.max_attempts = max_attempts
        self.lockout_seconds = lockout_seconds
        self.max_tracked_ips = max(1, max_tracked_ips)
        self._lock = threading.Lock()
        self._failures: Dict[str, int] = {}
        self._locked_until: Dict[str, float] = {}
        self._last_touch: Dict[str, float] = {}

    def _prune_locked(self, now: float) -> None:
        expired = [
            ip for ip, until in self._locked_until.items()
            if until <= now
        ]
        for ip in expired:
            self._locked_until.pop(ip, None)
            self._failures.pop(ip, None)
            self._last_touch.pop(ip, None)
        while len(self._last_touch) >= self.max_tracked_ips:
            unlocked = [ip for ip in self._last_touch if ip not in self._locked_until]
            candidates = unlocked if unlocked else list(self._last_touch.keys())
            oldest = min(candidates, key=self._last_touch.get)  # type: ignore[arg-type]
            self._last_touch.pop(oldest, None)
            self._failures.pop(oldest, None)
            self._locked_until.pop(oldest, None)

    def retry_after(self, ip: str, now: Optional[float] = None) -> int:
        ts = time.monotonic() if now is None else now
        with self._lock:
            until = self._locked_until.get(ip)
            if until is None:
                return 0
            if until <= ts:
                self._locked_until.pop(ip, None)
                self._failures.pop(ip, None)
                self._last_touch.pop(ip, None)
                return 0
            return max(1, int(until - ts))

    def record_failure(self, ip: str, now: Optional[float] = None) -> int:
        ts = time.monotonic() if now is None else now
        with self._lock:
            if ip not in self._last_touch:
                self._prune_locked(ts)
            self._last_touch[ip] = ts
            count = self._failures.get(ip, 0) + 1
            self._failures[ip] = count
            if count >= self.max_attempts:
                self._locked_until[ip] = ts + self.lockout_seconds
                return max(1, int(self.lockout_seconds))
            return 0

    def record_success(self, ip: str) -> None:
        with self._lock:
            self._failures.pop(ip, None)
            self._locked_until.pop(ip, None)
            self._last_touch.pop(ip, None)

    def __len__(self) -> int:
        with self._lock:
            return len(self._last_touch)


def resolve_delta_manifest_path(server_dir: Path) -> Path:
    """Resolve plugins/PiScaleMC/delta-manifests/<world>.psdm matching config.yml."""
    props = read_properties_map(server_dir / "server.properties")
    level_name = props.get("level-name", "world").strip() or "world"
    safe_world = Path(level_name).name or "world"
    return server_dir / "plugins" / "PiScaleMC" / "delta-manifests" / f"{safe_world}.psdm"


def default_backup_runner(server_dir: Path) -> Tuple[bool, str]:
    """Invoke tools/delta-prune/delta_prune.py without shell=True."""
    script = REPO_ROOT / "tools" / "delta-prune" / "delta_prune.py"
    if not script.is_file():
        return False, "delta_prune.py not found in tools/delta-prune/."
    backup_dir = server_dir / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    ts = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    output_archive = backup_dir / f"delta-{ts}.tar.gz"
    manifest = resolve_delta_manifest_path(server_dir)
    props = read_properties_map(server_dir / "server.properties")
    safe_world = Path(props.get("level-name", "world").strip() or "world").name or "world"
    regions = server_dir / safe_world / "region"
    if not manifest.is_file() or not regions.is_dir():
        return (
            False,
            f"Delta manifest ({manifest.relative_to(server_dir)}) or region directory not found; run a server save/flush first.",
        )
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
    return True, f"Backup created: {output_archive.name}"


class AdminPanelState:
    def __init__(
        self,
        server_dir: Path,
        pin: str,
        telemetry_path: Optional[Path] = None,
        backup_runner: Optional[Callable[[Path], Tuple[bool, str]]] = None,
        rate_limiter: Optional[RateLimiter] = None,
        process_manager: Optional[ProcessManager] = None,
        idle_hibernate_minutes: int = 0,
    ) -> None:
        self.server_dir = server_dir
        self._pin_bytes = pin.encode("utf-8")
        self.telemetry_path = telemetry_path or (server_dir / "plugins" / "PiScaleMC" / "telemetry.json")
        self.properties_path = server_dir / "server.properties"
        self.backup_runner = backup_runner or default_backup_runner
        self.rate_limiter = rate_limiter or RateLimiter()
        self.backup_lock = threading.Lock()
        self.procs = process_manager or ProcessManager(
            server_dir,
            idle_hibernate_minutes=idle_hibernate_minutes,
            telemetry_path=self.telemetry_path,
        )

    def verify_pin(self, candidate: str) -> bool:
        return hmac.compare_digest(candidate.encode("utf-8"), self._pin_bytes)

    def read_status(self) -> Dict[str, Any]:
        telemetry: Dict[str, Any] = {}
        if self.telemetry_path.is_file():
            try:
                loaded = json.loads(self.telemetry_path.read_text(encoding="utf-8", errors="replace"))
                if isinstance(loaded, dict):
                    telemetry = normalize_telemetry(loaded)
            except json.JSONDecodeError:
                telemetry = {}
        else:
            telemetry = normalize_telemetry({})
        props = read_properties_map(self.properties_path)
        filtered = {k: props[k] for k in sorted(ALLOWED_PROPERTY_KEYS) if k in props}
        return {
            "telemetry": telemetry,
            "properties": filtered,
            "process": self.procs.status(),
        }


def _extract_pin_header(headers: Any) -> str:
    pin = headers.get("X-PiScale-PIN")
    if pin:
        return str(pin).strip()
    auth = headers.get("Authorization")
    if auth and str(auth).lower().startswith("bearer "):
        return str(auth)[7:].strip()
    return ""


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


def make_handler(state: AdminPanelState) -> type[BaseHTTPRequestHandler]:
    class AdminRequestHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_security_headers(self) -> None:
            self.send_header("Content-Security-Policy", CSP_HEADER)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Cache-Control", "no-store")

        def _send_json(self, status: int, payload: Dict[str, Any], extra_headers: Optional[Dict[str, str]] = None) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self._send_security_headers()
            if extra_headers:
                for k, v in extra_headers.items():
                    self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _require_auth(self, count_missing: bool = False) -> bool:
            client_ip = str(self.client_address[0])
            retry = state.rate_limiter.retry_after(client_ip)
            if retry > 0:
                if self.command == "POST":
                    self._drain_request_body()
                self._send_json(
                    HTTPStatus.TOO_MANY_REQUESTS,
                    {"error": f"Too many failed attempts. Locked for {retry}s."},
                    extra_headers={"Retry-After": str(retry)},
                )
                return False
            candidate = _extract_pin_header(self.headers)
            if not candidate:
                if self.command == "POST":
                    self._drain_request_body()
                if count_missing:
                    lock_for = state.rate_limiter.record_failure(client_ip)
                    if lock_for > 0:
                        self._send_json(
                            HTTPStatus.TOO_MANY_REQUESTS,
                            {"error": f"Too many failed attempts. Locked for {lock_for}s."},
                            extra_headers={"Retry-After": str(lock_for)},
                        )
                        return False
                self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Invalid or missing PIN."})
                return False
            if not state.verify_pin(candidate):
                if self.command == "POST":
                    self._drain_request_body()
                lock_for = state.rate_limiter.record_failure(client_ip)
                if lock_for > 0:
                    self._send_json(
                        HTTPStatus.TOO_MANY_REQUESTS,
                        {"error": f"Too many failed attempts. Locked for {lock_for}s."},
                        extra_headers={"Retry-After": str(lock_for)},
                    )
                else:
                    self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Invalid or missing PIN."})
                return False
            state.rate_limiter.record_success(client_ip)
            return True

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

        def do_GET(self) -> None:  # noqa: N802
            path = urlparse(self.path).path
            if path == "/":
                body = INDEX_HTML.encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self._send_security_headers()
                self.end_headers()
                self.wfile.write(body)
                return
            if path == "/api/status":
                if not self._require_auth(count_missing=False):
                    return
                self._send_json(HTTPStatus.OK, state.read_status())
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found."})

        def _drain_request_body(self) -> None:
            """Drain bounded POST body so Windows/TCP clients read 403/401 JSON cleanly instead of RST."""
            length_raw = self.headers.get("Content-Length", "0")
            try:
                length = int(length_raw)
            except ValueError:
                return
            if 0 < length <= MAX_REQUEST_BODY_BYTES:
                self.rfile.read(length)

        def do_POST(self) -> None:  # noqa: N802
            path = urlparse(self.path).path
            if not _check_same_origin(self.headers):
                self._drain_request_body()
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "Cross-origin POST rejected."})
                return
            if not self._require_auth(count_missing=True):
                return
            if path == "/api/power":
                body = self._read_json_body()
                if body is None:
                    return
                action = str(body.get("action", "")).strip().lower()
                try:
                    if action == "start":
                        proc = state.procs.start_server(eco_mode=False)
                        msg = "Server started."
                    elif action == "start_eco":
                        proc = state.procs.start_server(eco_mode=True)
                        msg = "Server started in Eco Low-RAM mode."
                    elif action == "stop":
                        proc = state.procs.stop()
                        msg = "Server stopped and RAM freed."
                    elif action == "sleep":
                        cur = state.procs.status()
                        if cur.get("running") and cur.get("mode") == "server":
                            state.procs.stop()
                        port = _read_server_port(state.server_dir)
                        proc = state.procs.start_sleep_proxy(port=port, bedrock_port=19132)
                        msg = "Sleep Proxy active (~10 MB RAM)."
                    elif action == "set_idle_hibernate":
                        raw_min = body.get("minutes")
                        if isinstance(raw_min, bool) or not isinstance(raw_min, int):
                            raise ValueError("minutes must be an integer between 0 and 240.")
                        saved = state.procs.set_idle_hibernate(raw_min)
                        proc = state.procs.status()
                        msg = f"Auto-sleep set to {saved} min." if saved > 0 else "Auto-sleep turned off."
                    else:
                        self._send_json(HTTPStatus.BAD_REQUEST, {"error": f"Unknown power action {action!r}."})
                        return
                except (ValueError, FileNotFoundError, RuntimeError, OSError) as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                self._send_json(HTTPStatus.OK, {"ok": True, "message": msg, "process": proc})
                return
            if path == "/api/command":
                body = self._read_json_body()
                if body is None:
                    return
                try:
                    sent = state.procs.send_command(str(body.get("command", "")))
                except (ValueError, RuntimeError) as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                self._send_json(HTTPStatus.OK, {"ok": True, "sent": sent})
                return
            if path == "/api/properties":
                body = self._read_json_body()
                if body is None:
                    return
                key = str(body.get("key", "")).strip()
                value = str(body.get("value", "")).strip()
                try:
                    updated = update_single_property(state.properties_path, key, value)
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                self._send_json(HTTPStatus.OK, {"updated": updated})
                return
            if path == "/api/backup":
                body = self._read_json_body()
                if body is None:
                    return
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
                self._send_json(HTTPStatus.OK, {"ok": True, "message": message})
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found."})

    return AdminRequestHandler


def create_server(
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    server_dir: Optional[Path] = None,
    pin: Optional[str] = None,
    allow_lan: bool = False,
    telemetry_path: Optional[Path] = None,
    backup_runner: Optional[Callable[[Path], Tuple[bool, str]]] = None,
    process_manager: Optional[ProcessManager] = None,
    idle_hibernate_minutes: int = 0,
) -> Tuple[ThreadingHTTPServer, str, AdminPanelState]:
    resolved_pin = validate_bind_config(host, allow_lan, pin)
    resolved_dir = server_dir or (REPO_ROOT / "local-server")
    state = AdminPanelState(
        server_dir=resolved_dir,
        pin=resolved_pin,
        telemetry_path=telemetry_path,
        backup_runner=backup_runner,
        process_manager=process_manager,
        idle_hibernate_minutes=idle_hibernate_minutes,
    )
    httpd = ThreadingHTTPServer((host, port), make_handler(state))
    return httpd, resolved_pin, state


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="PiScaleMC PIN-Protected Mobile Host Controls (zero dependencies)"
    )
    parser.add_argument("--host", default=DEFAULT_HOST, help=f"Bind address (default: {DEFAULT_HOST})")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"HTTP port (default: {DEFAULT_PORT})")
    parser.add_argument("--server-dir", type=Path, default=None, help="Minecraft server directory")
    parser.add_argument("--telemetry", type=Path, default=None, help="Optional path to telemetry.json")
    parser.add_argument(
        "--pin",
        default=None,
        help="Host control PIN (>= 6 chars; defaults to PISCALEMC_ADMIN_PIN or random loopback PIN)",
    )
    parser.add_argument(
        "--pin-file",
        type=Path,
        default=None,
        help="Load or auto-generate a persistent PIN stored in this file",
    )
    parser.add_argument(
        "--pid-file",
        type=Path,
        default=None,
        help="Write daemon PID to this file while running and remove on clean exit",
    )
    parser.add_argument(
        "--idle-hibernate",
        type=int,
        default=0,
        help="Auto-hibernate server to sleep-proxy after N empty minutes (0=off)",
    )
    parser.add_argument(
        "--allow-lan",
        action="store_true",
        help="Explicitly allow binding to a non-loopback address (requires >= 6-char PIN)",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    # Guard against pythonw.exe on Windows where stdout/stderr are None.
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")
    args = build_parser().parse_args(argv)
    pin = args.pin if args.pin is not None else os.environ.get("PISCALEMC_ADMIN_PIN")
    if not pin and args.pin_file is not None:
        pin = load_or_create_pin_file(args.pin_file)
    try:
        httpd, resolved_pin, state = create_server(
            host=args.host,
            port=args.port,
            server_dir=args.server_dir,
            pin=pin,
            allow_lan=args.allow_lan,
            telemetry_path=args.telemetry,
            idle_hibernate_minutes=args.idle_hibernate,
        )
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    if args.pid_file is not None:
        _atomic_write_text(args.pid_file, f"{os.getpid()}\n")

    actual_host, actual_port = httpd.server_address[0], httpd.server_address[1]
    lan_ip = detect_lan_ip()
    print(f"[PiScaleMC AdminPanel] Listening on http://{actual_host}:{actual_port}/", flush=True)
    if not is_loopback_host(args.host):
        print(f"[PiScaleMC AdminPanel] Phone URL (LAN): http://{lan_ip}:{actual_port}/", flush=True)
        print(
            "[PiScaleMC AdminPanel] WARNING: Serving plaintext HTTP on a non-loopback interface! "
            "Use Tailscale, WireGuard, or an HTTPS reverse proxy when accessing over untrusted networks.",
            flush=True,
        )
    if not pin:
        print(f"[PiScaleMC AdminPanel] Generated session PIN: {resolved_pin}", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n[PiScaleMC AdminPanel] Stopped by user.", flush=True)
    finally:
        state.procs.shutdown(timeout=5.0)
        httpd.server_close()
        if args.pid_file is not None:
            try:
                args.pid_file.unlink(missing_ok=True)
            except OSError:
                pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
