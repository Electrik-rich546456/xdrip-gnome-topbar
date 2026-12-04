# Technical Specification: xDrip+ Top Bar / xDrip+ Tray

How the software is built: architecture, processes and threads, data flow, algorithms, storage,
security, build and testing. **What** it does is in the
[functional specification](SPECIFICATION.md), **why** is in the [PRD](PRD.md) and
[design brief](DESIGN_BRIEF.md), and the xDrip+ wire protocol is in [PROTOCOL.md](PROTOCOL.md).

State as of GNOME v21 / Windows 1.2.12. About 6,500 lines in total.

---

## 1. Architecture

```
                         xDrip+ phone (master)                   Nightscout site
                                 │ Cloud Sync (TCP 25935)               │ HTTPS REST v1
                                 ▼                                      ▼
            ┌──────────────── collector/xdrip_gnome_collector.py ────────────────┐
            │ Follower / NightscoutFollower ─▶ Store ─▶ latest.json, history.json │
            │                                   └──▶ Archive ─▶ archive/YYYY-MM.jsonl
            └──────────────────────────────────────────────────────────────────────┘
                 ▲ key on stdin                 │ files in the data folder
 GNOME:  extension.js (GNOME Shell process) ◀───┘──▶ historywindow.js (gjs process)
 Windows: xdrip_tray.py (one process: collector thread + tkinter + pystray)
 Import:  xdrip_db_import.py ─▶ archive/ ─▶ restarts the collector
```

**Design rule:** the collector is the only writer of `latest.json` and `history.json`. The UIs
only read files (GNOME) or snapshots under a lock (Windows). The archive is append-only, with two
writers: the collector and the import tool.

## 2. Repository layout
| Path | Role |
|---|---|
| `metadata.json`, `schemas/*.gschema.xml` | GNOME extension metadata and settings schema |
| `extension.js` | top-bar indicator, dropdown graph, collector process management |
| `common.js` | shared GNOME code: settings → options, graph drawing, view maths, hit testing, formatting, archive cache, status |
| `prefs.js` | settings window (GTK4 / libadwaita) |
| `secret.js` | libsecret access (sync key, Nightscout secret) |
| `historywindow.js` | stand-alone history window (`gjs -m`) |
| `install.sh` | installer: backs up settings, stops the old collector, copies files, compiles schemas, runs self-tests |
| `collector/xdrip_gnome_collector.py` | collector (Cloud Sync, Nightscout, store, archive, backfill, self-test) |
| `collector/xdrip_db_import.py` | xDrip+ database export → archive |
| `windows/xdrip_tray.py` | Windows app (tray, widget, graph window, settings, archive cache, demo/screenshots) |
| `windows/graph.py` | Pillow port of the graph |
| `.github/workflows/` | `windows.yml` (build/sign/attest/release), `windows-screenshots.yml`, `gnome-release.yml` |
| `docs/`, `CHANGELOG.md`, `CLAUDE.md` | documentation and change rules |

## 3. Collector

### 3.1 Process model and threads
- **One process per data folder,** enforced by `take_lock()`:
  - Linux: `fcntl.flock`; Windows: `msvcrt.locking` on `.collector.lock`, which holds the pid.
  - With takeover, an older holder is sent SIGTERM and replaced. (After GNOME Shell restarts with
    Alt+F2 r, the old collector keeps the same parent pid.)
- **Threads:**
  - **main:** waits on the follower.
  - **follower:** the socket loop, or Nightscout polling.
  - **parent watch:** every 5 s it checks `getppid()` and exits if the shell has gone (safe,
    because all writes are atomic).
  - **backfill fetch:** short-lived, one per `bfb`.
- Shared state (`Store`) is guarded by a lock. Events from the follower go through
  `on_event → store.handle()` under that lock.

### 3.2 Cloud Sync follower (`Follower`)
- `LineSocket`: line-based reading with exact-length binary reads.
- **Handshake:** versions, token, topic → `OK`.
- **Loop:**
  - `readline` with a 120 s timeout; on a timeout, send `P` (ping)
  - give up after 600 s of total silence
  - answer `O` (pong) with `K` (heartbeat)
  - acknowledge every `M` with `N`
- **Reconnect backoff:** 5 s, doubling to a 180 s cap. Status goes to `Store.status`
  (`connected`, `problem`, `last_message_ms`).
- **Message decoding:**
  - `parse_transport` / `parse_syncmsg`: minimal protobuf reader (`pb_fields`, varint, zigzag)
  - `decode_message`: AES-CBC decrypt, then gunzip if the data starts with the gzip magic. Then:
    - `bgs`: JSON readings
    - `bgmm` / `btmm`: protobuf with a CRC32 trailer
    - `nt` / `dt` / `dat`: treatment changes
