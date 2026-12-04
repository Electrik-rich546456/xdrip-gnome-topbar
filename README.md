# xDrip+ Top Bar for Ubuntu

[![Ubuntu downloads](https://img.shields.io/github/downloads/Electrik-rich546456/xdrip-gnome-topbar/xdrip-topbar-gnome.zip?displayAssetName=false&label=Ubuntu%20downloads)](https://github.com/Electrik-rich546456/xdrip-gnome-topbar/releases?q=gnome&expanded=true) [![GNOME 46](https://img.shields.io/badge/GNOME-46-4a86cf)](#install) [![Licence: GPL-3.0](https://img.shields.io/github/license/Electrik-rich546456/xdrip-gnome-topbar)](LICENSE)

> 🪟 **On Windows?** Use **[xDrip+ Tray for Windows](https://github.com/Electrik-rich546456/xdrip-gnome-topbar/blob/windows/README.md)** instead. It has a tray icon, a floating widget and the same graph.

A GNOME Shell extension that shows your latest [xDrip+](https://github.com/NightscoutFoundation/xDrip) glucose reading (mmol/L or mg/dL) in the Ubuntu top bar, with a zoomable 48-hour graph. It brings its own background collector that gets the readings from either of two places:
- **xDrip+ Cloud Sync**, as a passive follower of your master phone. No Nightscout server is needed.
- **A Nightscout site**, for setups that upload everything to Nightscout.

![Graph preview (sample data)](docs/graph-preview.svg)

*The preview above is drawn from made-up readings.*

> **Not a medical device.** This is a convenience display. Don't base treatment decisions on it, and rely on xDrip+ itself for alarms. Readings can be late, missing or wrong.

The top bar shows `6.4 → 3m` or `115 → 3m` (mmol/L or mg/dL, trend arrow, minutes since the reading). Click it to see a 48-hour graph styled like the xDrip+ main screen: line coloured by range, the target band shaded, insulin as blue ▼ and carbs as orange ●, finger-sticks as red dots, and all times on a 12-hour clock. Turn on **Settings › History › Gaps › Fill gaps** to bridge missing readings with a straight line in a colour you choose (purple by default). Click anywhere on that line to see the time there and an estimated value. It is marked as estimated, because no reading exists inside a gap. The popup also shows how long the gap was and the real readings at each end.

## Install

**You need** Ubuntu 24.04 or another Linux with **GNOME Shell 46** (check with `gnome-shell --version`), plus `python3-cryptography`, `gjs` and `gir1.2-secret-1`. The installer tells you if any of them are missing. `zbar-tools` is optional and only needed to read the QR code from a screenshot.

**Either** download `xdrip-topbar-gnome.zip` from the newest [Ubuntu release](https://github.com/Electrik-rich546456/xdrip-gnome-topbar/releases?q=gnome&expanded=true), unzip it and open a terminal in the `xdrip-gnome-topbar` folder, then run `./install.sh`. **Or** use git:

```sh
git clone https://github.com/Electrik-rich546456/xdrip-gnome-topbar
cd xdrip-gnome-topbar
./install.sh            # checks requirements, copies, compiles the settings, runs the collector self-test
```

Next, restart GNOME Shell. On **X11**, press **Alt+F2**, type `r` and press Enter; your windows stay open. On **Wayland**, log out and back in. Then:

```sh
gnome-extensions enable xdrip-topbar@local
gnome-extensions prefs  xdrip-topbar@local
```

In the settings, choose your data source and enter your sync key (see below) or your Nightscout details. The settings' **About** page shows which version you have, with links to new releases and to report a problem.

**To update later:** download the newest zip and run `./install.sh` again, or `cd xdrip-gnome-topbar && git pull && ./install.sh`. Then restart GNOME Shell as above. Your settings, sync key and data are kept.

## Using Nightscout instead

Use this if your phone isn't an xDrip+ master, or if everything is uploaded to a Nightscout site anyway.
1. **Make a read-only token** (recommended): open your Nightscout site › **Admin Tools** › **Add new Subject**. Give it the role **readable**, save it, and copy the token shown next to it. It looks like `topbar-1a2b3c4d5e6f7a8b`. Your API secret works too, but a read-only token can't change anything and is easy to revoke.
2. **Enter it in the extension's settings:** under **Collector › Data source**, choose **Nightscout**. Enter your site address, e.g. `https://mysite.example.com`, and press ✓. Then paste the token into **Access token or API secret** and press ✓. If your site can be read without a token, leave that box empty.

The collector checks for new readings every minute, and for insulin, carbs and finger-sticks every 5 minutes. The token is kept in GNOME Keyring like the sync key. The top bar, graph and data files work exactly the same as with xDrip+ Cloud Sync.

## Getting your sync key (xDrip+ Cloud Sync)

The collector joins your xDrip+ sync group using your **Handset Group Security Sync Key**. Do everything below on your **master** phone, the one connected to the sensor.

**First, check sync is on:** in xDrip+, go to **Settings › xDrip+ Sync Settings**. Make sure **Be master for followers** and **Use xDrip+ Cloud** are both ticked. If you can't find xDrip+ Sync Settings, look under **Less Common Settings**.

Then use any one of these three ways to get the key into the extension. In each case, open the extension's settings first with `gnome-extensions prefs xdrip-topbar@local`, or from the top-bar menu › Settings.

### A. Screenshot of the QR code (easiest)
1. In xDrip+, go to **Settings › Show Settings QR codes**, near the bottom, and choose **xDrip+ security key settings only**.
2. Take a screenshot and copy it to your PC.
3. In the extension's settings, under **Collector › xDrip+ Cloud Sync**, click **Read the QR code from a screenshot › Choose image…**. This needs `sudo apt install zbar-tools`.
4. **Delete the screenshot afterwards.** It contains your key.

### B. Paste the scanned QR text
1. Show the same QR code as in A.
2. Scan it with any QR scanner app, such as your phone camera or Google Lens on another phone.
3. Copy the text. It starts with `xdpref:` or `xdp2:`.
4. Paste it into **Paste the sync key, or the scanned QR text** and press ✓. The extension takes the key out of the text by itself.

### C. Type the key
1. In xDrip+, go to **Settings › xDrip+ Sync Settings › Handset Group Security Sync Key**, and copy or write down the value.
2. Paste or type it into **Paste the sync key, or the scanned QR text** and press ✓.

The key is saved in GNOME Keyring and is never shown again. Anyone with your key can read your glucose data, so treat it like a password. Within a few minutes the top bar shows your reading. If it doesn't, the menu's status line and `collector.log` in your data folder will say why.

## How it works

- **Collector.** When the extension is turned on, it starts `collector/xdrip_gnome_collector.py`, and stops it when the extension is turned off.
  - It keeps running while the screen is locked. Your reading is hidden on the lock screen itself.
  - If the collector stops unexpectedly, it is restarted 30 seconds later.
  - It also exits on its own if GNOME Shell goes away.
- **Passive by default.** The collector only listens. Switch on *Active* if you want it to appear in xDrip+'s followers list. It uses the name you set, `gnome_info_collector` by default.
- **Fetch missed readings** (Settings › Collector, active mode only, off by default): after a restart, or when readings have stopped arriving for over 10 minutes, the collector asks the phone for what it missed, up to the last 24 hours. The phone needs **Be master for followers** turned on. It sends them the way it does for follower phones: encrypted with a one-off key, through xDrip+'s own server.
- **Importing your phone's history:** in xDrip+ on the phone, use **Export Database** (Settings › Data Source / Import-Export; it may be under *Less common settings*). Copy the `.zip` to the computer and run:
  ```
  python3 ~/.local/share/gnome-shell/extensions/xdrip-topbar@local/collector/xdrip_db_import.py ~/Downloads/export….zip
  ```
  It adds every reading, treatment and finger-stick to the archive (`archive/YYYY-MM.jsonl` in the data folder), skipping anything already there, so it's safe to run again. Then it restarts the collector, which fills any gaps in the graph's last 48 hours from the archive, and the graph can scroll back through all of it. Use `--dry-run` to see what it would add first.
- **The dot at the top of the graph** shows the connection: green connected, amber connecting, red a problem. Click it for the details.
- **Sync key.** It is stored in GNOME Keyring. The extension passes it to the collector through stdin, so it never appears on a command line or in a file.
- **Data folder** (chosen in Settings, default `~/.local/share/xdrip-topbar`):
  - `latest.json`: newest reading plus collector status
  - `history.json`: rolling 48 hours of readings, treatments and finger-sticks
  - `collector.log`: output of the current run
  - `archive/2026-12.jsonl` and so on, only with **Settings › Collector › Keep every reading** turned on: every reading, treatment (with edits and deletions) and finger-stick, one file per month, one JSON line each. These files are only ever added to, never pruned, so nothing is lost after 48 hours. Turning the setting on also saves what the last 48 hours hold right then.
  - `.collector_token`, `.collector.lock`: internal files the collector uses
- **Treatments.** Insulin and carbs only arrive while the collector is running, at the moment you enter or edit them on the phone. Anything entered while it was off won't be in the graph.

## Updating keeps your settings

Running `./install.sh` again only replaces the program files.
- **Your settings** (colours, range, position, zoom, sizes, data folder…) are stored in GNOME's settings database (dconf), not in the extension folder, so updates don't touch them.
- **Your sync key** stays in GNOME Keyring.
- **Your collected data** stays in your data folder.

As a safety net, the installer saves a copy of your settings to `~/.local/share/xdrip-topbar-settings-backup.ini` before every update. To restore it:

```sh
dconf load /org/gnome/shell/extensions/xdrip-topbar/ < ~/.local/share/xdrip-topbar-settings-backup.ini
```

## Units

**Settings › Top bar › Units and target range** switches between **mmol/L** (the default) and **mg/dL**. The low and high limits are shown in whichever unit you pick, and the top bar, graph labels and preview follow it.

## Graph controls

| Action | What it does |
|---|---|
| Mouse wheel | Zooms between 1 and 48 hours. The zoom level is remembered. |
| Shift + wheel, or scrolling sideways | Moves back and forward through the 48 hours. |
| Click and drag left or right | Moves back and forward through the 48 hours. |
| Click a reading, insulin, carbs or finger-stick | Shows its exact time and value: in a small popup next to it, or in the line at the bottom. Choose which in **Settings › History › Details of a clicked item**. |
| Middle click | Shows the latest 48 hours again. |
| Older history | With an archive (**Keep every reading**, or an imported phone database), keep scrolling **down** once zoomed out to the widest view (48 hours, or what you set under **Settings › History › Zoom › Widest view**) to move back through the history, then scroll **up** to zoom in on any moment. Dragging also goes back as far as the archive reaches. Older months load as you reach them. |
| ◢ corner (dropdown) | Drag to resize. The size is remembered. |

## Privacy

- Your sync key stays in GNOME Keyring on your machine.
- Glucose and treatment data are only written to the data folder you choose.
- With Nightscout, the collector only reads from your site and never writes to it. A token with the **readable** role is enough.
- In passive mode, nothing is ever sent to the xDrip+ group.
- Don't commit your data folder or sync key anywhere public.

## Documentation
- [Product requirements (PRD)](docs/PRD.md)
- [Functional specification](docs/SPECIFICATION.md): everything the extension does, every setting and file
- [Technical specification](docs/TECHNICAL_SPECIFICATION.md): how it is built
- [Design brief](docs/DESIGN_BRIEF.md): what it's for and the principles behind it
- [How xDrip+ shares data](docs/PROTOCOL.md): Cloud Sync, backfill, and what the phone's error messages mean (including "Waiting for token")
- [Changelog](CHANGELOG.md)

## Credits and licence

The Cloud Sync protocol details (server, framing, encryption) come from reading the open-source xDrip+ app (GPL-3.0). This project is also GPL-3.0, so see `LICENSE`. It isn't affiliated with the xDrip+ or Nightscout projects.

## Testing without GNOME

```sh
python3 collector/xdrip_gnome_collector.py --selftest
# a manual run against the real server (key from the environment):
XDRIP_SYNC_KEY='…' python3 collector/xdrip_gnome_collector.py --data-dir /tmp/xd --no-parent-watch
```

To see extension errors: `journalctl -f -o cat /usr/bin/gnome-shell`. For the settings and history windows: `journalctl -f -o cat /usr/bin/gjs`.

This is a convenience display, not a medical device. Rely on xDrip+ for alarms.
