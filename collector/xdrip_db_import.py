#!/usr/bin/env python3
"""
xdrip_db_import.py - bring the history from an xDrip+ database export into the xDrip+ Top Bar.

On the phone: xDrip+ > Settings > Data Source / Import-Export (the "Export Database" item;
it may sit under "Less common settings" depending on the version).  It saves a .zip containing
the database (exportYYYYMMDD-HHMMSS.sqlite).  Copy that .zip to the computer and run:

    python3 xdrip_db_import.py export20261203-190000.zip

What it does
  * reads (never changes) the export: glucose readings, insulin / carbs treatments and valid
    finger-sticks
  * adds everything that is missing to the top bar's archive, one file per month:
        <data folder>/archive/2026-12.jsonl ...   (the same files "Keep every reading" writes)
    Anything already there is skipped, so running it again is safe.
  * restarts the top bar's collector (the extension starts it again by itself within about half a
    minute); on start-up the collector fills gaps in the last 48 hours from the archive, so the
    graph shows the imported readings straight away

The data folder is the one set in the extension (Settings > Collector > Data folder); default
~/.local/share/xdrip-topbar.  On Windows (the tray app) it is %LOCALAPPDATA%\\xdrip-topbar.

Options
  --data-dir PATH     the top bar's data folder, if you changed it
  --since 2026-11-01  only import from this date on
  --dry-run           show what would be imported, write nothing
  --no-restart        don't restart the collector
  --selftest          offline check
Needs only Python 3 (sqlite3 is built in).
"""
import argparse
import datetime
import json
import os
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import xdrip_gnome_collector as col      # noqa: E402  (the collector's own formats)

STATE_VALID, STATE_UNDONE, STATE_OVERWRITTEN = 1, 1 << 3, 1 << 4


def default_data_dir():
    if os.name == "nt":
        return os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "xdrip-topbar")
    try:                                    # the folder chosen in the extension's settings, if any
        out = subprocess.run(["gsettings", "get", "org.gnome.shell.extensions.xdrip-topbar", "data-dir"],
                             capture_output=True, text=True, timeout=5).stdout.strip().strip("'\"")
        if out:
            return os.path.expanduser(out)
    except (OSError, subprocess.SubprocessError):
        pass
    base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return os.path.join(base, "xdrip-topbar")


def open_export(path, tmpdir):
    """The .sqlite inside an xDrip+ export .zip (or the .sqlite itself)."""
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as z:
            names = [n for n in z.namelist() if n.lower().endswith((".sqlite", ".db")) and not n.endswith("/")]
            if not names:
                raise SystemExit("no .sqlite database inside %s" % path)
            name = max(names, key=lambda n: z.getinfo(n).file_size)
            target = os.path.join(tmpdir, "xdrip.sqlite")
            with z.open(name) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)
            return target
    return path


def columns(db, table):
    try:
        return {r[1] for r in db.execute('PRAGMA table_info("%s")' % table)}
    except sqlite3.Error:
        return set()


def read_export(sqlite_path, since_ms=0):
    """(readings, treatments, bloodtests) in the collector's own formats, keyed like its Store."""
    db = sqlite3.connect("file:%s?mode=ro" % sqlite_path, uri=True)
    try:
        readings, treatments, tests = {}, {}, {}
        c = columns(db, "BgReadings")
        if not {"timestamp", "calculated_value"} <= c:
            raise SystemExit("this doesn't look like an xDrip+ database (no BgReadings table)")
        sel = ["timestamp", "calculated_value",
               "calculated_value_slope" if "calculated_value_slope" in c else "NULL",
               "hide_slope" if "hide_slope" in c else "0",
               "raw_data" if "raw_data" in c else "1"]
        rows = db.execute("SELECT %s FROM BgReadings WHERE calculated_value > 0 AND calculated_value < 1000 "
                          "AND timestamp >= ? ORDER BY timestamp" % ", ".join(sel), (since_ms,)).fetchall()
        # like xDrip+'s own graph: leave out readings without raw data, unless the source never has any
        use_raw = any(r[4] for r in rows)
        for ts, mgdl, slope, hide, raw in rows:
            if use_raw and not raw:
                continue
            r = col.make_reading(int(ts), mgdl, slope, bool(hide))
            readings[r["t"]] = r

        c = columns(db, "Treatments")
        if {"timestamp", "insulin", "carbs"} <= c:
            sel = ["timestamp", "uuid" if "uuid" in c else "NULL", "insulin", "carbs",
                   "insulinJSON" if "insulinJSON" in c else "NULL", "notes" if "notes" in c else "NULL"]
            for ts, uuid, ins, carbs, ij, notes in db.execute(
                    "SELECT %s FROM Treatments WHERE (insulin > 0 OR carbs > 0) AND timestamp >= ?"
                    % ", ".join(sel), (since_ms,)):
                tid = uuid or "%s|%s|%s" % (int(ts), ins, carbs)
                treatments[tid] = {"id": tid, "t": int(ts), "insulin": float(ins or 0), "carbs": float(carbs or 0),
                                   "insulin_detail": ij or "", "notes": (notes or "").replace("\n", " ")[:200]}

        c = columns(db, "BloodTest")
        if {"timestamp", "mgdl"} <= c:
            state = "state" if "state" in c else str(STATE_VALID)
            for ts, mgdl, st in db.execute("SELECT timestamp, mgdl, %s FROM BloodTest WHERE mgdl > 0 AND timestamp >= ?"
                                           % state, (since_ms,)):
                st = int(st or 0)
                if not st & STATE_VALID or st & (STATE_UNDONE | STATE_OVERWRITTEN):
                    continue                    # undone or replaced on the phone
                tests[int(ts)] = {"t": int(ts), "mgdl": round(float(mgdl), 1),
                                  "mmol": round(float(mgdl) / col.MGDL_PER_MMOL, 2)}
        return readings, treatments, tests
    finally:
        db.close()