- **Active mode:** once an hour, `sbr` (empty) + `rlcl` (encrypted roll-call JSON). Backfill:
  `_maybe_ask_backfill` / `_got_backfill_link` / `fetch_backfill` (rules in PROTOCOL §7).
- **Sending:** `send_sync(action, payload)` builds `Transport{1, 2, SyncMsg}`. Payloads are always
  `b""` or `encrypt(...)` (PROTOCOL §4).

### 3.3 Nightscout follower (`NightscoutFollower`)
- `urllib` with a 20 s timeout. Readings every 60 s; treatments and finger-sticks every 300 s.
- The treatment list for the window replaces the stored one (`replace_treatments`), so deletions
  disappear too.

### 3.4 Store
- **In memory:**
  - `readings {t → reading}`
  - `treatments {id → treatment}`
  - `bloodtests {t → test}`
- **Start-up:** `_load()` (history.json) then `_load_archive()`, which fills gaps in the last 48 h
  using `setdefault`, so history.json wins.
- **`save()`:**
  1. `_prune()` first gives the archive the full state (`Archive.sync`), then drops anything older
     than 48 h.
  2. It then writes `history.json` and `latest.json` with `write_json_atomic`: a temp file in the
     same folder + `os.replace`. On Windows it retries if another program briefly has the file open.

### 3.5 Archive (`Archive`)
- `archive/YYYY-MM.jsonl`, months in local time.
- In memory: the sets and the treatment map for the months it has loaded (each loaded once).
- `sync(store, cut)` appends only what is new or changed. Treatments missing from the store while
  still inside the window are recorded as `treatment-deleted`. The import tool passes `cut=∞`, so it
  never records deletions.
- **Writes:**
  - if the file doesn't end with `\n`, prepend one (repairs a line cut short by a power cut)
  - then `write`, `flush`, `fsync`
- **Reading** (`read_archive`, `parseArchiveMonth`, Windows `ArchiveCache._read`):
  - line by line; invalid JSON is skipped
  - later lines win; `treatment-deleted` removes

### 3.6 Import tool
- Copies the `.sqlite` out of the zip to a temp folder, then opens it with `sqlite3` in read-only
  URI mode (`mode=ro`).
- Finds the available columns with `PRAGMA table_info`, so it copes with older and newer xDrip+
  databases.
- Uses the collector's own `make_reading` and `Archive.sync`, so the formats can't drift apart.
- **Restart:** reads `latest.json` → `status.pid`, checks `/proc/<pid>/cmdline` contains
  `xdrip_gnome_collector.py`, then sends SIGTERM. The extension restarts it 30 s later.

## 4. GNOME extension

### 4.1 Collector management (`extension.js`)
- `Gio.SubprocessLauncher` with `STDIN_PIPE | STDERR_MERGE`.
- argv: `python3 collector.py --source … [--active --name …] [--backfill] [--archive] --key-stdin`.
- The key is written with `communicate_utf8_async` and never appears in argv.
- **Restarts** after `RESTART_DELAY_S` = 30 s if the process exits on its own, or immediately when
  one of these settings changes:
  - `active`, `rollcall-name`, `key-stamp`, `python`, `data-source`, `nightscout-url`
  - `keep-all-history`, `request-backfill`
- **Reading the data:** a `Gio.FileMonitor` on the data folder (`WATCH_MOVES`, because
  `os.replace` is a move), plus a 20 s timer as a fallback. Files are read asynchronously
  (`readJsonAsync`).

### 4.2 Drawing (`common.js`, `drawGraph(cr, w, h, history, opts, nowMs, view)`)
- **Text:** Pango / PangoCairo (Cairo's toy text API has no font fallback, so arrows showed as
  boxes before v11).
- **View** = `{spanHours, offsetMs}`.
  - `clampView`: span between 1 h and the widest view (`graph-max-hours`, capped by the archive's
    reach), and offset between 0 and the reach minus the span.
  - `zoomView`: zoom around the pointer. When zooming out at the widest view, it moves back 15 %
    of the view per wheel step instead.
  - `panView` / `panViewPixels`: move through time.
- **Data window:** readings are sorted, so the first and last visible index come from a binary
  search, with one reading kept either side so lines reach the edges.
- **Runs:** consecutive readings closer than `gapMs` form a run. Each run becomes a path. Smoothing
  is monotone cubic (**Fritsch–Carlson**), so the curve never overshoots a reading.
- **Range colouring:** the same path is stroked three times, each clipped to one horizontal band
  (below low, between, above high), so the colour changes exactly at the limits.
- **Gaps:** a straight segment from a run's last reading to the next run's first. Its hit target
  has an `at(ms)` function giving the point, the estimated value and the label for any time on it.
