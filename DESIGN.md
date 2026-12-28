# PiScaleMC Desktop App — DESIGN.md

Machine-readable design system and layout specification for **`desktop/ui/`**, following the two-tier token + prose pattern from `VoltAgent/awesome-design-md` (Linear / Raycast dark hardware-utility restraint) and audited against [ANTI_SLOP.md](ANTI_SLOP.md).

Aesthetic target: **quiet, dense, terminal-adjacent hardware utility** — feels like a native macOS/Windows system monitor (Raycast, Linear, Transmit), never a SaaS marketing site.

---

## 1. Design Tokens

```yaml
colors:
  bg:
    canvas: "#0B0C0E"         # App viewport background
    surface: "#121417"        # Fixed sidebar, cards, panels, top bar
    elevated: "#181B20"       # Inputs, hover rows, sticky save bar, buttons
    console: "#08090B"        # Log viewport well (slightly recessed)
  border:
    hairline: "#23272E"       # 1px structural divider & panel border
    strong: "#2F353F"         # Control focus/hover border
  text:
    primary: "#E6E8EC"        # Headings, primary values, active nav
    muted: "#8E95A2"          # Labels, secondary descriptions, inactive nav
    subtle: "#5A6270"         # Timestamps, disabled text, table hints
  status:
    ok: "#22C55E"             # Online / running / verified dot & bars
    ok_bright: "#34D399"      # Active healthy readout text / accents
    ok_bg: "rgba(34, 197, 94, 0.12)"
    warn: "#EAB308"           # Throttled / dirty / pending warning
    warn_bg: "rgba(234, 179, 8, 0.12)"
    error: "#EF4444"          # Offline error / crashed / destructive
    error_bg: "rgba(239, 68, 68, 0.12)"

typography:
  sans: 'ui-sans-serif, system-ui, -apple-system, "Segoe UI", sans-serif'
  mono: 'ui-monospace, "Cascadia Code", "JetBrains Mono", Consolas, monospace'
  numeric: "tabular-nums"     # Mandatory on all metrics, ports, timestamps, logs
  scale:
    page_title: "16px / 22px, weight 600, tracking -0.01em"
    section_title: "12px / 16px, weight 600, uppercase, tracking 0.05em"
    body: "13px / 18px, weight 400"
    control: "13px / 18px, weight 500"
    metric: "20px / 24px, weight 600, mono, tabular-nums"
    badge: "11px / 14px, weight 600, uppercase, tracking 0.04em"
    log: "12px / 18px, weight 400, mono, tabular-nums"

spacing:
  unit: "4px"
  scale: [0, 4, 8, 12, 16, 20, 24, 32]
  sidebar_width: "216px"
  topbar_height: "44px"
  content_padding: "20px 24px"
  content_max_width: "960px"
  row_height_dense: "36px"

radius:
  badge: "4px"
  control: "6px"
  panel: "8px"

elevation:
  shadow: "none"              # Structure comes from 1px hairline borders + tonal steps
  focus_ring: "0 0 0 2px rgba(52, 211, 153, 0.35)"

motion:
  duration_fast: "120ms"
  duration_base: "160ms"
  easing: "ease-out"          # Also linear for progress/status transitions
  bounce: "none"              # Zero springs, zero overshoots, zero floating animations
```

---

## 2. Shell & Layout Rules

1. **Fixed 2-Region Shell:**
   - **Left Sidebar (`216px`, `#121417`, `1px solid #23272E` right border):** Brand mark (simple monochrome SVG square/grid + `PiScaleMC` + version tag), single vertical nav list (`Overview`, `Console`, `Settings`, `Players`, `Hardware`, `Backups`, `Tunnel`, `Guides`), subtle bottom host indicator (`127.0.0.1`).
   - **Top Status Bar (`44px`, `#121417`, `1px solid #23272E` bottom border):** Active view title on the left; compact server status badge (`Running` / `Sleeping` / `Stopped` / `Error`) + primary action buttons (`Start` / `Stop` / `Sleep Proxy`) on the right.
2. **Dense Single-Column Utility Views:**
   - Prefer clean stacked panels (`#121417`, `1px solid #23272E`, `8px` radius) and key-value hairline rows over sprawling multi-column bento cards.
   - Metric strips may use compact inline flex/grid rows (e.g., 4 tight readouts inside one horizontal strip separated by `1px solid #23272E` vertical dividers — *not* 3 equal floating marketing cards).
   - **Max content width:** `960px` aligned left inside the main pane (`padding: 20px 24px`) so dense settings and tables never stretch awkwardly across ultrawide monitors.
3. **Zero Overflow, Zero Clutter:**
   - All views must stay readable cleanly down to `900×600` (default window `1180×760`).
   - Console log well (`#08090B`) fills remaining vertical height with internal scroll and pins a single monospace command input row directly underneath.

---

## 3. Iconography Rules

