# PiScaleMC Desktop App — ANTI_SLOP.md

Strict **PASS/FAIL** quality gate for **`desktop/`** (`index.html`, `app.css`, `app.js`, `app_server.py`), inspired by the tiered Hard Gate / Purpose-Gate / Delivery Gate approach of `miqdadbadjuber/anti-slop` and `huyhoangnhh98/anti-ai-design`.

Every item under **Hard Gate** is a **mandatory zero-tolerance rule**. A single `FAIL` blocks merging until fixed.

---

## 1. Hard Gate (Mandatory Zero-Tolerance Bans)

| Rule ID | Ban | Verification Check |
| :--- | :--- | :--- |
| **AS-01** | **NO emoji icons** anywhere in `desktop/ui/` (HTML, CSS, JS strings) | Regex scan for Unicode emoji ranges returns `0` matches. Use 16×16 `1.5px`-stroke monochrome inline SVGs instead. |
| **AS-02** | **NO purple, indigo, or blue neon gradients** or decorative gradient blobs/glows | Zero `linear-gradient` / `radial-gradient` backgrounds with purple/indigo/cyan/blue accents; zero `box-shadow` glow halos. |
| **AS-03** | **NO `backdrop-filter` glassmorphism** | Zero `backdrop-filter` or `-webkit-backdrop-filter` rules in `desktop/ui/app.css`. Use opaque tonal steps (`#0B0C0E` → `#121417` → `#181B20`) with `1px solid #23272E` borders. |
| **AS-04** | **NO symmetric 3-column feature grids** or marketing "bento" layouts | No generic 3-equal-card marketing rows. Use dense single-column hairline utility panels and tight key-value rows. |
| **AS-05** | **NO marketing copy, hero banners, or buzzwords** | Ban words/phrases like *"Supercharge"*, *"Next-gen"*, *"Blazing fast"*, *"Effortless"*, *"Seamless"*, *"Revolutionary"*, *"Unlock"*, *"Empower"*, *"Welcome back!"*, or giant centered hero headlines. Write plain operational labels (`Start Server`, `Not running`, `4K fsync latency`). |
| **AS-06** | **NO external CDNs or webfont imports** | Zero `<script src="http...">`, zero `<link href="http...">`, zero `@import url(...)`, zero `Inter` / `Roboto` / Google Fonts network imports. System fonts only (`DESIGN.md` §1). |
| **AS-07** | **NO `innerHTML` / `outerHTML` / `document.write`** with dynamic or untrusted data | Prefer **zero** `innerHTML` occurrences across `desktop/ui/app.js`; build DOM nodes exclusively with `document.createElement`, `textContent`, and explicit attributes. |
| **AS-08** | **NO fake placeholder stats or fabricated telemetry** | When offline or missing `telemetry.json`, render explicit **`Not running`**, **`No telemetry yet`**, or **`—`**. Never render fake TPS (`20.0`), fake RAM (`4.2 GB`), or hardcoded dummy player names. |
| **AS-09** | **NO inline JavaScript or `unsafe-inline` script CSP** | Zero `<script>` inline blocks and zero `onclick=`/`onchange=` attributes in `index.html`. Serve `app.js` with `Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self'; ...`. |
| **AS-10** | **NO `shell=True` subprocesses or unauthenticated mutations** | Zero `shell=True` in `desktop/app_server.py`. Every state-changing `POST` requires the session CSRF token **and** strict `Origin` / `Sec-Fetch-Site` validation. |

---

## 2. Purpose-Gate Rules (Justify Before Using)

| Rule ID | Pattern | Required Justification |
| :--- | :--- | :--- |
| **PG-01** | **Charts / SVG Bars** | Allowed **only** when backed by real measured/configured numbers (e.g., the Hardware view's SVG RAM allocation bar showing actual OS/off-heap vs JVM heap GB). No decorative sparklines filled with random math. |
| **PG-02** | **Status Badges** | Reserve `4px`-radius uppercase badges strictly for real state (`Running`, `Stopped`, `Sleeping`, `Installed`, `Missing`, `Dirty`). Never decorate static labels with colorful pills. |
| **PG-03** | **Motion / Transitions** | Strictly `120–160ms` `linear` or `ease-out` on hover, focus, and toggle thumb. Zero bounce, zero pulsing dots, zero page-load fade-ins. |
| **PG-04** | **Warning Banners** | Only show for real operational risk (e.g., `Java 21 not found`, `Backup already running`, `online-mode UUID /op reminder`). Never show dismissible fake tips. |

---

## 3. Quality Locks

- **QL-01 Tabular Numerals:** Every metric, byte size, port number, latency reading, and timestamp uses `font-variant-numeric: tabular-nums`.
- **QL-02 Exact Palette Discipline:** All colors originate from `DESIGN.md` tokens (`#0B0C0E`, `#121417`, `#181B20`, `#23272E`, `#E6E8EC`, `#8E95A2`, `#5A6270`, `#22C55E`/`#34D399`, `#EAB308`, `#EF4444`).
- **QL-03 Keyboard & Focus Hygiene:** Visible `:focus-visible` outlines, logical tab order, Enter submits Console command input.
- **QL-04 Windows `WinError 10054` Safety:** Error responses (`401`/`403`/`409`) drain bounded request bodies on `POST` before replying.
- **QL-05 Honest Offline Fallback:** All network/process failures surface concise, plain-English error messages with zero raw stacktraces exposed to the UI.

---

## 4. Delivery Gate Report Template (For `@bad-bot` & `@verifier`)

```text
ANTI_SLOP Delivery Gate — desktop/
- AS-01 Zero emojis:                PASS | FAIL (<evidence>)
- AS-02 No purple/neon gradients:   PASS | FAIL (<evidence>)
- AS-03 No backdrop-filter glass:   PASS | FAIL (<evidence>)
- AS-04 No 3-col marketing grids:   PASS | FAIL (<evidence>)
- AS-05 No marketing/buzzword copy: PASS | FAIL (<evidence>)
- AS-06 Zero external CDNs/fonts:   PASS | FAIL (<evidence>)
- AS-07 Zero innerHTML/DOM sinks:   PASS | FAIL (<evidence>)
- AS-08 No fake placeholder stats:  PASS | FAIL (<evidence>)
- AS-09 Strict CSP (no unsafe-inl): PASS | FAIL (<evidence>)
- AS-10 CSRF + Origin + no shell=T: PASS | FAIL (<evidence>)
- QL-01..05 Quality locks:          PASS | FAIL (<evidence>)
```
