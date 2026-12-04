# Changelog

GNOME releases are tagged `gnome-v<version>` (from `metadata.json`). Windows releases are tagged
`windows-v<VERSION>` (from `windows/xdrip_tray.py`). Both are on the
[Releases](https://github.com/Electrik-rich546456/xdrip-gnome-topbar/releases) page. Every update
keeps your settings, keys, history and archive.

## 4 Dec 2026
- **GNOME v21 / Windows 1.2.12:** fixed **"Couldn't decrypt payload!"** on the phone. The backfill
  request is now encrypted exactly as xDrip+ does it. It is also only sent when a reading seems to
  be missing, so the phone no longer logs "We do not have any more recent data to offer". The
  self-test now checks what the phone makes of every message we send.
  See [docs/PROTOCOL.md](docs/PROTOCOL.md).

## 3 Dec 2026
- **GNOME v20 / Windows 1.2.11:** **Widest view** is a setting (6–336 h, default 48).
- **GNOME v19 / Windows 1.2.10:** once zoomed out to the widest view, scrolling further out moves
  back in time. Scrolling in zooms in anywhere in the past.
- **GNOME v18 / Windows 1.2.9:** the graph can scroll back through the whole **archive**. Older
  months load as they're reached, labels for older items include the date, and the time axis
  handles multi-day views.
- **GNOME v17 / Windows 1.2.8:** **`xdrip_db_import.py`** brings in the phone's whole history from
  an xDrip+ *Export Database* zip. The collector now fills its last 48 h from the archive on start.
- **GNOME v16 / Windows 1.2.7:**
  - **Fetch missed readings** (active mode): asks the phone for up to the last 24 h.
  - The connection status became a **dot** centred at the top of the graph. Click it for details.
- **GNOME v15 / Windows 1.2.6:** a clicked item's details go on their own line and wrap, instead of
  widening the dropdown.
- **GNOME v14 / Windows 1.2.5:** click anywhere on a gap line for the time there and an
  **estimated** value (clearly marked), plus the real readings at each end.
- **GNOME v13 / Windows 1.2.4:** **Keep every reading**: monthly archive files that are only ever
  added to, safe against power cuts.

## 25 Nov 2026
- **GNOME v12 / Windows 1.2.3:** **Fill gaps**: bridge gaps in the readings with a straight line
  in a colour you choose (purple by default).

## 24 Nov 2026
- **GNOME v11 / Windows 1.2.2:** fixed the trend arrow showing as an empty box in the graph header
  (text is now drawn with Pango; Segoe UI Symbol on Windows).

## 23 Nov 2026
- **GNOME v10 / Windows 1.2.1:** About section in the settings.
- **GNOME v9 / Windows 1.2.0:** drag the graph to move through time. Click an item for its exact
  time, in a popup or on the status line.
- **Windows 1.1.3:** the tray icon comes back if Windows loses it.
- **GNOME v8 / Windows 1.1.2:** the name is **xDrip+** again everywhere.
- **Windows 1.1.1:** fixed overlapping rows on the Display tab.
- **GNOME v7 / Windows 1.1.0:** **mg/dL** option and **Nightscout** as a data source.

## 22 Nov 2026
- **Windows 1.0.1:** build attestation, SignPath-ready signing and a code signing policy.
- **Windows 1.0.0:** first Windows release: tray icon, floating widget and graph window.
- **GNOME v6:** sync key from the xDrip+ settings QR code.
- **GNOME v5:** settings are backed up and kept across updates.
- **GNOME v4:** first public release: GNOME 46 extension, Cloud Sync collector and the 48 h graph,
  with mouse-wheel zoom (remembered), a scale that grows above 15, and `install.sh` stopping the
  old collector. v1–v3 were private test versions: the top-bar position setting, a reliable
  refresh, and the smooth line and dot options.