- **Hit testing:**
  - targets: readings, markers, gap lines (distance to the segment) and the status dot
  - markers beat the line; readings beat gap ends
  - the gap selection key `g<start>@<ms>` keeps the ring on the clicked spot after redrawing
- **Axis:** tick spacing is the first of 15 min … 7 days that is at least 5.5 × the font size
  apart. Day and multi-day labels are aligned to midnight.

### 4.3 Archive cache (`ArchiveCache`)
- **`scan(dataDir)`:** lists the `YYYY-MM.jsonl` files, giving the reach (from the first of the
  earliest month).
- **`ensure(t0, t1, onLoaded)`:** only when the view reaches before the last 47 h. It loads the
  months covering the view with `load_contents_async`, then `parseArchiveMonth`.
- **`merged(history)`:**
  - combines the loaded months and history.json (history wins), sorted
  - cached by `updated_ms | readings.length | version`, so normal redraws cost nothing extra

### 4.4 History window (`historywindow.js`)
- A separate `gjs -m` process with a GTK4 `DrawingArea`, using the same `drawGraph`.
- `GestureDrag` for moving, `GestureClick` for selecting and middle click, `EventControllerScroll`
  for zooming.
- Watches the data folder for `history.json` / `latest.json`. Saves its size to GSettings.

### 4.5 Settings window (`prefs.js`)
- Adw pages: Collector, Top bar, History, About. Bindings use `settings.bind`.
- The sync key is saved through `secret.js`, which bumps `key-stamp` to restart the collector.
- QR import: `zbarimg` on a chosen image, then `syncKeyFromQrText`.

## 5. Windows app
- **Threads:**
  - **tkinter** (main): owns all windows
  - **collector:** `Follower.run`
  - **pystray:** `run_detached`
- UI updates go through a queue that the tkinter thread drains every 200 ms.
- **Tray icon:** `StableTrayIcon` re-adds the icon if Windows has lost it. pystray has a
  `hID`/`uID` mix-up, so the icon ID is always 0, which keeps the user's "show this icon" choice.
- **Graph:** `graph.py` draws with Pillow at 2× supersampling. Arrows use Segoe UI Symbol.
- **Settings:** `settings.json` (atomic writes). Defaults are in `DEFAULTS`; missing keys fall back
  to them.
- **Secrets:** `keyring` (Credential Manager). QR import uses `zxing-cpp`.
- **Build:** PyInstaller one-file, no console.

## 6. Security and privacy
| Asset | Protection |
|---|---|
| Sync key, Nightscout secret | GNOME keyring / Credential Manager; given to the collector on stdin; never logged, written to a file or put in argv |
| Health data | kept in the user's own data folder (inside the home folder, which Ubuntu keeps private to the user; `archive/` is created 0700); atomic writes; nothing uploaded by this app (backfill is the phone's own xDrip+ mechanism) |
| Backfill link (`bfb`) | treated as secret; used in memory only, within 15 min of our request |
| Untrusted input (network, export files) | size limits (4 KB messages, 5 MB backfill), CRC checks, defensive JSON parsing, a read-only SQLite connection |
| Repository | no keys, logs or user data committed (CLAUDE.md) |

## 7. Build, release and CI
- **GNOME:** `gnome-release.yml` on `main` zips the extension and publishes `gnome-v<version>`
  (`--latest=false`). It never replaces an existing release.
- **Windows:** `windows.yml` on `windows`:
  1. PyInstaller build, then `--selftest`
  2. optional SignPath signing (when `SIGNPATH_ORGANIZATION_ID` is set)
  3. `actions/attest-build-provenance`
  4. publishes `windows-v<VERSION>`; an existing release only has its notes updated
- **Screenshots:** `windows-screenshots.yml` runs `--screenshots` with demo data and commits
  `docs/screenshots/windows`.
- **Branches:** `windows` is the working branch. Shared files are brought to `main` with
  `git checkout windows -- collector common.js extension.js prefs.js secret.js historywindow.js schemas metadata.json install.sh CLAUDE.md docs/*.md CHANGELOG.md`
  (never `README.md`).

## 8. Testing
| Test | Covers |
|---|---|
| `xdrip_gnome_collector.py --selftest` | key derivation, protobuf, `bgs` / `bgmm` / `btmm` / `nt` decoding, **what the phone makes of every message we send**, store and pruning, archive (on/off, edits, deletions, power-cut lines, no duplicates after restart), backfill against a fake server, Nightscout against a fake site, locking and takeover |
| `xdrip_db_import.py --selftest` | export zip → archive (filters, months, dry run, rerun adds nothing) → collector fills 48 h → history.json |
| `glib-compile-schemas --strict --dry-run` | the schema (also: ranges never narrowed) |
| `node --check` on the ES modules | syntax |
| Node harness with mock GLib/Cairo | `drawGraph`, zoom/pan, hit testing, archive cache, rendered to SVG/PNG for visual checks |
| `xDripTray.exe --selftest` (CI) | Windows imports and graph |

