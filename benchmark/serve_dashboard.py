#!/usr/bin/env python3
"""Zero-dependency localhost HTTP server for the offline PiScaleMC dashboard.

Serves:
  GET /                -> benchmark/dashboard.html
  GET /api/telemetry   -> latest snapshot from --telemetry (JSON object, empty {} if missing)
  GET /api/benchmarks  -> sorted JSON list of benchmark results from --results-dir
  GET /api/health      -> {"status": "ok"}

Bound strictly to 127.0.0.1 by default.
"""

from __future__ import annotations

import argparse
import functools
import hashlib
import json
import signal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

BENCH_DIR = Path(__file__).resolve().parent
DEFAULT_DASHBOARD = BENCH_DIR / "dashboard.html"

PROFILE_ORDER = ("stock", "vanilla-faithful", "extreme")
SCENARIO_ORDER = ("idle", "10_players_smp", "30_players_explore", "50_players_peak")


def _sort_key(item: Dict[str, Any]) -> tuple[int, int]:
    scen = str(item.get("scenario", ""))
    prof = str(item.get("profile", ""))
    s_idx = SCENARIO_ORDER.index(scen) if scen in SCENARIO_ORDER else len(SCENARIO_ORDER)
    p_idx = PROFILE_ORDER.index(prof) if prof in PROFILE_ORDER else len(PROFILE_ORDER)
    return (s_idx, p_idx)


def load_latest_telemetry(telemetry_path: Optional[Path]) -> Dict[str, Any]:
    """Load the latest telemetry JSON object (supports single object, array, or JSONL)."""
    if telemetry_path is None or not telemetry_path.is_file():
        return {}
    text = telemetry_path.read_text(encoding="utf-8", errors="replace").strip()
    if not text:
        return {}
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            if isinstance(parsed.get("samples"), list) and parsed["samples"]:
                last = parsed["samples"][-1]
                return last if isinstance(last, dict) else {}
            return parsed
        if isinstance(parsed, list) and parsed:
            last = parsed[-1]
            return last if isinstance(last, dict) else {}
    except json.JSONDecodeError:
        # JSONL fallback: return last valid line
        for line in reversed(text.splitlines()):
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
                if isinstance(obj, dict):
                    return obj
            except json.JSONDecodeError:
                continue
    return {}


def load_benchmark_summaries(results_dir: Optional[Path]) -> List[Dict[str, Any]]:
    """Load benchmark result summaries (omitting bulky sample arrays for UI speed)."""
    if results_dir is None or not results_dir.is_dir():
        return []
    out: List[Dict[str, Any]] = []
    for path in sorted(results_dir.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(data, dict) and "profile" in data and "scenario" in data and "summary" in data:
            out.append(
                {
                    "profile": data["profile"],
                    "scenario": data["scenario"],
                    "mode": data.get("mode", "unknown"),
                    "summary": data["summary"],
                    "file": path.name,
                }
            )
    out.sort(key=_sort_key)
    return out


class DashboardHandler(BaseHTTPRequestHandler):
    """HTTP handler serving the offline PiScaleMC dashboard and JSON APIs."""

    def __init__(
        self,
        *args: Any,
        dashboard_html: Path = DEFAULT_DASHBOARD,
        telemetry_path: Optional[Path] = None,
        results_dir: Optional[Path] = None,
        **kwargs: Any,
    ) -> None:
        self._dashboard_html = dashboard_html
        self._telemetry_path = telemetry_path
        self._results_dir = results_dir
        super().__init__(*args, **kwargs)

    def _send_json(self, payload: Any, status: int = 200) -> None:
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        etag = f'"{hashlib.blake2b(body, digest_size=8).hexdigest()}"'
        if status == 200 and self.headers.get("If-None-Match") == etag:
            self.send_response(304)
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            return
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("ETag", etag)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_html(self, path: Path) -> None:
        if not path.is_file():
            self._send_json({"error": "dashboard.html not found"}, status=404)
            return
        body = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        route = self.path.split("?", 1)[0]
        if route in ("/", "/index.html", "/dashboard.html"):
            self._send_html(self._dashboard_html)
        elif route == "/api/telemetry":
            self._send_json(load_latest_telemetry(self._telemetry_path))
        elif route == "/api/benchmarks":
            self._send_json(load_benchmark_summaries(self._results_dir))
        elif route == "/api/health":
            self._send_json({"status": "ok"})
        else:
            self._send_json({"error": "not found"}, status=404)

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        # Keep console output quiet during unit tests / normal polling
        return


def create_server(
    host: str = "127.0.0.1",
    port: int = 8765,
    telemetry_path: Optional[Path] = None,
    results_dir: Optional[Path] = None,
    dashboard_html: Path = DEFAULT_DASHBOARD,
) -> ThreadingHTTPServer:
    """Create a ThreadingHTTPServer wired to the given telemetry & results paths."""
    handler = functools.partial(
        DashboardHandler,
        dashboard_html=dashboard_html,
        telemetry_path=telemetry_path,
        results_dir=results_dir,
    )
    return ThreadingHTTPServer((host, port), handler)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Serve the offline PiScaleMC benchmark dashboard.")
    p.add_argument("--host", default="127.0.0.1", help="Bind address (default: 127.0.0.1)")
    p.add_argument("--port", type=int, default=8765, help="Port to listen on (default: 8765)")
    p.add_argument("--telemetry", type=Path, default=None, help="Path to PiScaleMC telemetry.json / JSONL")
    p.add_argument("--results-dir", type=Path, default=BENCH_DIR / "results", help="Directory containing benchmark JSONs")
    p.add_argument("--dashboard", type=Path, default=DEFAULT_DASHBOARD, help="Path to dashboard.html")
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    server = create_server(
        host=args.host,
        port=args.port,
        telemetry_path=args.telemetry,
        results_dir=args.results_dir,
        dashboard_html=args.dashboard,
    )
    bound_host, bound_port = server.server_address[:2]
    print(f"PiScaleMC dashboard running at http://{bound_host}:{bound_port}/ (Ctrl+C to stop)")

    def _handle_sigint(_signum: int, _frame: Any) -> None:
        raise KeyboardInterrupt

    prev_handler = signal.signal(signal.SIGINT, _handle_sigint)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down dashboard server.")
    finally:
        signal.signal(signal.SIGINT, prev_handler)
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
