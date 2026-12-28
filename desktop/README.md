# PiScaleMC Desktop App

Zero-dependency standalone desktop utility for PiScaleMC. Runs a local
loopback-only backend (`127.0.0.1`) with strict CSP, per-session CSRF token,
and zero external CDNs or frameworks.

## Launch

- **Windows**: Double-click `Launch-App.vbs` (no console window) or run `pyw -3 desktop/PiScaleMC.pyw`.
- **macOS**: Double-click `Launch-App.command` or run `python3 desktop/PiScaleMC.pyw`.
- **Linux**: Run `python3 desktop/PiScaleMC.pyw`.
- **Headless / Browser Mode**: Run `py -3 desktop/app_server.py --port 8790` (or `python3`) and open `http://127.0.0.1:8790/`.

## Security

- Strictly binds to `127.0.0.1` (refuses non-loopback hosts).
- Per-session CSRF token (`X-PiScale-CSRF`) + `Origin` / `Sec-Fetch-Site` check on all `POST` routes.
- Strict CSP (`script-src 'self'`, `style-src 'self'`, zero `'unsafe-inline'`).
- Zero `shell=True` subprocesses and zero `innerHTML` usage.