- **Inline monochrome SVG only** — zero emojis anywhere in HTML, CSS, or JS.
- Exact grid: **`16×16px`**, `viewBox="0 0 16 16"`, `fill="none"`, `stroke="currentColor"`, `stroke-width="1.5"`, `stroke-linecap="round"`, `stroke-linejoin="round"`.
- Inactive nav icons inherit `--text-muted` (`#8E95A2`); active icons inherit `--text-primary` (`#E6E8EC`).
- Status indicators use a clean `6px` or `8px` solid CSS circle (`.dot`) colored with `--status-ok` / `--status-warn` / `--status-error` / `--text-subtle` — never pulsing neon glows.

---

## 4. Component Specifications

### Navigation Item
- Height `32px`, padding `0 10px`, gap `8px`, radius `6px`.
- Default: transparent background, `#8E95A2` text.
- Hover: `#181B20` background, `#E6E8EC` text (`120ms ease-out`).
- Active: `#181B20` background, `#E6E8EC` text, subtle `2px` left emerald indicator (`#22C55E`) or hairline border `#2F353F`.

### Buttons
- Height `30px` (compact `26px` in rows), padding `0 12px`, radius `6px`, `1px solid #23272E`.
- Secondary (default): `#181B20` bg, `#E6E8EC` text; hover border `#2F353F`.
- Primary action (`Start`, `Save Changes`): `#22C55E` bg, `#08110B` dark ink, border transparent; hover `#34D399`.
- Destructive (`Stop`, `Remove`): transparent/elevated bg, `#EF4444` text, `1px solid rgba(239, 68, 68, 0.35)` border; hover `rgba(239, 68, 68, 0.12)`.
- Disabled: `opacity: 0.45`, `cursor: not-allowed`.

### Inputs, Selects & Toggles
- Inputs/selects: `#0B0C0E` or `#181B20` bg, `1px solid #23272E`, radius `6px`, height `30px`, padding `0 10px`, monospace for numeric/path/port/command values.
- Boolean toggles: crisp rectangular/pill switch (`34×18px`), `#23272E` off, `#22C55E` on, `120ms ease-out` thumb slide (no bounce).

### Sticky Save Bar (`Settings`)
- Appears cleanly at the bottom of the Settings view **only when unsaved changes exist** (`dirty === true`).
- `#181B20` bg, `1px solid #2F353F` border, `8px` radius, showing exact count of changed keys + `Discard` / `Save Changes` buttons.

### Status Badges
- Inline `height: 20px`, padding `0 6px`, radius `4px`, `11px` uppercase semibold.
- Paired tinted background (`ok_bg` / `warn_bg` / `error_bg`) + crisp text (`ok_bright` / `warn` / `error`) — no glow shadows.

### Honest Empty / Offline States
- When the server is stopped or `telemetry.json` is absent, render explicit factual text: **`Not running`**, **`No telemetry yet`**, or **`—`** in `#5A6270` / `#8E95A2`.
- Never fabricate TPS, MSPT, player count, CPU temp, or uptime placeholders.

---

## 5. View-by-View Structure

| View | Purpose | Required Visual Elements |
| :--- | :--- | :--- |
| **Overview** | Live server health at a glance | Status strip (`State`, `TPS`, `RAM`, `Players`), compact key-value summary (engine, profile, Java 21, host class, `playit` state), quick actions |
| **Console** | Real stdout/stderr stream & stdin command bar | Recessed `#08090B` monospace log well, auto-scroll toggle, `Clear` view button, single-line command input + `Send` |
| **Settings** | Safe allowlisted `server.properties` editor | Grouped hairline rows (`Gameplay`, `World & Scale`, `Access & Security`), monospace inputs, switches, sticky Save bar when dirty |
| **Players** | Owners/Admins (`ops.json`) & Whitelist (`whitelist.json`) | Add form (`username`, role) + hairline list tables with `Remove` buttons + honest Mojang online-UUID / `/op` reminder |
| **Hardware** | `hardware_protocol.py` v2 probe & RAM plan | `Run Hardware Probe` button, protocol badge (`BALANCED_POWER` / etc.), **inline SVG RAM allocation bar** (OS/off-heap vs JVM heap), measured `physical_cores`, `4K fsync ms`, `cpu_score` |
| **Backups** | Delta manifests & capsule vault | `Run Delta Backup` button (handles `409 Conflict` cleanly), capsule/manifest table with tabular byte sizes & timestamps |
| **Tunnel** | `playit.gg` zero-port-forward setup | Detection status (`Installed` / `Missing`), exact OS install command with `Copy` button, 2-tunnel port table (`TCP 25565`, `UDP 19132`) |
| **Guides** | Concise plain-English operational steps | Compact accordion or stacked hairline reference panels (no marketing walls of text) |

---

## 6. Accessibility & Contrast Checklist

- Primary text (`#E6E8EC`) on canvas (`#0B0C0E`) and surface (`#121417`): **> 14:1** contrast ratio.
- Muted text (`#8E95A2`) on surface (`#121417`): **> 5.5:1** contrast ratio (AA compliant for body text).
- Visible `:focus-visible` ring on every button, link, input, and sidebar nav item.
- All dynamic values escaped cleanly via DOM `textContent` (never `innerHTML`).
- Respect `@media (prefers-reduced-motion: reduce)` by disabling transitions.
