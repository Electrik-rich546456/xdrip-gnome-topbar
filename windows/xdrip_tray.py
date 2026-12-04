#!/usr/bin/env python3
"""
xDrip+ Tray for Windows: the Windows version of the xDrip+ GNOME top-bar extension.

  * Tray icon showing the latest reading (number in the range colour); hover for arrow and minutes
  * Optional small always-on-top widget "6.4 → 3m" you can drag anywhere
  * Click either one for the zoomable 48-hour graph (mouse wheel zoom, Shift+wheel moves in time,
    middle click shows all 48 hours)
  * Built-in collector following xDrip+ Cloud Sync, passive by default
  * Sync key kept in Windows Credential Manager; paste the key or the scanned QR text, or load a
    screenshot of the xDrip+ QR code

Settings:  %APPDATA%\\xdrip-topbar\\settings.json      Data:  %LOCALAPPDATA%\\xdrip-topbar (changeable)

Not a medical device. Rely on xDrip+ for alarms.
"""

import base64
import gzip
import datetime
import json
import os
import queue
import struct
import sys
import threading
import time
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
for p in (HERE, os.path.join(HERE, "..", "collector")):
    if os.path.isdir(p) and p not in sys.path:
        sys.path.insert(0, p)

import xdrip_gnome_collector as col      # noqa: E402  (shared with the GNOME extension)
import graph                              # noqa: E402

APP_NAME = "xDrip+ Tray"
VERSION = "1.2.12"
KEYRING_SERVICE = "xdrip-topbar"
KEYRING_USER = "sync-key"
KEYRING_NS_USER = "nightscout-secret"      # Nightscout access token or API secret (added in 1.1.0)
IS_WINDOWS = sys.platform == "win32"


# ============================================================================ settings
def _appdata():
    return os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".config")


def _localdata():
    return os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), ".local", "share")


SETTINGS_PATH = os.path.join(_appdata(), "xdrip-topbar", "settings.json")

# Same meaning and defaults as the GNOME schema.  Only ever ADD keys (see CLAUDE.md).
DEFAULTS = {
    "data_dir": "",
    "active": False,
    "rollcall_name": "gnome_info_collector",
    "low_mmol": 5.0,
    "high_mmol": 10.0,
    "value_color_low": "#ff5c5c", "value_color_in": "#7ddc7d", "value_color_high": "#ffb84d",
    "arrow_color_low": "#ff5c5c", "arrow_color_in": "#7ddc7d", "arrow_color_high": "#ffb84d",
    "arrow_same_as_value": True,
    "stale_minutes": 15,
    "stale_color": "#8a8a8a",
    "graph_show_line": True,
    "graph_smooth": True,
    "graph_line_width": 2.0,
    "graph_line_color_mode": "range",
    "graph_line_color": "#e0e0e0",
    "graph_show_dots": False,
    "graph_gap_minutes": 15,
    "graph_max_hours": 48,                 # widest view; scrolling out further moves back in time
    "request_backfill": False,             # active only: ask the phone for missed readings ("bfr")
    "keep_all_history": False,             # also archive/YYYY-MM.jsonl: every reading, never pruned
    "graph_fill_gaps": False,              # bridge gaps in the readings with a straight line
    "graph_gap_color": "#b05cff",
    "graph_hours": 48.0,
    "graph_event_info": "popup",           # details of a clicked graph item: "popup" or "status"
    "units": "mmol",                       # "mmol" or "mgdl" (limits are stored in mmol/L either way)
    "data_source": "xdrip-cloud",          # "xdrip-cloud" or "nightscout"
    "nightscout_url": "",
    # Windows only
    "show_tray": True,
    "show_widget": True,
    "widget_x": -1, "widget_y": -1,
    "widget_font_size": 14,
    "widget_opacity": 0.92,
    "graph_geometry": "760x330",
    "start_with_windows": False,
}