class _Items:
    """Just enough of the collector's Store for Archive.sync()."""

    def __init__(self, readings, treatments, tests):
        self.readings, self.treatments, self.bloodtests = readings, treatments, tests


def import_into(folder, readings, treatments, tests, dry_run=False):
    """Adds what the archive lacks; returns counts of what was new."""
    arch = col.Archive(folder) if not dry_run else None
    if dry_run:                                 # count against the archive without writing
        have_r, have_t, have_b = col.read_archive(folder)
        return {"readings": len(set(readings) - set(have_r)),
                "treatments": sum(1 for k, v in treatments.items() if have_t.get(k) != v),
                "finger-sticks": len(set(tests) - set(have_b))}
    before = {}
    for t in list(readings) + list(tests):
        arch._load(arch.month(t))
    for tr in treatments.values():
        arch._load(arch.month(tr["t"]))
    before = (len(arch.readings), len(arch.bloodtests),
              sum(1 for k, v in treatments.items() if arch.treatments.get(k) != v))
    arch.sync(_Items(readings, treatments, tests), cut_ms=float("inf"))   # no "deleted" lines from an import
    return {"readings": len(arch.readings) - before[0], "treatments": before[2],
            "finger-sticks": len(arch.bloodtests) - before[1]}


def restart_collector(folder):
    """Stop the running top-bar collector; the extension starts it again (and it then reads the archive)."""
    try:
        with open(os.path.join(folder, "latest.json"), encoding="utf-8") as fh:
            pid = int(json.load(fh)["status"]["pid"])
    except (OSError, ValueError, KeyError, TypeError):
        return "no running collector found - the graph shows the import the next time it starts"
    if os.name == "nt":
        return "restart the tray app (right-click it > Quit, then start it again) to show the import in the graph"
    try:
        with open("/proc/%d/cmdline" % pid, "rb") as fh:
            cmd = fh.read().replace(b"\0", b" ").decode("utf-8", "replace")
    except OSError:
        return "the collector isn't running - the graph shows the import the next time it starts"
    if "xdrip_gnome_collector.py" not in cmd:
        return "the collector isn't running - the graph shows the import the next time it starts"
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError as e:
        return "could not restart the collector (%s) - turn the extension off and on again" % e
    return "restarted the collector: the top bar starts it again within about half a minute and shows the import"


def fmt_day(ms):
    return datetime.datetime.fromtimestamp(ms / 1000.0).strftime("%a %d %b %Y")


