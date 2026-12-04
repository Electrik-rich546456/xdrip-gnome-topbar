# xDrip+ Top Bar / xDrip+ Tray: Functional Specification

This document describes **everything the software does** as of GNOME **v21** and Windows **1.2.12**:
its parts, behaviour, settings, files, limits and the rules that protect users' data across
updates. The requirements are in the [PRD](PRD.md), the reasons behind the design in the
[design brief](DESIGN_BRIEF.md), how it is built in the
[technical specification](TECHNICAL_SPECIFICATION.md), the on-the-wire details in
[PROTOCOL.md](PROTOCOL.md), and the release history in [CHANGELOG.md](../CHANGELOG.md).

---

## 1. Overview

| | Ubuntu / GNOME | Windows |
|---|---|---|
| Product name | **xDrip+ Top Bar** | **xDrip+ Tray** |
| Branch | `main` | `windows` |
| Delivered as | GNOME Shell extension (zip / `install.sh`) | Single `xDripTray.exe` (PyInstaller) |
| Shows the reading in | the GNOME top bar | the system tray icon and a floating widget |
| History graph | dropdown under the top-bar item, or a separate window | a graph window |
| Collector | `collector/xdrip_gnome_collector.py`, a separate process started by the extension | the same module, run inside the app |
| Settings | GSettings + GTK4/Adwaita settings window | `settings.json` + a tkinter settings window |
| Secrets | GNOME keyring (libsecret) | Windows Credential Manager |

Both versions share the collector, the data formats and the graph rules. They differ only in the
desktop parts.

**Platforms:** GNOME Shell 46 (Ubuntu 24.04), Python 3. Windows 10/11, x64.

**Licence:** see `LICENSE`.

---

## 2. Parts

### 2.1 Collector (`collector/xdrip_gnome_collector.py`)
- Follows **one** data source, chosen in the settings:
  - **xDrip+ Cloud Sync** (default): a long-lived TCP connection to the xDrip+ sync server, as a
    follower of the user's sync group.
  - **Nightscout**: polls a Nightscout site over HTTPS.
- Writes `latest.json` and `history.json` (rolling 48 h) into the data folder, atomically.
- Optionally appends every item to the monthly **archive** (`--archive`).
- Optionally asks the phone for missed readings (`--backfill`, active mode only).
- Takes a lock on the data folder so only one collector runs. A newer collector takes over from
  an older one.
- Exits when its parent (the extension) goes away, unless `--no-parent-watch` is given.
- Command-line options: `--source`, `--ns-url`, `--key-stdin`, `--active`, `--name`, `--backfill`,
  `--archive`, `--no-parent-watch`, `--selftest`.
- The sync key or Nightscout secret is read from **stdin** (`--key-stdin`). It is never passed as an
  argument, written to a file or logged.

### 2.2 GNOME extension (`extension.js`, `common.js`, `prefs.js`, `secret.js`, `historywindow.js`)
- UUID `xdrip-topbar@local`, session modes `user` and `unlock-dialog`.
- Starts the collector when enabled, restarts it if it stops (about 30 s later) or when a setting
  it depends on changes, and stops it when disabled.
- Reads `latest.json` when it changes and also every 20 s as a fallback.
- `historywindow.js` is the separate history window (`gjs -m`), a GTK4 window.

### 2.3 Windows app (`windows/xdrip_tray.py`, `windows/graph.py`)
- Tray icon showing the value, a floating always-on-top widget, the graph window and the settings window.
- `graph.py` is the Pillow version of the graph. It follows the same rules as `common.js`.
- `--selftest` and `--screenshots` (demo data) modes.

### 2.4 Import tool (`collector/xdrip_db_import.py`)
- Reads an xDrip+ **Export Database** `.zip` (or the `.sqlite` in it) **read-only**.
- Adds missing readings, insulin/carbs treatments and valid finger-sticks to the archive.
- Then restarts the running GNOME collector. On Windows it asks the user to restart the app.
- Options: `--data-dir`, `--since YYYY-MM-DD`, `--dry-run`, `--no-restart`, `--selftest`.