class Settings:
    def __init__(self, path=SETTINGS_PATH):
        self.path = path
        self.data = dict(DEFAULTS)
        try:
            with open(path, encoding="utf-8") as fh:
                stored = json.load(fh)
            for k, v in stored.items():          # keep unknown keys too (written by newer versions)
                self.data[k] = v
        except (OSError, ValueError):
            pass

    def __getitem__(self, k):
        return self.data.get(k, DEFAULTS.get(k))

    def __setitem__(self, k, v):
        self.data[k] = v

    def save(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(self.data, fh, indent=1)
        os.replace(tmp, self.path)

    def data_dir(self):
        return os.path.expanduser(self["data_dir"]) or os.path.join(_localdata(), "xdrip-topbar")

    def graph_opts(self):
        graph.set_max_span(self["graph_max_hours"])
        return {"low": float(self["low_mmol"]), "high": float(self["high_mmol"]),
                "colors": {"low": self["value_color_low"], "in": self["value_color_in"],
                           "high": self["value_color_high"]},
                "line": bool(self["graph_show_line"]), "smooth": bool(self["graph_smooth"]),
                "line_width": float(self["graph_line_width"]),
                "line_by_range": self["graph_line_color_mode"] == "range",
                "line_color": self["graph_line_color"], "dots": bool(self["graph_show_dots"]),
                "gap_ms": int(self["graph_gap_minutes"]) * 60000,
                "fill_gaps": bool(self["graph_fill_gaps"]), "gap_color": self["graph_gap_color"],
                "span_hours": float(self["graph_hours"]),
                "event_popup": self["graph_event_info"] != "status",
                "units": self["units"]}


# ============================================================================ sync key
def get_key():
    try:
        import keyring
        return keyring.get_password(KEYRING_SERVICE, KEYRING_USER)
    except Exception:
        return None


def set_key(key):
    import keyring
    keyring.set_password(KEYRING_SERVICE, KEYRING_USER, key)


def get_ns_secret():
    try:
        import keyring
        return keyring.get_password(KEYRING_SERVICE, KEYRING_NS_USER)
    except Exception:
        return None


def set_ns_secret(value):
    import keyring
    keyring.set_password(KEYRING_SERVICE, KEYRING_NS_USER, value)


def clear_ns_secret():
    try:
        import keyring
        keyring.delete_password(KEYRING_SERVICE, KEYRING_NS_USER)
    except Exception:
        pass


def clear_key():
    try:
        import keyring
        keyring.delete_password(KEYRING_SERVICE, KEYRING_USER)
    except Exception:
        pass


def sync_key_from_qr_text(text):
    """The text of xDrip+'s 'xDrip+ security key settings only' QR code -> the sync key.
    Returns None if the text is not a QR export (then it is the key itself)."""
    text = (text or "").strip()
    if text.startswith("xdpref:"):
        raw = text[7:].replace("-", "+").replace("_", "/")
        raw += "=" * (-len(raw) % 4)
        prefs = json.loads(zlib.decompress(base64.b64decode(raw)).decode("utf-8"))
    elif text.startswith("xdp2:"):
        raw = text[5:].replace("-", "+").replace("_", "/")
        raw += "=" * (-len(raw) % 4)
        b = gzip.decompress(base64.b64decode(raw))
        n = struct.unpack(">h", b[:2])[0]
        i, prefs = 2, {}
        for _ in range(n):
            kl = struct.unpack(">h", b[i:i + 2])[0]; i += 2
            k = b[i:i + kl].decode(); i += kl
            vl = struct.unpack(">h", b[i:i + 2])[0]; i += 2
            prefs[k] = b[i:i + vl].decode("utf-8", "replace"); i += vl
    else:
        return None
    key = prefs.get("custom_sync_key")
    if not key:
        raise ValueError("this QR code has no sync key in it - use 'xDrip+ security key settings only'")
    return str(key).strip()


def qr_text_from_image(path):
    """Reads an xDrip+ QR code from a screenshot (needs the zxing-cpp package)."""
    import zxingcpp
    from PIL import Image
    for r in zxingcpp.read_barcodes(Image.open(path).convert("RGB")):
        if r.text.startswith(("xdpref:", "xdp2:")):
            return r.text
    return None


# ============================================================================ collector (in-process)
class Collector:
    def __init__(self, settings, on_change):
        self.settings = settings
        self.on_change = on_change
        self.lock = threading.Lock()
        self.store = None
        self.follower = None
        self.thread = None
        self.lock_fd = None
        self.problem = None

    def start(self):
        nightscout = self.settings["data_source"] == "nightscout"
        url = (self.settings["nightscout_url"] or "").strip()
        key = None
        if nightscout and not url:
            self.problem = "No Nightscout address set - open Settings"
            self.on_change()
            return
        if not nightscout:
            key = get_key()
            if not key:
                self.problem = "No sync key saved - open Settings"
                self.on_change()
                return
        folder = self.settings.data_dir()
        os.makedirs(folder, exist_ok=True)
        if self.lock_fd is None:
            self.lock_fd = col.take_lock(folder, takeover=False)
            if self.lock_fd is None:
                self.problem = "Another copy is already collecting into %s" % folder
                self.on_change()
                return
            self._lock_folder = folder
        self.problem = None
        if nightscout:
            with self.lock:
                self.store = col.Store(folder, False, None, source="nightscout", archive=self._archive(folder))
            self.follower = col.NightscoutFollower(url, get_ns_secret() or "", self._event, self._status,
                                                   self._treatments)
        else:
            active = bool(self.settings["active"])
            name = (self.settings["rollcall_name"] or col.DEFAULT_NAME).strip() or col.DEFAULT_NAME
            topic, aes_key = col.derive_keys(key)
            del key
            with self.lock:
                self.store = col.Store(folder, active, name, archive=self._archive(folder))
            def newest():
                with self.lock:
                    return max(self.store.readings) if self.store and self.store.readings else 0
            self.follower = col.Follower(col.SERVER, col.PORT, col.get_token(folder), topic, aes_key,
                                         self._event, self._status, passive=not active, name=name,
                                         backfill=bool(self.settings["request_backfill"]), latest_ts=newest)
        self.thread = threading.Thread(target=self.follower.run, daemon=True)
        self.thread.start()
        self.on_change()

    def _treatments(self, items):
        with self.lock:
            try:
                self.store.replace_treatments(items)
            except Exception as e:
                col.log("could not store treatments: %s" % e)
        self.on_change()

    def stop(self):
        f, th = self.follower, self.thread
        self.follower = self.thread = None
        if f:
            f.shutdown()
        if th:
            th.join(timeout=5)
        with self.lock:
            if self.store:
                try:
                    self.store.set_status(connected=False, problem="stopped")
                except Exception:
                    pass

    def _archive(self, folder):
        """"Keep every reading": monthly archive files in the data folder (only appended to)."""
        if not self.settings["keep_all_history"]:
            return None
        try:
            return col.Archive(folder)
        except OSError as e:
            print("could not open the archive folder: %s" % e)
            return None

    def restart(self):
        self.stop()
        if self.lock_fd is not None and getattr(self, "_lock_folder", None) != self.settings.data_dir():
            os.close(self.lock_fd)                        # data folder changed: release the old one
            self.lock_fd = None
        self.start()

    def _event(self, ev):
        with self.lock:
            try:
                self.store.handle(ev)
            except Exception as e:
                col.log("could not store message: %s" % e)
        self.on_change()

    def _status(self, **kw):
        with self.lock:
            try:
                self.store.set_status(**kw)
            except Exception as e:
                col.log("could not write status: %s" % e)
        self.on_change()

    def snapshot(self):
        """(latest reading, history dict, status dict) — copies, safe to use from the GUI."""
        with self.lock:
            if not self.store:
                return None, {"readings": [], "treatments": [], "bloodtests": []}, {}
            st = self.store
            readings = sorted(st.readings.values(), key=lambda r: r["t"])
            hist = {"readings": readings,
                    "treatments": sorted(st.treatments.values(), key=lambda t: t["t"]),
                    "bloodtests": sorted(st.bloodtests.values(), key=lambda b: b["t"])}
            return (readings[-1] if readings else None), hist, dict(st.status)


# ============================================================================ start with Windows
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def set_start_with_windows(on):
    if not IS_WINDOWS:
        return
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            exe = sys.executable if getattr(sys, "frozen", False) else '%s" "%s' % (sys.executable, os.path.abspath(__file__))
            winreg.SetValueEx(k, "xDripTray", 0, winreg.REG_SZ, '"%s"' % exe)
        else:
            try:
                winreg.DeleteValue(k, "xDripTray")
            except OSError:
                pass


# ============================================================================ tray icon (Windows fixes)
def make_tray_icon_class():
    """pystray's Windows icon, made to notice when Windows has lost it and add it again.
    pystray ignores Windows refusing to add or update the icon, which can happen when the app
    starts at login before the taskbar is ready, so the icon could stay missing. The ID stays 0,
    the ID pystray has always ended up using, so Windows keeps the user's "show this icon" choice."""
    import pystray
    if not IS_WINDOWS:
        return pystray.Icon
    import ctypes
    from pystray._util import win32

    class StableTrayIcon(pystray.Icon):
        TRAY_ID = 0

        def _message(self, code, flags, **kwargs):
            kwargs.pop("hID", None)
            ok = win32.Shell_NotifyIcon(code, win32.NOTIFYICONDATAW(
                cbSize=ctypes.sizeof(win32.NOTIFYICONDATAW), hWnd=self._hwnd,
                uID=self.TRAY_ID, uFlags=flags, **kwargs))
            if not ok and code == win32.NIM_MODIFY and self.visible:
                try:
                    self._show()                  # add it again, with the current image and tooltip
                except Exception:
                    pass
            return ok

    return StableTrayIcon


# ============================================================================ GUI
class App:
    def __init__(self, settings=None, collector=None):
        import tkinter as tk
        self.tk = tk
        self.settings = settings or Settings()
        self.q = queue.Queue()                       # work handed to the Tk thread
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.title(APP_NAME)
        self.collector = collector or Collector(self.settings, lambda: self.q.put(self.refresh))
        self.widget = None
        self.graph_win = None
        self.settings_win = None
        self.tray = None
        self.view = {"span_hours": float(self.settings["graph_hours"]), "offset_ms": 0}
        self._zoom_save = None

    # --------------------------------------------------------------- run / quit
    def run(self):
        self.collector.start()
        if self.settings["show_tray"]:
            self.start_tray()
        if self.settings["show_widget"] or not self.settings["show_tray"]:
            self.show_widget()
        if (self.settings["data_source"] == "nightscout" and not self.settings["nightscout_url"]) or \
                (self.settings["data_source"] != "nightscout" and not get_key()):
            self.root.after(300, self.open_settings)
        self.root.after(200, self._pump)
        self.root.after(20000, self._tick)
        self.root.mainloop()

    def _pump(self):
        try:
            while True:
                self.q.get_nowait()()
        except queue.Empty:
            pass
        self.root.after(200, self._pump)

    def _tick(self):
        self.refresh()
        self.root.after(20000, self._tick)

    def quit(self):
        try:
            self.settings.save()
        except OSError:
            pass
        self.collector.stop()
        if self.tray:
            self.tray.stop()
        self.root.destroy()

    # --------------------------------------------------------------- what to show
    def current(self):
        """(text parts, colours, stale) for the latest reading."""
        r, _, _ = self.collector.snapshot()
        s = self.settings
        if not r:
            return None
        now = time.time() * 1000
        v = graph.mmol_of(r)
        rng = graph.range_of(v, float(s["low_mmol"]), float(s["high_mmol"]))
        stale = now - r["t"] >= int(s["stale_minutes"]) * 60000
        vc = s["stale_color"] if stale else s["value_color_" + rng]
        ac = vc if (stale or s["arrow_same_as_value"]) else s["arrow_color_" + rng]
        return {"value": graph.fmt_glucose(v, s["units"]), "arrow": graph.arrow_for(r), "mins": graph.fmt_minutes_ago(r["t"], now),
                "value_color": vc, "arrow_color": ac, "stale": stale, "t": r["t"]}

    def status_info(self):
        """For the dot on the graph: {"state": "ok" | "wait" | "bad", "text": ...}."""
        _, _, st = self.collector.snapshot()
        if self.collector.problem:
            state = "bad"
        elif st and st.get("connected"):
            state = "ok"
        else:
            state = "wait"
        return {"state": state, "text": self.status_text()}

    def status_text(self):
        _, _, st = self.collector.snapshot()
        if self.collector.problem:
            return self.collector.problem
        if not st:
            return "Starting…"
        if st.get("source") == "nightscout":
            parts = ["Nightscout: connected" if st.get("connected") else
                     "Nightscout: connecting…%s" % (" (%s)" % st["problem"] if st.get("problem") else "")]
            if st.get("last_message_ms"):
                parts.append("last checked %s" % graph.fmt_time12(st["last_message_ms"]))
            return " · ".join(parts)
        parts = ["Connected" if st.get("connected") else "Connecting…%s" % (" (%s)" % st["problem"] if st.get("problem") else "")]
        parts.append("active as %s" % st.get("name") if st.get("active") else "passive")
        if st.get("last_message_ms"):
            parts.append("last message %s" % graph.fmt_time12(st["last_message_ms"]))
        return " · ".join(parts)

    def refresh(self):
        c = self.current()
        if self.widget:
            self.widget.update(c)
        if self.tray:
            self.update_tray(c)
        if self.graph_win:
            self.graph_win.redraw()

    # --------------------------------------------------------------- tray
    def start_tray(self):
        import pystray
        menu = pystray.Menu(
            pystray.MenuItem("Show graph", lambda: self.q.put(self.toggle_graph), default=True),
            pystray.MenuItem("Show widget", lambda: self.q.put(self.toggle_widget),
                             checked=lambda item: self.widget is not None),
            pystray.MenuItem("Settings", lambda: self.q.put(self.open_settings)),
            pystray.MenuItem("Open data folder", lambda: self.q.put(self.open_data_folder)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit", lambda: self.q.put(self.quit)),
        )
        self.tray = make_tray_icon_class()("xdrip-tray", self.tray_image(None), APP_NAME, menu)
        self.tray.run_detached()
        self.update_tray(self.current())

    def stop_tray(self):
        if self.tray:
            self.tray.stop()
            self.tray = None

    def tray_image(self, c):
        from PIL import Image, ImageDraw
        size = 64
        img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        if not c:                                        # no reading yet: a clear "--", not an empty ring
            d.rounded_rectangle([0, 6, 63, 58], radius=10, fill=(20, 20, 22, 230))
            d.text((32, 31), "--", font=graph.font(40), fill=(170, 170, 170, 255), anchor="mm")
            return img
        text = c["value"] if len(c["value"]) <= 3 else c["value"].split(".")[0]   # "12.4" -> "12"
        fsize = 40 if len(text) <= 3 else 34
        f = graph.font(fsize)
        d.rounded_rectangle([0, 6, 63, 58], radius=10, fill=(20, 20, 22, 230))
        d.text((32, 33), text, font=f, fill=graph.hex_rgb(c["value_color"]), anchor="mm")
        return img

    def update_tray(self, c):
        if not self.tray:
            return
        try:
            self.tray.icon = self.tray_image(c)
            if c:
                tip = "%s %s %s  %s ago%s" % (c["value"], graph.unit_label(self.settings["units"]), c["arrow"],
                                               c["mins"], "  (stale)" if c["stale"] else "")
                tip = tip.replace("now ago", "just now")
            else:
                tip = "%s - %s" % (APP_NAME, self.status_text())
            self.tray.title = tip[:127]
        except Exception:
            pass

    # --------------------------------------------------------------- widget
    def show_widget(self):
        if not self.widget:
            self.widget = Widget(self)
            self.widget.update(self.current())

    def toggle_widget(self):
        if self.widget:
            self.widget.destroy()
            self.widget = None
            self.settings["show_widget"] = False
        else:
            self.settings["show_widget"] = True
            self.show_widget()
        self.settings.save()
        if self.tray:
            self.tray.update_menu()

    # --------------------------------------------------------------- graph
    def toggle_graph(self):
        if self.graph_win:
            self.graph_win.close()
        else:
            self.graph_win = GraphWindow(self)

    def set_view(self, view):
        self.view = view
        if self.graph_win:
            self.graph_win.redraw()
        if self._zoom_save:
            self.root.after_cancel(self._zoom_save)

        def save():
            self._zoom_save = None
            if abs(float(self.settings["graph_hours"]) - view["span_hours"]) > 0.01:
                self.settings["graph_hours"] = view["span_hours"]
                self.settings.save()
        self._zoom_save = self.root.after(500, save)

    # --------------------------------------------------------------- misc
    def open_data_folder(self):
        folder = self.settings.data_dir()
        os.makedirs(folder, exist_ok=True)
        if IS_WINDOWS:
            os.startfile(folder)

    def open_settings(self):
        if self.settings_win:
            self.settings_win.top.deiconify()
            self.settings_win.top.lift()
            self.settings_win.top.focus_force()
        else:
            self.settings_win = SettingsWindow(self)


class Widget:
    """Small always-on-top box: '6.4 → 3m'. Drag to move, click for the graph, right click for a menu."""

    def __init__(self, app):
        tk = app.tk
        self.app = app
        s = app.settings
        self.top = tk.Toplevel(app.root)
        self.top.overrideredirect(True)
        self.top.attributes("-topmost", True)
        try:
            self.top.attributes("-alpha", float(s["widget_opacity"]))
        except tk.TclError:
            pass
        bg = "#1c1c1f"
        self.top.configure(bg=bg)
        size = int(s["widget_font_size"])
        frame = tk.Frame(self.top, bg=bg, padx=10, pady=4)
        frame.pack()
        self.value = tk.Label(frame, text="--", bg=bg, fg="#8a8a8a", font=("Segoe UI", size, "bold"))
        self.arrow = tk.Label(frame, text="", bg=bg, fg="#8a8a8a", font=("Segoe UI Symbol", size, "bold"))
        self.mins = tk.Label(frame, text="", bg=bg, fg="#bbbbbb", font=("Segoe UI", max(8, size - 4)))
        for w in (self.value, self.arrow, self.mins):
            w.pack(side="left", padx=(0, 4))
        x, y = int(s["widget_x"]), int(s["widget_y"])
        if x < 0 or y < 0:
            self.top.update_idletasks()
            x = self.top.winfo_screenwidth() - 220
            y = 60
        self.top.geometry("+%d+%d" % (x, y))

        self.menu = tk.Menu(self.top, tearoff=0)
        self.menu.add_command(label="Show graph", command=app.toggle_graph)
        self.menu.add_command(label="Settings", command=app.open_settings)
        self.menu.add_command(label="Hide widget", command=app.toggle_widget)
        self.menu.add_separator()
        self.menu.add_command(label="Quit", command=app.quit)

        for w in (self.top, frame, self.value, self.arrow, self.mins):
            w.bind("<ButtonPress-1>", self._press)
            w.bind("<B1-Motion>", self._drag)
            w.bind("<ButtonRelease-1>", self._release)
            w.bind("<Button-3>", lambda e: self.menu.tk_popup(e.x_root, e.y_root))
        self._start = None

    def _press(self, e):
        self._start = (e.x_root, e.y_root, self.top.winfo_x(), self.top.winfo_y())
        self._moved = False

    def _drag(self, e):
        if not self._start:
            return
        dx, dy = e.x_root - self._start[0], e.y_root - self._start[1]
        if abs(dx) + abs(dy) > 3:
            self._moved = True
        self.top.geometry("+%d+%d" % (self._start[2] + dx, self._start[3] + dy))

    def _release(self, e):
        if self._start and not self._moved:
            self.app.toggle_graph()
        elif self._start:
            self.app.settings["widget_x"] = self.top.winfo_x()
            self.app.settings["widget_y"] = self.top.winfo_y()
            self.app.settings.save()
        self._start = None

    def update(self, c):
        if not c:
            self.value.configure(text="--", fg="#8a8a8a")
            self.arrow.configure(text="")
            self.mins.configure(text="")
            return
        self.value.configure(text=c["value"], fg=c["value_color"])
        self.arrow.configure(text=c["arrow"], fg=c["arrow_color"])
        self.mins.configure(text=c["mins"], fg=self.app.settings["stale_color"] if c["stale"] else "#bbbbbb",
                            font=("Segoe UI", max(8, int(self.app.settings["widget_font_size"]) - 4),
                                  "overstrike" if c["stale"] else "normal"))

    def destroy(self):
        self.top.destroy()


class ArchiveCache:
    """Older history for the graph: <data folder>/archive/YYYY-MM.jsonl ("Keep every reading", or
    xdrip_db_import.py), read only for the months the graph scrolls back to."""

    def __init__(self):
        self.dir, self.files, self.months, self.version = None, [], {}, 0
        self._key, self._merged = None, None

    def scan(self, data_dir):
        d = os.path.join(data_dir, "archive")
        if d != self.dir:
            self.dir, self.months = d, {}
            self.version += 1
        try:
            self.files = sorted(f[:7] for f in os.listdir(d)
                                if len(f) == 13 and f.endswith(".jsonl") and f[4] == "-" and f[:4].isdigit())
        except OSError:
            self.files = []

    def reach_ms(self, now_ms):
        if not self.files:
            return graph.HISTORY_HOURS * 3600000
        first = datetime.datetime(int(self.files[0][:4]), int(self.files[0][5:7]), 1).timestamp() * 1000
        return max(graph.HISTORY_HOURS * 3600000, now_ms - first)

    def ensure(self, t0, t1):
        if not self.files or t0 > time.time() * 1000 - (graph.HISTORY_HOURS - 1) * 3600000:
            return
        d = datetime.datetime.fromtimestamp((t0 - 3600000) / 1000).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        while d.timestamp() * 1000 <= t1 + 3600000:
            ym = d.strftime("%Y-%m")
            if ym in self.files and ym not in self.months:
                self.months[ym] = self._read(ym)
                self.version += 1
            d = (d + datetime.timedelta(days=32)).replace(day=1)

    def _read(self, ym):
        readings, treatments, tests = {}, {}, {}
        try:
            with open(os.path.join(self.dir, ym + ".jsonl"), encoding="utf-8") as fh:
                for line in fh:
                    try:
                        o = json.loads(line)
                        kind, t = o.pop("type"), int(o["t"])
                    except (ValueError, KeyError, TypeError, AttributeError):
                        continue                    # e.g. a line cut short by a power cut
                    if kind == "reading" and "mgdl" in o:
                        readings[t] = o
                    elif kind == "bloodtest" and "mgdl" in o:
                        tests[t] = o
                    elif kind == "treatment" and o.get("id"):
                        treatments[o["id"]] = o
                    elif kind == "treatment-deleted" and o.get("id"):
                        treatments[o["id"]] = None
        except OSError:
            pass
        return readings, treatments, tests

    def merged(self, hist):
        """The live 48 hours plus the loaded archive months (the live data wins), sorted by time."""
        if not self.months:
            return hist
        key = (self.version, len(hist["readings"]), hist["readings"][-1]["t"] if hist["readings"] else 0,
               len(hist["treatments"]))
        if key == self._key:
            return self._merged
        readings, treatments, tests = {}, {}, {}
        for ym in sorted(self.months):
            r, tr, b = self.months[ym]
            readings.update(r)
            tests.update(b)
            for tid, v in tr.items():
                if v is None:
                    treatments.pop(tid, None)
                else:
                    treatments[tid] = v
        readings.update({r["t"]: r for r in hist["readings"]})
        tests.update({b["t"]: b for b in hist["bloodtests"]})
        treatments.update({t["id"]: t for t in hist["treatments"]})
        by_t = lambda x: x["t"]
        self._merged = {"readings": sorted(readings.values(), key=by_t),
                        "treatments": sorted(treatments.values(), key=by_t),
                        "bloodtests": sorted(tests.values(), key=by_t)}
        self._key = key
        return self._merged


class GraphWindow:
    def __init__(self, app):
        tk = app.tk
        self.app = app
        self.archive = ArchiveCache()                   # scroll back past 48 hours
        self.archive.scan(app.settings.data_dir())
        graph.set_reach(self.archive.reach_ms(time.time() * 1000))
        app.view = {"span_hours": float(app.settings["graph_hours"]), "offset_ms": 0}
        self.top = tk.Toplevel(app.root)
        self.top.title("xDrip+ — history")
        self.top.configure(bg="#1c1c1f")
        self.top.minsize(320, 160)
        try:
            self.top.geometry(app.settings["graph_geometry"])
        except tk.TclError:
            self.top.geometry("760x330")
        self.canvas = tk.Canvas(self.top, bg="#1c1c1f", highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        bottom = tk.Frame(self.top, bg="#1c1c1f")
        bottom.pack(fill="x", padx=6, pady=(0, 3))
        self.status = tk.Label(bottom, text="", bg="#1c1c1f", fg="#999999", anchor="w", font=("Segoe UI", 9))
        self.status.pack(side="left", fill="x")
        # details of a clicked item: its own line under the status line, wrapped to the window width
        self.event = tk.Label(self.top, text="", bg="#1c1c1f", fg="#ffffff", anchor="w", justify="left",
                              font=("Segoe UI", 9, "bold"))
        self._event_shown = False
        self.targets = []
        self.selected = None
        self.selected_label = ""
        self._drag = None
        self.photo = None
        self._pending = None
        self._geo_save = None
        self.canvas.bind("<Configure>", lambda e: self.redraw())
        self.canvas.bind("<MouseWheel>", self._wheel)                  # Windows / macOS
        self.canvas.bind("<Shift-MouseWheel>", lambda e: self._wheel(e, shift=True))
        self.canvas.bind("<Button-4>", lambda e: self._wheel(e, delta=120))   # Linux (testing)
        self.canvas.bind("<Button-5>", lambda e: self._wheel(e, delta=-120))
        self.canvas.bind("<Button-2>", lambda e: app.set_view({"span_hours": float(app.settings["graph_max_hours"]),
                                                               "offset_ms": 0}))
        # left button: drag to move through time, or click an item to see its exact time
        self.canvas.bind("<ButtonPress-1>", self._press)
        self.canvas.bind("<B1-Motion>", self._motion)
        self.canvas.bind("<ButtonRelease-1>", self._release)
        self.top.bind("<Configure>", self._moved)
        self.top.protocol("WM_DELETE_WINDOW", self.close)

    def _wheel(self, e, shift=False, delta=None):
        d = delta if delta is not None else e.delta
        steps = -d / 120.0                                   # wheel up (positive delta) = zoom in
        if shift or (e.state & 0x0001):
            self.app.set_view(graph.pan_view(self.app.view, steps * 0.15 * -1))
        else:
            self.app.set_view(graph.zoom_view(self.app.view, self.canvas.winfo_width(),
                                              self.canvas.winfo_height(), e.x, 1.2 ** steps))

    def _press(self, e):
        self._drag = {"x": e.x, "y": e.y, "view": self.app.view, "moved": False}

    def _motion(self, e):
        if not self._drag:
            return
        dx = e.x - self._drag["x"]
        if abs(dx) > 4:
            if not self._drag["moved"]:
                self.canvas.configure(cursor="fleur")
            self._drag["moved"] = True
        if self._drag["moved"]:
            self.app.set_view(graph.pan_view_pixels(self._drag["view"], self.canvas.winfo_width(),
                                                    self.canvas.winfo_height(), dx))

    def _release(self, e):
        d, self._drag = self._drag, None
        self.canvas.configure(cursor="")
        if d and not d["moved"]:
            hit = graph.hit_test(self.targets, d["x"], d["y"])
            self.selected = hit["key"] if hit else None
            self.selected_label = hit["label"] if hit else ""
            self.redraw()

    def _moved(self, e):
        if e.widget is not self.top:
            return
        if self._geo_save:
            self.top.after_cancel(self._geo_save)

        def save():
            self._geo_save = None
            self.app.settings["graph_geometry"] = self.top.geometry()
            self.app.settings.save()
        self._geo_save = self.top.after(600, save)

    def redraw(self):
        if self._pending is None:
            self._pending = self.top.after(30, self._draw)

    def _draw(self):
        from PIL import ImageTk
        self._pending = None
        w, h = self.canvas.winfo_width(), self.canvas.winfo_height()
        if w < 20 or h < 20:
            return
        _, hist, _ = self.app.collector.snapshot()
        now = time.time() * 1000
        v = graph.clamp_view(self.app.view["span_hours"], self.app.view["offset_ms"])
        self.archive.ensure(now - v["offset_ms"] - v["span_hours"] * 3600000, now - v["offset_ms"])
        hist = self.archive.merged(hist)
        out = {}
        opts = dict(self.app.settings.graph_opts(), selected=self.selected, status=self.app.status_info())
        img = graph.draw_graph(w, h, hist, opts, now, self.app.view, out=out)
        if self.selected == "status":                    # the clicked dot: keep its text current
            self.selected_label = opts["status"]["text"]
        self.targets = out.get("targets", [])
        in_status = self.app.settings["graph_event_info"] == "status"
        text = self.selected_label if in_status else ""
        self.event.configure(text=text, wraplength=max(200, w - 12))
        if bool(text) != self._event_shown:
            self._event_shown = bool(text)
            if text:
                self.event.pack(fill="x", padx=6, pady=(0, 4))
            else:
                self.event.pack_forget()
        self.photo = ImageTk.PhotoImage(img)
        self.canvas.delete("all")
        self.canvas.create_image(0, 0, image=self.photo, anchor="nw")
        self.status.configure(text="wheel: zoom   drag: move in time   click: details (the dot: connection)   "
                                   "middle click: all 48 h")

    def close(self):
        try:
            self.app.settings["graph_geometry"] = self.top.geometry()
            self.app.settings.save()
        except Exception:
            pass
        self.top.destroy()
        self.app.graph_win = None


class SettingsWindow:
    def __init__(self, app):
        import tkinter as tk
        from tkinter import ttk
        self.tk, self.ttk, self.app = tk, ttk, app
        s = app.settings
        top = self.top = tk.Toplevel(app.root)
        top.title("%s settings" % APP_NAME)
        top.protocol("WM_DELETE_WINDOW", self.close)
        nb = ttk.Notebook(top)
        nb.pack(fill="both", expand=True, padx=8, pady=8)

        # ---------------- collector
        c = ttk.Frame(nb, padding=10)
        nb.add(c, text="Collector")
        srcrow = ttk.Frame(c)
        srcrow.grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 6))
        ttk.Label(srcrow, text="Read readings from:", font=("Segoe UI", 10, "bold")).pack(side="left", padx=(0, 8))
        self.src_var = tk.StringVar(value=s["data_source"])
        for val, text in (("xdrip-cloud", "xDrip+ Cloud Sync"), ("nightscout", "Nightscout")):
            ttk.Radiobutton(srcrow, text=text, value=val, variable=self.src_var,
                            command=self.change_source).pack(side="left", padx=4)

        # xDrip+ Cloud Sync
        xf = self.xdrip_frame = ttk.LabelFrame(c, text="xDrip+ Cloud Sync", padding=8)
        xf.grid(row=1, column=0, columnspan=3, sticky="we")
        ttk.Label(xf, wraplength=460, justify="left", text=(
            "On your master phone: xDrip+ › Settings › xDrip+ Sync Settings, tick \"Use xDrip+ Cloud\". "
            "Then paste the Handset Group Security Sync Key below, or the text from scanning "
            "Settings › Show Settings QR codes › xDrip+ security key settings only (starts with xdpref:), "
            "or load a screenshot of that QR code. The key is kept in Windows Credential Manager.")
        ).grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 6))
        self.key_var = tk.StringVar()
        ttk.Entry(xf, textvariable=self.key_var, show="•", width=40).grid(row=1, column=0, sticky="we")
        ttk.Button(xf, text="Save key", command=self.save_key).grid(row=1, column=1, padx=4)
        ttk.Button(xf, text="QR screenshot…", command=self.load_qr).grid(row=1, column=2)
        self.key_status = ttk.Label(xf, text="")
        self.key_status.grid(row=2, column=0, sticky="w", pady=4)
        ttk.Button(xf, text="Remove key", command=self.remove_key).grid(row=2, column=1, columnspan=2, sticky="e")
        self.active = self._check(xf, "Active: appear in xDrip+ followers list (default: passive, sends nothing)",
                                  "active", 3, restart=True)
        ttk.Label(xf, text="Name shown in xDrip+ when active").grid(row=4, column=0, sticky="w")
        self.name_var = tk.StringVar(value=s["rollcall_name"])
        ttk.Entry(xf, textvariable=self.name_var, width=24).grid(row=4, column=1, sticky="we")
        ttk.Button(xf, text="Apply name", command=self.apply_name).grid(row=4, column=2, sticky="e")
        self._check(xf, "When active: fetch missed readings from the phone (up to 24 h; needs "
                        "\"Be master for followers\" on the phone)", "request_backfill", 5, restart=True)

        # Nightscout
        nf = self.ns_frame = ttk.LabelFrame(c, text="Nightscout", padding=8)
        nf.grid(row=1, column=0, columnspan=3, sticky="we")
        ttk.Label(nf, wraplength=460, justify="left", text=(
            "Your Nightscout address, plus an access token. To make one: open your Nightscout site › "
            "Admin Tools › add a subject with the role \"readable\" and copy its token. Your API secret works "
            "too, but a read-only token is safer. Leave the token empty if your site can be read without one. "
            "Readings are checked every minute; insulin and carbs every 5 minutes.")
        ).grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 6))
        ttk.Label(nf, text="Address").grid(row=1, column=0, sticky="w")
        self.ns_url_var = tk.StringVar(value=s["nightscout_url"])
        ttk.Entry(nf, textvariable=self.ns_url_var, width=40).grid(row=2, column=0, sticky="we")
        ttk.Button(nf, text="Apply address", command=self.apply_ns_url).grid(row=2, column=1, columnspan=2, padx=4, sticky="e")
        ttk.Label(nf, text="Access token or API secret").grid(row=3, column=0, sticky="w", pady=(6, 0))
        self.ns_secret_var = tk.StringVar()
        ttk.Entry(nf, textvariable=self.ns_secret_var, show="•", width=40).grid(row=4, column=0, sticky="we")
        ttk.Button(nf, text="Save", command=self.save_ns_secret).grid(row=4, column=1, padx=4)
        ttk.Button(nf, text="Remove", command=self.remove_ns_secret).grid(row=4, column=2)
        self.ns_status = ttk.Label(nf, text="")
        self.ns_status.grid(row=5, column=0, columnspan=3, sticky="w", pady=4)
        self._show_source()

        ttk.Separator(c).grid(row=8, column=0, columnspan=3, sticky="we", pady=8)
        ttk.Label(c, text="Data folder (latest.json, history.json for 48 h, collector.log)").grid(row=9, column=0, columnspan=3, sticky="w")
        self.dir_label = ttk.Label(c, text=s.data_dir(), foreground="#555")
        self.dir_label.grid(row=10, column=0, sticky="w")
        ttk.Button(c, text="Change…", command=self.choose_dir).grid(row=10, column=1)
        ttk.Button(c, text="Open", command=app.open_data_folder).grid(row=10, column=2)
        self._check(c, "Keep every reading (monthly files in the archive folder, never deleted)",
                    "keep_all_history", 11, restart=True)
        ttk.Separator(c).grid(row=12, column=0, columnspan=3, sticky="we", pady=8)
        self._check(c, "Start with Windows", "start_with_windows", 13,
                    after=lambda v: set_start_with_windows(v))
        self.status = ttk.Label(c, text=app.status_text(), foreground="#555", wraplength=460)
        self.status.grid(row=14, column=0, columnspan=3, sticky="w", pady=(8, 0))

        # ---------------- display
        d = ttk.Frame(nb, padding=10)
        nb.add(d, text="Display")
        self._check(d, "Tray icon", "show_tray", 0, after=lambda v: self._tray(v))
        self._check(d, "Floating widget (drag it anywhere; right click for a menu)", "show_widget", 1,
                    after=lambda v: self._widget(v))
        self._spin(d, "Widget text size", "widget_font_size", 2, 8, 40, 1, rebuild_widget=True)
        self._spin(d, "Widget opacity (0.3–1)", "widget_opacity", 3, 0.3, 1.0, 0.05, rebuild_widget=True)
        ttk.Separator(d).grid(row=4, column=0, columnspan=4, sticky="we", pady=8)
        unitrow = ttk.Frame(d)
        unitrow.grid(row=5, column=0, columnspan=4, sticky="w")
        ttk.Label(unitrow, text="Glucose units:").pack(side="left", padx=(0, 8))
        self.units_var = tk.StringVar(value=s["units"])
        for val, text in (("mmol", "mmol/L"), ("mgdl", "mg/dL")):
            ttk.Radiobutton(unitrow, text=text, value=val, variable=self.units_var,
                            command=self.change_units).pack(side="left", padx=4)
        self.limit_vars = {}
        self._limit(d, "Low below", "low_mmol", 6, 2.0, 15.0, row_offset=0)
        self._limit(d, "High above", "high_mmol", 6, 5.0, 30.0, row_offset=1)
        ttk.Separator(d).grid(row=8, column=0, columnspan=4, sticky="we", pady=8)
        self._check(d, "Same colour for arrow (combine value and arrow colours)", "arrow_same_as_value", 9,
                    after=lambda v: self._arrow_state())
        ttk.Label(d, text="Value").grid(row=10, column=1)
        ttk.Label(d, text="Arrow").grid(row=10, column=2)
        self.arrow_buttons = []
        for i, (rid, title) in enumerate((("low", "Low"), ("in", "In range"), ("high", "High"))):
            ttk.Label(d, text=title).grid(row=11 + i, column=0, sticky="w")
            self._color(d, "value_color_" + rid, 11 + i, 1)
            self.arrow_buttons.append(self._color(d, "arrow_color_" + rid, 11 + i, 2))
        self._arrow_state()
        ttk.Separator(d).grid(row=14, column=0, columnspan=4, sticky="we", pady=8)
        self._spin(d, "Stale after (minutes)", "stale_minutes", 15, 5, 120, 1)
        ttk.Label(d, text="Stale colour").grid(row=16, column=0, sticky="w")
        self._color(d, "stale_color", 16, 1)

        # ---------------- graph
        g = ttk.Frame(nb, padding=10)
        nb.add(g, text="Graph")
        self._check(g, "Draw a line through the readings", "graph_show_line", 0)
        self._check(g, "Smooth curve (never goes above or below the actual readings)", "graph_smooth", 1)
        self._spin(g, "Line width", "graph_line_width", 2, 1.0, 6.0, 0.5)
        ttk.Label(g, text="Line colour").grid(row=3, column=0, sticky="w")
        mode = tk.StringVar(value="By range" if s["graph_line_color_mode"] == "range" else "One colour")
        cb = ttk.Combobox(g, textvariable=mode, values=["By range", "One colour"], state="readonly", width=12)
        cb.grid(row=3, column=1, sticky="w")
        cb.bind("<<ComboboxSelected>>", lambda e: self._set("graph_line_color_mode",
                                                            "range" if mode.get() == "By range" else "single"))
        ttk.Label(g, text="Single line colour").grid(row=4, column=0, sticky="w")
        self._color(g, "graph_line_color", 4, 1)
        self._check(g, "Show a dot for every reading (always shown when the line is off)", "graph_show_dots", 5)
        self._spin(g, "A gap is readings more than (minutes) apart", "graph_gap_minutes", 6, 6, 120, 1)
        self._check(g, "Fill gaps with a straight line (nothing is guessed; click it to see how long)",
                    "graph_fill_gaps", 7)
        ttk.Label(g, text="Gap line colour").grid(row=8, column=0, sticky="w")
        self._color(g, "graph_gap_color", 8, 1)
        self._spin(g, "Widest view in hours (scroll out further to go back in time)", "graph_max_hours", 9, 6, 336, 6)
        ttk.Button(g, text="Show the latest",
                   command=lambda: app.set_view({"span_hours": float(s["graph_max_hours"]), "offset_ms": 0})
                   ).grid(row=9, column=2, sticky="e", pady=8)
        ttk.Label(g, text="Details of a clicked item").grid(row=10, column=0, sticky="w")
        info = tk.StringVar(value="Small popup next to it" if s["graph_event_info"] != "status" else "In the line at the bottom")
        icb = ttk.Combobox(g, textvariable=info, values=["Small popup next to it", "In the line at the bottom"],
                           state="readonly", width=24)
        icb.grid(row=10, column=1, columnspan=2, sticky="w")
        icb.bind("<<ComboboxSelected>>", lambda e: self._set("graph_event_info",
                                                             "status" if info.get() == "In the line at the bottom" else "popup"))
        ttk.Label(g, text="On the graph: mouse wheel zooms (remembered); drag, or Shift + wheel, moves back and forward "
                          "in time; middle click shows all 48 hours; click a reading, insulin, carbs or finger-stick to "
                          "see its exact time, or a gap line to see how long the gap was.", wraplength=460,
                  foreground="#555").grid(row=11, column=0, columnspan=3, sticky="w")
        # ---------------- about
        a = ttk.Frame(nb, padding=14)
        nb.add(a, text="About")
        self._about(a)

        ttk.Label(top, text="%s %s · Not a medical device: rely on xDrip+ for alarms." % (APP_NAME, VERSION),
                  foreground="#777").pack(pady=(0, 8))
        self._key_status()

    # ---- helpers
    def _set(self, key, value):
        self.app.settings[key] = value
        self.app.settings.save()
        self.app.refresh()

    def _check(self, parent, text, key, row, restart=False, after=None):
        var = self.tk.BooleanVar(value=bool(self.app.settings[key]))

        def changed():
            self._set(key, var.get())
            if after:
                try:
                    after(var.get())
                except Exception as e:
                    from tkinter import messagebox
                    messagebox.showerror(APP_NAME, str(e), parent=self.top)
            if restart:
                self.app.collector.restart()
        self.ttk.Checkbutton(parent, text=text, variable=var, command=changed).grid(
            row=row, column=0, columnspan=3, sticky="w", pady=1)
        return var

    def _spin(self, parent, text, key, row, lo, hi, inc, rebuild_widget=False):
        self.ttk.Label(parent, text=text).grid(row=row, column=0, sticky="w")
        is_int = isinstance(DEFAULTS[key], int) and not isinstance(DEFAULTS[key], bool)
        var = self.tk.StringVar(value=str(self.app.settings[key]))

        def changed(*_):
            try:
                v = int(float(var.get())) if is_int else round(float(var.get()), 2)
            except ValueError:
                return
            v = max(lo, min(hi, v))
            self._set(key, v)
            if rebuild_widget and self.app.widget:
                self.app.widget.destroy()
                self.app.widget = None
                self.app.show_widget()
        sp = self.ttk.Spinbox(parent, from_=lo, to=hi, increment=inc, textvariable=var, width=8, command=changed)
        sp.grid(row=row, column=1, sticky="w")
        sp.bind("<FocusOut>", changed)
        sp.bind("<Return>", changed)

    def _color(self, parent, key, row, column):
        from tkinter import colorchooser
        btn = self.tk.Button(parent, width=4, bg=self.app.settings[key], activebackground=self.app.settings[key],
                             relief="groove")

        def pick():
            rgb, hx = colorchooser.askcolor(color=self.app.settings[key], parent=self.top)
            if hx:
                self._set(key, hx)
                btn.configure(bg=hx, activebackground=hx)
        btn.configure(command=pick)
        btn.grid(row=row, column=column, padx=4, pady=2)
        return btn

    def _about(self, a):
        import webbrowser
        tk, ttk = self.tk, self.ttk
        repo = "https://github.com/Electrik-rich546456/xdrip-gnome-topbar"
        ttk.Label(a, text=APP_NAME, font=("Segoe UI", 16, "bold")).grid(row=0, column=0, columnspan=2, sticky="w")
        ttk.Label(a, text="Version %s" % VERSION, foreground="#555").grid(row=1, column=0, columnspan=2, sticky="w")
        ttk.Label(a, wraplength=470, justify="left", text=(
            "Your latest xDrip+ glucose reading in the Windows tray and a floating widget, with a zoomable "
            "48-hour graph. Reads from xDrip+ Cloud Sync or a Nightscout site.")
        ).grid(row=2, column=0, columnspan=2, sticky="w", pady=(6, 10))

        details = (("Version", VERSION),
                   ("Settings file", SETTINGS_PATH),
                   ("Data folder", self.app.settings.data_dir()),
                   ("Sync key / token", "Windows Credential Manager › xdrip-topbar"),
                   ("Licence", "GNU General Public License v3.0"))
        for i, (k, v) in enumerate(details):
            ttk.Label(a, text=k, foreground="#555").grid(row=3 + i, column=0, sticky="nw", padx=(0, 12))
            e = ttk.Entry(a, width=52)                       # read-only but selectable, so paths can be copied
            e.insert(0, v)
            e.configure(state="readonly")
            e.grid(row=3 + i, column=1, sticky="we", pady=1)

        def link(row, text, url):
            lab = tk.Label(a, text=text, fg="#0b62c4", cursor="hand2", font=("Segoe UI", 9, "underline"))
            lab.grid(row=row, column=0, columnspan=2, sticky="w", pady=1)
            lab.bind("<Button-1>", lambda e: webbrowser.open(url))
        ttk.Label(a, text="Links", font=("Segoe UI", 10, "bold")).grid(row=9, column=0, columnspan=2, sticky="w", pady=(12, 2))
        link(10, "Instructions and source code", repo + "/blob/windows/README.md")
        link(11, "Releases: check for a newer version", repo + "/releases?q=windows&expanded=true")
        link(12, "Report a problem or suggest something (GitHub issues)", repo + "/issues")
        link(13, "Ubuntu / Linux version (xDrip+ Top Bar)", repo)
        link(14, "xDrip+ (NightscoutFoundation/xDrip)", "https://github.com/NightscoutFoundation/xDrip")
        ttk.Label(a, wraplength=470, justify="left", foreground="#555", text=(
            "Made by Electrik-rich546456. Cloud Sync details come from the open-source xDrip+ app (GPL-3.0). "
            "Not affiliated with the xDrip+ or Nightscout projects.\n\n"
            "Not a medical device. This is a convenience display: don't base treatment decisions on it, and rely on "
            "xDrip+ itself for alarms. Readings can be late, missing or wrong.")
        ).grid(row=15, column=0, columnspan=2, sticky="w", pady=(12, 0))

    def _limit(self, parent, text, key, row, lo_mmol, hi_mmol, row_offset=0):
        """A limit shown and edited in the chosen units (stored in mmol/L)."""
        lab = self.ttk.Label(parent, text="")
        lab.grid(row=row + row_offset, column=0, sticky="w")
        var = self.tk.StringVar()
        sp = self.ttk.Spinbox(parent, textvariable=var, width=8)
        sp.grid(row=row + row_offset, column=1, sticky="w")

        def load():
            mg = self.app.settings["units"] == "mgdl"
            k = col.MGDL_PER_MMOL if mg else 1.0
            lab.configure(text="%s (%s)" % (text, "mg/dL" if mg else "mmol/L"))
            sp.configure(from_=round(lo_mmol * k), to=round(hi_mmol * k), increment=1 if mg else 0.1)
            var.set(graph.fmt_glucose(float(self.app.settings[key]), self.app.settings["units"]))

        def changed(*_):
            try:
                v = float(var.get())
            except ValueError:
                return
            k = col.MGDL_PER_MMOL if self.app.settings["units"] == "mgdl" else 1.0
            mmol = round(max(lo_mmol, min(hi_mmol, v / k)), 2)
            self._set(key, mmol)
        sp.configure(command=changed)
        sp.bind("<FocusOut>", changed)
        sp.bind("<Return>", changed)
        self.limit_vars[key] = load
        load()

    def change_units(self):
        self._set("units", self.units_var.get())
        for load in self.limit_vars.values():
            load()

    def _show_source(self):
        if self.app.settings["data_source"] == "nightscout":
            self.xdrip_frame.grid_remove()
            self.ns_frame.grid()
        else:
            self.ns_frame.grid_remove()
            self.xdrip_frame.grid()
        self._key_status()

    def change_source(self):
        self._set("data_source", self.src_var.get())
        self._show_source()
        self.app.collector.restart()

    def apply_ns_url(self):
        self._set("nightscout_url", self.ns_url_var.get().strip())
        self.app.collector.restart()
        self._key_status()

    def save_ns_secret(self):
        from tkinter import messagebox
        v = self.ns_secret_var.get().strip()
        self.ns_secret_var.set("")
        if not v:
            return
        try:
            set_ns_secret(v)
        except Exception as e:
            messagebox.showerror(APP_NAME, "Could not save to Credential Manager: %s" % e, parent=self.top)
            return
        self.app.collector.restart()
        self._key_status()

    def remove_ns_secret(self):
        clear_ns_secret()
        self.app.collector.restart()
        self._key_status()

    def _arrow_state(self):
        state = "disabled" if self.app.settings["arrow_same_as_value"] else "normal"
        for b in getattr(self, "arrow_buttons", []):
            b.configure(state=state)

    def _tray(self, on):
        if on:
            self.app.start_tray()
        else:
            self.app.stop_tray()
            self.app.show_widget()                        # never leave the app with nothing on screen

    def _widget(self, on):
        if on and not self.app.widget:
            self.app.show_widget()
        elif not on and self.app.widget:
            if not self.app.tray:
                self.app.start_tray()
                self.app.settings["show_tray"] = True
            self.app.widget.destroy()
            self.app.widget = None

    def _key_status(self):
        if not hasattr(self, "status"):
            return
        self.key_status.configure(text="A key is saved" if get_key() else "No key saved yet")
        self.ns_status.configure(text="A token / API secret is saved" if get_ns_secret()
                                 else "No token saved (fine if your site is readable without one)")
        self.status.configure(text=self.app.status_text())

    def _use_text(self, text):
        from tkinter import messagebox
        text = (text or "").strip()
        try:
            key = sync_key_from_qr_text(text) or text
        except Exception as e:
            messagebox.showerror(APP_NAME, "QR code: %s" % e, parent=self.top)
            return
        if not key:
            return
        try:
            set_key(key)
        except Exception as e:
            messagebox.showerror(APP_NAME, "Could not save to Credential Manager: %s" % e, parent=self.top)
            return
        warn = "\n\nWarning: xDrip+ keys are usually longer than 16 characters." if len(key) <= 16 else ""
        messagebox.showinfo(APP_NAME, "Sync key saved.%s" % warn, parent=self.top)
        self.app.collector.restart()
        self._key_status()

    def save_key(self):
        text = self.key_var.get()
        self.key_var.set("")
        self._use_text(text)

    def load_qr(self):
        from tkinter import filedialog, messagebox
        path = filedialog.askopenfilename(parent=self.top, title="Screenshot of the xDrip+ QR code",
                                          filetypes=[("Images", "*.png *.jpg *.jpeg *.bmp *.webp"), ("All", "*.*")])
        if not path:
            return
        try:
            text = qr_text_from_image(path)
        except ImportError:
            messagebox.showerror(APP_NAME, "QR reading is not available in this build.", parent=self.top)
            return
        except Exception as e:
            messagebox.showerror(APP_NAME, "Could not read the image: %s" % e, parent=self.top)
            return
        if not text:
            messagebox.showerror(APP_NAME, "No xDrip+ settings QR code found in that image.", parent=self.top)
            return
        self._use_text(text)
        messagebox.showinfo(APP_NAME, "Remember to delete the screenshot - it contains your key.", parent=self.top)

    def remove_key(self):
        clear_key()
        self.app.collector.restart()
        self._key_status()

    def apply_name(self):
        self._set("rollcall_name", self.name_var.get().strip() or col.DEFAULT_NAME)
        self.app.collector.restart()

    def choose_dir(self):
        from tkinter import filedialog
        d = filedialog.askdirectory(parent=self.top, initialdir=self.app.settings.data_dir())
        if d:
            self._set("data_dir", d)
            self.dir_label.configure(text=self.app.settings.data_dir())
            self.app.collector.restart()

    def close(self):
        self.top.destroy()
        self.app.settings_win = None