def main():
    ap = argparse.ArgumentParser(description="Import an xDrip+ database export into the xDrip+ Top Bar's history.",
                                 formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    ap.add_argument("export", nargs="?", help="the .zip from xDrip+ Export Database (or the .sqlite inside it)")
    ap.add_argument("--data-dir", help="the top bar's data folder (default: the one set in the extension)")
    ap.add_argument("--since", help="only import from this date on (YYYY-MM-DD)")
    ap.add_argument("--dry-run", action="store_true", help="show what would be imported, write nothing")
    ap.add_argument("--no-restart", action="store_true", help="don't restart the collector")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        sys.exit(0 if selftest() else 1)
    if not a.export:
        ap.error("give the path of the export (.zip)")
    if not os.path.exists(a.export):
        ap.error("no such file: %s" % a.export)
    since = 0
    if a.since:
        since = int(datetime.datetime.strptime(a.since, "%Y-%m-%d").timestamp() * 1000)
    folder = os.path.abspath(os.path.expanduser(a.data_dir or default_data_dir()))
    os.makedirs(folder, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        readings, treatments, tests = read_export(open_export(a.export, tmp), since)
    if not readings and not treatments and not tests:
        print("nothing to import%s" % (" since %s" % a.since if a.since else ""))
        return
    span = ""
    if readings:
        span = ", %s to %s" % (fmt_day(min(readings)), fmt_day(max(readings)))
    print("in the export: %d readings, %d treatments, %d finger-sticks%s"
          % (len(readings), len(treatments), len(tests), span))
    t0 = time.time()
    new = import_into(folder, readings, treatments, tests, dry_run=a.dry_run)
    print("%s: %d readings, %d treatments, %d finger-sticks (%.1fs)"
          % ("would add" if a.dry_run else "added to %s" % os.path.join(folder, "archive"),
             new["readings"], new["treatments"], new["finger-sticks"], time.time() - t0))
    if a.dry_run:
        return
    if not any(new.values()):
        print("the archive already had all of it")
        return
    if not a.no_restart:
        print(restart_collector(folder))


# ---------------------------------------------------------------------------- self test
def selftest():
    ok = True

    def check(cond, name):
        nonlocal ok
        print(("ok   " if cond else "FAIL ") + name)
        ok = ok and cond

    with tempfile.TemporaryDirectory() as tmp:
        dbp = os.path.join(tmp, "export20261203-190000.sqlite")
        db = sqlite3.connect(dbp)
        db.execute("CREATE TABLE BgReadings (_id INTEGER PRIMARY KEY, timestamp INTEGER, calculated_value REAL, "
                   "calculated_value_slope REAL, hide_slope INTEGER, raw_data REAL, uuid TEXT)")
        db.execute("CREATE TABLE Treatments (_id INTEGER PRIMARY KEY, timestamp INTEGER, uuid TEXT, insulin REAL, "
                   "carbs REAL, insulinJSON TEXT, notes TEXT, eventType TEXT, enteredBy TEXT)")
        db.execute("CREATE TABLE BloodTest (_id INTEGER PRIMARY KEY, timestamp INTEGER, mgdl REAL, state INTEGER, "
                   "source TEXT, uuid TEXT)")
        now = int(time.time() * 1000)
        start = now - 40 * 86400000                # 40 days, so it spans two or three months
        n = 0
        for i in range(0, 40 * 288):
            t = start + i * 300000
            if 100 <= i < 130:                     # a gap
                continue
            db.execute("INSERT INTO BgReadings VALUES (NULL,?,?,?,0,?,?)",
                       (t, 120 + (i % 50), 0.0001, 0 if i == 5 else 1000.0, "u%d" % i))
            n += 1
        db.execute("INSERT INTO BgReadings VALUES (NULL,?,0,0,0,1000,'zero')", (now,))      # not a reading
        db.execute("INSERT INTO Treatments VALUES (NULL,?,'t1',4,0,'[]','',NULL,NULL)", (now - 3600000,))
        db.execute("INSERT INTO Treatments VALUES (NULL,?,'t2',0,40,'','lunch',NULL,NULL)", (now - 7200000,))
        db.execute("INSERT INTO Treatments VALUES (NULL,?,'t3',0,0,'','note only',NULL,NULL)", (now - 7200000,))
        db.execute("INSERT INTO BloodTest VALUES (NULL,?,108,1,NULL,'b1')", (now - 1800000,))
        db.execute("INSERT INTO BloodTest VALUES (NULL,?,99,9,NULL,'b2')", (now - 1900000,))     # undone
        db.commit()
        db.close()
        zp = os.path.join(tmp, "export.zip")
        with zipfile.ZipFile(zp, "w") as z:
            z.write(dbp, os.path.basename(dbp))
        r, t, b = read_export(open_export(zp, tmp))
        check(len(r) == n - 1, "readings read from the .zip; zero values and one without raw data left out")
        check(set(t) == {"t1", "t2"} and t["t2"]["carbs"] == 40.0, "insulin and carbs treatments read")
        check(list(b.values()) == [{"t": now - 1800000, "mgdl": 108.0, "mmol": 5.99}], "valid finger-stick only")
        data = os.path.join(tmp, "data")
        os.makedirs(data)
        dry = import_into(data, r, t, b, dry_run=True)
        check(dry["readings"] == len(r) and not os.path.exists(os.path.join(data, "archive")), "dry run writes nothing")
        new = import_into(data, r, t, b)
        check(new == {"readings": len(r), "treatments": 2, "finger-sticks": 1}, "everything added to the archive")
        months = sorted(os.listdir(os.path.join(data, "archive")))
        check(len(months) >= 2, "one archive file per month (%s)" % ", ".join(months))
        again = import_into(data, r, t, b)
        check(not any(again.values()), "running it again adds nothing")
        st = col.Store(data, False, None)
        want = sum(1 for x in r if x >= st._now_ms() - col.KEEP_MS)
        check(abs(len(st.readings) - want) <= 1 and len(st.readings) > 500 and "t1" in st.treatments
              and len(st.bloodtests) == 1,
              "the collector fills its last 48 hours from the archive (%d readings)" % len(st.readings))
        with open(os.path.join(data, "history.json"), encoding="utf-8") as fh:
            h = json.load(fh)
        check(len(h["readings"]) == len(st.readings), "history.json (the graph) has them")
        ar, _, _ = col.read_archive(data)
        check(len(ar) == len(r), "the whole period is in the archive, not only 48 hours")
    print("\nSELF TEST", "PASSED" if ok else "FAILED")
    return ok


if __name__ == "__main__":
    main()