## 9. Performance (measured)
| Operation | Result |
|---|---|
| Import of a real export (≈ 50,000 readings, 712 treatments, 39 finger-sticks) | ≈ 1.1 s |
| Archive size | ≈ 3 MB per 4 months |
| Drawing a 14-day view (≈ 8,000 readings), GNOME | ≈ 26 ms |
| Drawing a 14-day view (≈ 8,000 readings), Windows (Pillow) | ≈ 90 ms |
| Loading one archive month, Python | ≈ 20 ms |
| Backfill bundle (24 h) | ≈ 20–30 KB download |

## 10. Compatibility rules (summary of CLAUDE.md)
- Settings keys are only ever added: never renamed, retyped, removed or narrowed.
- The UUID, schema id and path, keyring attributes, Credential Manager entry and default folders
  never change.
- `latest.json` / `history.json` keep `version: 1` and only gain fields. Archive lines only gain
  fields or types; readers ignore what they don't know.

## 11. Exact details (for rebuilding or porting)

**Trend arrow from slope.** This is xDrip+'s `BgReading.getSlopeOrdinal()`. The slope is in mg/dL
per minute, = `calculated_value_slope` × 60000.

| Slope | Ordinal | Name | Arrow |
|---|---|---|---|
| hidden slope | 0 | NONE | (none) |
| ≤ −3.5 | 7 | DoubleDown | ⇊ |
| ≤ −2 | 6 | SingleDown | ↓ |
| ≤ −1 | 5 | FortyFiveDown | ↘ |
| ≤ 1 | 4 | Flat | → |
| ≤ 2 | 3 | FortyFiveUp | ↗ |
| ≤ 3.5 | 2 | SingleUp | ↑ |
| > 3.5 | 1 | DoubleUp | ⇈ |

Conversion: 1 mmol/L = **18.0182** mg/dL. Values are rounded: mg/dL to 0.1, mmol/L to 0.01.

**Nightscout readings.**
- `sgv` below 39 is a sensor error code and is skipped.
- Slope = `delta` / 5.
- `direction` is used if it is one of the seven names. Otherwise it is worked out from the slope,
  or set to `NotComputable`.
- **Treatments:** `insulin` / `carbs` > 0. The time comes from `mills`, `date` or `created_at`.
  The id comes from `_id`, or `identifier`, or else `time|insulin|carbs`.

**xDrip+ settings QR code** (`syncKeyFromQrText`). The text starts with either:
- `xdpref:`: URL-safe base64 → **zlib** → JSON of preferences, or
- `xdp2:`: URL-safe base64 → **gzip** → a big-endian record: an int16 count, then for each entry
  int16 key-length, key, int16 value-length, value.

The sync key is the preference `custom_sync_key`. Only the QR code from xDrip+'s
"security key settings only" option contains it.

**Top-bar text:** `<value> <arrow> <age>`.
- **Value:** mmol/L to 1 decimal place, or mg/dL as a whole number.
- **Age:** `now` (under 1 min), `<m>m`, `<h>h`, `<d>d`.

**Graph layout** (`drawGraph`, in pixels, where `fs` = font size):
- `fs` = clamp(h / 22, 9, 12)
- padding: left = ⌈2.4·fs⌉, right = 8, top = ⌈2.0·fs⌉, bottom = ⌈1.9·fs⌉
- background RGB(0.11, 0.11, 0.12)
- target band: green at 9 % opacity, with dashed limit lines
- grid: white at 7 % opacity, 18 % at midnight

**Colours not set in the settings:**
- insulin `#4da3ff`
- carbs `#ffa53d`
- status dot `#2ea043` / `#f0a020` / `#e04545`

**Click popup:**
- rounded dark box next to the item
- flips to the other side near the edges
- a ring marks the selected item

**Windows graph:** the same constants, drawn at 2× resolution and then scaled down.

## 12. Related project (not in this repository)
`xdrip_cloud_follow_v3_2.py` is the author's separate Cloud Sync follower, kept on their own
machine. It shares this protocol knowledge but not this code. It:
- writes one LibreOffice spreadsheet per month (`xdrip_log_YYYY-MM.ods`) with the Log, a Data sheet
  and charts built into the file (an overview plus 48-hour charts, using the same graph rules)
- reads its history back from those files on start-up
- gathers saves (at most one every 60 s by default)
- copies an older `xdrip_log.xlsx` into monthly files once

It needs only Python and `cryptography`. Its source is not kept here.