---

## 3. Behaviour

### 3.1 Top-bar item / tray icon / widget
- Shows **value, trend arrow and minutes since the reading**, e.g. `6.4 → 3m` (mmol/L) or
  `115 → 3m` (mg/dL).
- Colours: the value and the arrow each have low / in-range / high colours. The arrow can follow
  the value colours.
- **Stale**: once the reading is older than *stale minutes* (default 15), it is shown in the stale
  colour.
- Position in the GNOME top bar: left, left of the clock (default), right of the clock, or right.
- Trend arrows: ⇈ ↑ ↗ → ↘ ↓ ⇊ (xDrip+'s seven slope ordinals). If the slope is hidden, no arrow is shown.
- **No notifications, alarms or sounds**, ever.

### 3.2 History graph
- Styled like the xDrip+ main screen, dark background:
  - target band shaded between the low and high limits
  - line coloured by range (red low / green in range / orange high), or one colour
  - optional dot for each reading
  - insulin as a blue ▼ with its units
  - carbs as an orange ● with grams
  - finger-sticks as red dots
- **Header:** latest value, arrow and change on the left. **Status dot** in the centre. Time span
  and units on the right (e.g. `48 h · mmol/L`, or `6 h to Tue 2 Sep 3:40 PM` when scrolled back).
- **Status dot:** green = connected, amber = connecting or starting, red = a problem.
  Clicking it shows the full status text (source, passive or "active as <name>", last message time).
- **Times** use a 12-hour clock:
  - today: `3:42 PM`
  - this week: `Sun 3:42 PM`
  - older: `Tue 2 Sep 3:42 PM`
- **Y axis:** 0–15 mmol/L (0–270 mg/dL), growing in steps when higher readings are on screen.
- **Gaps:** where readings are more than *gap minutes* apart (default 15), the line breaks.
  With **Fill gaps** on, a straight line in the gap colour (default purple `#b05cff`) bridges
  each gap.
  - Clicking anywhere on it shows the time at that spot and an **estimated** value, clearly marked
    "≈ … estimated, no reading". It also shows the gap length and the real readings at each end.
  - Nothing is ever presented as a measured reading inside a gap.
- **Click** any reading, treatment, finger-stick, gap line or the status dot to see its details.
  These appear either in a small popup next to it, or on their own line under the graph (a setting).
  A long text wraps and never widens the window.
- **Zoom and move:**
  - **Wheel up:** zoom in around the pointer, down to 1 h.
  - **Wheel down:** zoom out to the **widest view** (default 48 h, a setting from 6 to 336 h).
  - **Wheel down when already zoomed right out:** move back in time, about 15 % of the view per
    step, through the archive.
  - **Drag:** move through time.
  - **Shift + wheel:** step back or forward.
  - **Middle click:** back to the latest view.
  - The zoom level is remembered. A view that ends at "now" follows new readings.
- **Older history:** when the view reaches before the last 48 h, the archive months it covers
  load in the background and are merged with the live data (the live data wins). Months load only
  when they are needed.
- **Size:** the dropdown can be resized with a grip, and the window by its edges. Both sizes are
  remembered.

### 3.3 Collector modes
| Mode | Sends | Visible in xDrip+ |
|---|---|---|
| **Passive** (default) | nothing | no |
| **Active** | once an hour: a battery/status request (`sbr`) and a roll call (`rlcl`) | yes, under the roll-call name (default `gnome_info_collector`) |
| **Active + Fetch missed readings** | also a backfill request (`bfr`) after a (re)connect when the newest reading is over 6 min old, or when it is over 11 min old (at most every 10 min) | yes |

### 3.4 Data kept
- **Rolling 48 h** in `history.json`: readings, treatments and finger-sticks. This feeds the top bar
  and the graph.
- **Archive**, when *Keep every reading* is on: everything, monthly, appended and never pruned.
  - Turning it on also archives what is in the 48 h at that moment.
  - The collector fills gaps in its 48 h from the archive when it starts.
- **Treatment edits** replace the earlier version. **Deletions** remove the treatment from the 48 h
  and are recorded in the archive as `treatment-deleted`.

### 3.5 Nightscout source
- New readings are checked every 60 s. Treatments and finger-sticks are checked every 300 s.
- Authentication is a token (query parameter), falling back to the API secret (SHA-1 in the
  `api-secret` header). Both are kept in the keyring / Credential Manager.

---

## 4. Settings

### 4.1 GNOME (GSettings schema `org.gnome.shell.extensions.xdrip-topbar`, path `/org/gnome/shell/extensions/xdrip-topbar/`)

**Collector**
| Key | Type | Default | Meaning |
|---|---|---|---|
| `data-source` | s | `'xdrip-cloud'` | `xdrip-cloud` or `nightscout` |
| `nightscout-url` | s | `''` | Nightscout address (the secret is kept in the keyring) |
| `data-dir` | s | `''` | data folder (empty = `~/.local/share/xdrip-topbar`) |
| `active` | b | false | join the group visibly |
| `rollcall-name` | s | `'gnome_info_collector'` | name in xDrip+'s list when active |
| `request-backfill` | b | false | active only: fetch missed readings from the phone |
| `keep-all-history` | b | false | keep every item in monthly archive files |
| `python` | s | `'python3'` | interpreter for the collector |
| `key-stamp` | i | 0 | bumped when the sync key changes (restarts the collector) |

**Top bar**
| Key | Type | Default | Meaning |
|---|---|---|---|
| `panel-position` | s | `'clock-left'` | `left`, `clock-left`, `clock-right`, `right` |
| `units` | s | `'mmol'` | `mmol` or `mgdl` (limits are always stored in mmol/L) |
| `low-mmol` / `high-mmol` | d | 5.0 / 10.0 | range limits |
| `value-color-low/in/high` | s | `#ff5c5c` / `#7ddc7d` / `#ffb84d` | value colours |
| `arrow-color-low/in/high` | s | same | arrow colours |
| `arrow-same-as-value` | b | true | arrow uses the value colours |
| `stale-minutes` | i | 15 (5–120) | minutes until the data counts as stale |
| `stale-color` | s | `#8a8a8a` | stale colour |

**History / graph**
| Key | Type | Default | Meaning |
|---|---|---|---|
| `history-mode` | s | `'dropdown'` | `dropdown` or `window` |
| `graph-show-line` / `graph-smooth` | b | true / true | line and smoothing |
| `graph-line-width` | d | 2.0 | line width |
| `graph-line-color-mode` / `graph-line-color` | s | `'range'` / `#e0e0e0` | colour by range or one colour |
| `graph-show-dots` | b | false | a dot for each reading |
| `graph-gap-minutes` | i | 15 (6–120) | gap threshold |
| `graph-fill-gaps` / `graph-gap-color` | b / s | false / `#b05cff` | bridge gaps |
| `graph-event-info` | s | `'popup'` | `popup` or `status` (line under the graph) |
| `graph-max-hours` | i | 48 (6–336) | widest view |
| `graph-hours` | d | 48 (1–336) | current zoom (remembered) |
| `dropdown-width/height` | i | 560 / 260 | dropdown size |
| `window-width/height` | i | 720 / 320 | window size |

### 4.2 Windows (`%APPDATA%\xdrip-topbar\settings.json`)
The same settings with `snake_case` names (`data_source`, `low_mmol`, `graph_max_hours`,
`keep_all_history`, `request_backfill`, …).

Windows only: `show_tray`, `show_widget`, `widget_x/y`, `widget_font_size`, `widget_opacity`,
`graph_geometry`, `start_with_windows`.

### 4.3 Secrets
| | GNOME (libsecret) | Windows (Credential Manager) |
|---|---|---|
| Sync key | attribute `purpose = xdrip-sync-key` | service `xdrip-topbar`, user `sync-key` |
| Nightscout secret | attribute `purpose = nightscout-secret` | service `xdrip-topbar`, user `nightscout-secret` |

The sync key can be pasted, or read from a screenshot or photo of xDrip+'s settings QR code
(zbarimg on GNOME, zxing-cpp on Windows).

---

## 5. Files

Data folder: `~/.local/share/xdrip-topbar` (GNOME) / `%LOCALAPPDATA%\xdrip-topbar` (Windows).
It sits in the user's home folder; the `archive` subfolder is created owner-only (0700).

| File | Written by | Contents |
|---|---|---|
| `latest.json` | collector, atomically | `{version: 1, updated_ms, status: {connected, source, active, name, started_ms, last_message_ms, pid, problem}, reading, previous}` |
| `history.json` | collector, atomically | `{version: 1, updated_ms, keep_hours: 48, readings: [...], treatments: [...], bloodtests: [...]}` |
| `archive/YYYY-MM.jsonl` | collector (`--archive`), import tool | one JSON object per line, append-only (below) |
| `collector.log` | collector | output of the current run (no secrets) |
| `.collector_token` | collector | random device token for the sync server |
| `.collector.lock` | collector | single-instance lock |

**Item formats:**
- Reading `{t, mgdl, mmol, slope, trend}`. `t` is epoch ms, `slope` is mg/dL per minute, and
  `trend` is one of `DoubleUp … DoubleDown`, `NONE`.
- Treatment `{id, t, insulin, carbs, insulin_detail, notes}`.
- Finger-stick `{t, mgdl, mmol}`.

**Archive lines:** `{"type": "reading" | "bloodtest" | "treatment" | "treatment-deleted", ...}`.
- Later lines win (edits).
- Readers skip lines that are not valid JSON (for example one cut short by a power cut).
- Writers add a newline first if the file does not end with one.

**Compatibility rule:** `latest.json` and `history.json` stay readable by older and newer versions.
Fields are only ever added, and `version` stays `1` unless a migration is written.

---

## 6. Releases and updates
- **GNOME:** `metadata.json` `version` increases with each release. The GitHub Actions workflow
  `gnome-release.yml` publishes `gnome-v<version>` with `xdrip-topbar-gnome.zip` (never marked
  "latest").
- **Windows:** `VERSION` in `windows/xdrip_tray.py` increases with each release. `windows.yml`
  builds, self-tests and attests the build, can sign it with SignPath when configured, and
  publishes `windows-v<VERSION>` with `xDripTray.exe`.
- An existing release is never replaced (that would reset its download count).
- Updating keeps every setting, the keyring entries and the data folder:
  - Settings keys are only ever added. They are never renamed, retyped, removed or narrowed.
  - `install.sh` backs up settings with dconf, stops the old collector, installs, compiles the
    schemas and runs both self-tests.

## 7. Tests
- `python3 collector/xdrip_gnome_collector.py --selftest`. This covers:
  - protocol encode/decode
  - what the phone makes of every message we send
  - the store and pruning
  - the archive (including power-cut safety)
  - backfill against a fake server
  - Nightscout against a fake site
  - locking
- `python3 collector/xdrip_db_import.py --selftest`: an export → archive → graph round trip.
- `glib-compile-schemas --strict --dry-run schemas`.
- `xDripTray.exe --selftest` (run by the Windows workflow).

## 8. Limits
- Backfill covers at most the last **24 h / 300 readings**. That limit is set by the phone.
  Use the import tool for anything older.
- The graph's widest single view is 336 h. Older history is reached by moving back.
- Deleting a treatment on the phone can only be seen while that treatment is in the 48 h window.
- This is a **display** of data the user already has. It is not a medical device and must not be
  used for treatment decisions.
