# `play.example.com` Drop-In Status Widget

Zero-dependency, single-file HTML status widget for any static site (Netlify, GitHub Pages, Cloudflare Pages). No external JS libraries, fonts, or CDNs required.

## Features
- Fetches live read-only status from `https://api.mcsrvstat.us/3/play.example.com`
- Graceful **Offline / Starting Soon** state when the server isn't live yet
- Displays Online/Offline badge, player count, online player pills (capped at 24 + overflow), clean MOTD, and version
- One-click **Copy Java (`play.example.com`)** and **Copy Bedrock (`play.example.com:19132`)** buttons with clipboard fallback
- Safe DOM rendering (`textContent` only — no `innerHTML` injection risk)
- 60-second auto-refresh (pauses while tab is hidden) + manual Refresh button

## Deploy on Netlify / Static Hosting

### Option A: Embed as a Sub-Page (`/status/`)
Copy `web/status-widget/index.html` into your static site repo at:
```text
status/index.html
```
Update `SERVER_HOST` and `BEDROCK_ADDR` near the top of the `<script>` tag in `index.html`, then push to GitHub — it goes live at `https://example.com/status/`.

### Option B: Embed via `<iframe>`
Host `status/index.html` and embed it anywhere on your homepage:
```html
<iframe
  src="/status/"
  title="play.example.com status"
  style="width:100%;max-width:480px;height:360px;border:0;border-radius:16px;"
  loading="lazy"
></iframe>
```

## Notes
- `api.mcsrvstat.us` caches status responses briefly (typically a few minutes) to avoid hammering your server.
- To change the hostname, edit `SERVER_HOST` and `BEDROCK_ADDR` near the top of the `<script>` tag in `index.html`.