# ============================================================================ self test (used by CI)
def selftest(out_path=None):
    lines = []
    ok = True

    def check(cond, text):
        nonlocal ok
        lines.append(("ok   " if cond else "FAIL ") + text)
        ok = ok and bool(cond)

    for mod in ("tkinter", "PIL.ImageTk", "pystray", "keyring", "cryptography", "zxingcpp"):
        try:
            __import__(mod)
            check(True, "import %s" % mod)
        except Exception as e:
            check(False, "import %s (%s)" % (mod, e))

    try:
        import pystray
        cls = make_tray_icon_class()
        ok_cls = issubclass(cls, pystray.Icon)
        if IS_WINDOWS:
            from pystray._util import win32 as pw
            ok_cls = ok_cls and cls.TRAY_ID == 0 and hasattr(pw, "NIM_MODIFY") and hasattr(pw, "NOTIFYICONDATAW") \
                and "uID" in [f[0] for f in pw.NOTIFYICONDATAW._fields_]
        check(ok_cls, "tray icon class that re-adds a lost icon")
    except Exception as e:
        check(False, "tray icon class (%s)" % e)

    key = "this-is-a-test-sync-key-1234567890"
    j = json.dumps({"custom_sync_key": key, "use_custom_sync_key": "true"})
    qr = "xdpref:" + base64.b64encode(zlib.compress(j.encode())).decode().rstrip("=")
    check(sync_key_from_qr_text(qr) == key, "sync key from QR text")
    check(sync_key_from_qr_text(key) is None, "plain key passes through")

    now = int(time.time() * 1000)
    hist = {"readings": [{"t": now - i * 300000, "mgdl": 110 + 40 * ((i % 24) / 24)} for i in range(575, -1, -1)],
            "treatments": [{"t": now - 3600000, "insulin": 4, "carbs": 30}], "bloodtests": []}
    img = graph.draw_graph(760, 330, hist, Settings(os.devnull).graph_opts(), now)
    check(img.size == (760, 330), "graph renders")
    if out_path:
        img.save(os.path.splitext(out_path)[0] + "_graph.png")

    folder = os.path.join(_localdata(), "xdrip-topbar-selftest")
    os.makedirs(folder, exist_ok=True)
    st = col.Store(folder, False, None)
    st.handle({"action": "bgs", "readings": [col.make_reading(now, 120.0, 0.0)], "bloodtests": [], "text": None, "json": None})
    check(os.path.exists(os.path.join(folder, "history.json")), "collector store writes history.json")
    check(col.take_lock(folder, takeover=False) is not None, "data folder lock")

    lines.append("SELF TEST " + ("PASSED" if ok else "FAILED"))
    text = "\n".join(lines)
    if out_path:
        with open(out_path, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
    else:
        print(text)
    return 0 if ok else 1


# ============================================================================ screenshots (used by CI)
class DemoCollector:
    """Made-up readings for screenshots: no network, nothing saved."""
    problem = None

    def __init__(self):
        import math
        now = int(time.time() * 1000)
        readings, v = [], 7.0
        for i in range(48 * 12, -1, -1):
            t = now - i * 300000
            h = time.localtime(t / 1000).tm_hour + time.localtime(t / 1000).tm_min / 60
            meal = sum(math.exp(-((h - m - 1) ** 2) / 0.8) * 5.5 for m in (8, 13, 19))
            v += ((6 + meal) - v) * 0.15
            if now - 30 * 3600000 < t < now - 29.2 * 3600000:
                continue                                         # a gap, like a phone out of range
            dip = 2.7 * math.exp(-((h - 3.6) ** 2) / 0.35)            # an overnight low
            mg = max(2.6, v - dip) * col.MGDL_PER_MMOL
            readings.append({"t": t, "mgdl": round(mg, 1), "mmol": round(mg / col.MGDL_PER_MMOL, 2),
                             "slope": 0.3, "trend": "Flat"})
        readings[-1]["trend"] = "DoubleUp"                        # shows the double arrow in the screenshots
        readings[-1]["t"] = now - 3 * 60000
        tr = []
        for day in (0, 1):
            for hr, ins, carbs in ((8, 5, 45), (13, 6, 60), (19, 7, 70)):
                t = now - day * 86400000
                lt = time.localtime(t / 1000)
                t = int(time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, hr, 0, 0, 0, 0, -1)) * 1000)
                if now - 48 * 3600000 < t < now:
                    tr.append({"id": "i%d%d" % (day, hr), "t": t, "insulin": ins, "carbs": 0})
                    tr.append({"id": "c%d%d" % (day, hr), "t": t + 600000, "insulin": 0, "carbs": carbs})
        self.hist = {"readings": readings, "treatments": sorted(tr, key=lambda x: x["t"]),
                     "bloodtests": [{"t": now - 20 * 3600000, "mgdl": 126.0, "mmol": 7.0}]}
        self.status = {"connected": True, "source": "xdrip-cloud", "active": False, "name": None,
                       "last_message_ms": now - 3 * 60000}

    def start(self):
        pass

    def stop(self):
        pass

    def restart(self):
        pass

    def snapshot(self):
        return self.hist["readings"][-1], self.hist, self.status


def screenshots(out_dir):
    """Opens the real windows with made-up data and saves a PNG of each one."""
    import tempfile
    from PIL import ImageGrab
    os.makedirs(out_dir, exist_ok=True)
    tmp = tempfile.mkdtemp()
    settings = Settings(os.path.join(tmp, "settings.json"))
    settings["data_dir"] = os.path.join(tmp, "data")
    settings["show_tray"] = False
    settings["widget_x"], settings["widget_y"] = 60, 60
    settings["widget_font_size"] = 18
    settings["graph_geometry"] = "820x360+60+170"
    app = App(settings, DemoCollector())
    app.collector.on_change = lambda: None
    root = app.root
    shots = []

    def grab(win, name, pad=0):
        win.update_idletasks()
        win.update()
        x, y = win.winfo_rootx() - pad, win.winfo_rooty() - pad
        w, h = win.winfo_width() + 2 * pad, win.winfo_height() + 2 * pad
        ImageGrab.grab(bbox=(x, y, x + w, y + h), all_screens=True).save(os.path.join(out_dir, name))
        shots.append(name)

    def frame_of(win):
        """Outer window including the title bar (Windows only), else the client area."""
        if IS_WINDOWS:
            try:
                import ctypes
                from ctypes import wintypes
                hwnd = ctypes.windll.user32.GetParent(win.winfo_id())
                r = wintypes.RECT()
                ctypes.windll.dwmapi.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(r), ctypes.sizeof(r))
                return (r.left, r.top, r.right, r.bottom)
            except Exception:
                pass
        return (win.winfo_rootx(), win.winfo_rooty(),
                win.winfo_rootx() + win.winfo_width(), win.winfo_rooty() + win.winfo_height())

    def grab_frame(win, name):
        win.update_idletasks()
        win.update()
        ImageGrab.grab(bbox=frame_of(win), all_screens=True).save(os.path.join(out_dir, name))
        shots.append(name)

    steps = []

    def step(fn, delay=900):
        steps.append((fn, delay))

    def run_next():
        if not steps:
            with open(os.path.join(out_dir, "index.txt"), "w") as fh:
                fh.write("\n".join(shots) + "\n")
            root.destroy()
            return
        fn, delay = steps.pop(0)
        try:
            fn()
        except Exception as e:
            print("screenshot step failed: %s" % e)
        root.after(delay, run_next)

    # tray icon: the exact image the tray shows, enlarged so it can be seen
    def tray():
        for name, units in (("tray-icon.png", "mmol"), ("tray-icon-mgdl.png", "mgdl")):
            settings["units"] = units
            img = app.tray_image(app.current()).resize((128, 128))
            img.save(os.path.join(out_dir, name))
            shots.append(name)
        settings["units"] = "mmol"
        app.tray_image(None).resize((128, 128)).save(os.path.join(out_dir, "tray-icon-waiting.png"))
        shots.append("tray-icon-waiting.png")

    step(tray, 100)
    step(app.show_widget, 1200)
    step(lambda: grab(app.widget.top, "widget.png", pad=0))
    step(app.toggle_graph, 1500)
    step(lambda: grab_frame(app.graph_win.top, "graph.png"))

    def zoom():
        app.set_view({"span_hours": 8.0, "offset_ms": 0})
    step(zoom, 1200)
    step(lambda: grab_frame(app.graph_win.top, "graph-zoomed.png"))

    def click_insulin():                                         # what clicking an item shows
        gw = app.graph_win
        hit = next((t for t in reversed(gw.targets) if t["kind"] == "insulin"), None) or \
            next((t for t in reversed(gw.targets) if t["kind"] == "reading"), None)
        if hit:
            gw.selected, gw.selected_label = hit["key"], hit["label"]
            gw.redraw()
    step(click_insulin, 1200)
    step(lambda: grab_frame(app.graph_win.top, "graph-details.png"))

    def unselect():
        app.graph_win.selected, app.graph_win.selected_label = None, ""
    step(unselect, 200)

    def mgdl():
        settings["units"] = "mgdl"
        app.set_view({"span_hours": 48.0, "offset_ms": 0})
        app.refresh()
    step(mgdl, 1200)
    step(lambda: grab_frame(app.graph_win.top, "graph-mgdl.png"))
    step(lambda: grab(app.widget.top, "widget-mgdl.png"))

    def to_mmol():
        settings["units"] = "mmol"
        app.refresh()
        app.graph_win.close()
        app.widget.top.geometry("+700+600")                      # out of the way of the settings window
        app.open_settings()
        app.settings_win.top.geometry("+60+60")
    step(to_mmol, 1500)

    def tab(i, name):
        def f():
            nb = [w for w in app.settings_win.top.winfo_children() if w.winfo_class() == "TNotebook"][0]
            nb.select(i)
        step(f, 900)
        step(lambda: grab_frame(app.settings_win.top, name))
    tab(0, "settings-collector.png")

    def ns():
        app.settings_win.src_var.set("nightscout")
        settings["data_source"] = "nightscout"
        app.settings_win._show_source()
    step(ns, 900)
    step(lambda: grab_frame(app.settings_win.top, "settings-nightscout.png"))

    def back():
        app.settings_win.src_var.set("xdrip-cloud")
        settings["data_source"] = "xdrip-cloud"
        app.settings_win._show_source()
    step(back, 300)
    tab(1, "settings-display.png")
    tab(2, "settings-graph.png")
    tab(3, "settings-about.png")

    root.after(800, run_next)
    root.mainloop()
    print("saved: %s" % ", ".join(shots))
    return 0


def main():
    if "--screenshots" in sys.argv:
        if IS_WINDOWS:
            try:
                import ctypes
                ctypes.windll.shcore.SetProcessDpiAwareness(1)
            except Exception:
                pass
        sys.exit(screenshots(sys.argv[sys.argv.index("--screenshots") + 1]))
    if "--selftest" in sys.argv:
        i = sys.argv.index("--selftest")
        out = sys.argv[i + 1] if len(sys.argv) > i + 1 else None
        sys.exit(selftest(out))
    if IS_WINDOWS:
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)         # crisp text on high-DPI screens
        except Exception:
            pass
    # a windowed .exe has no console: send the collector's log to collector.log in the data folder
    if sys.stdout is None or getattr(sys, "frozen", False):
        try:
            folder = Settings().data_dir()
            os.makedirs(folder, exist_ok=True)
            fh = open(os.path.join(folder, "collector.log"), "a", encoding="utf-8", buffering=1)
            sys.stdout = sys.stderr = fh
        except OSError:
            pass
    App().run()


if __name__ == "__main__":
    main()
