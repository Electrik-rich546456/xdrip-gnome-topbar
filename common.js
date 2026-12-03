// Shared by the extension (GNOME Shell), the settings window and the separate history window.
// Only GLib / Gio / Cairo here: no St, no Gtk.

import GLib from 'gi://GLib';
import Gio from 'gi://Gio';
import Pango from 'gi://Pango';
import PangoCairo from 'gi://PangoCairo';

export const SCHEMA_ID = 'org.gnome.shell.extensions.xdrip-topbar';
export const HISTORY_HOURS = 48;

export const ARROWS = {
    DoubleUp: '⇈', SingleUp: '↑', FortyFiveUp: '↗', Flat: '→',
    FortyFiveDown: '↘', SingleDown: '↓', DoubleDown: '⇊', NotComputable: '?',
};

// Same thresholds as xDrip+ BgReading.getSlopeOrdinal(), used when a reading has no trend name.
export function trendFromSlope(slopePerMin) {
    if (slopePerMin === undefined || slopePerMin === null) return 'NotComputable';
    if (slopePerMin <= -3.5) return 'DoubleDown';
    if (slopePerMin <= -2) return 'SingleDown';
    if (slopePerMin <= -1) return 'FortyFiveDown';
    if (slopePerMin <= 1) return 'Flat';
    if (slopePerMin <= 2) return 'FortyFiveUp';
    if (slopePerMin <= 3.5) return 'SingleUp';
    return 'DoubleUp';
}

export function arrowFor(reading) {
    if (!reading) return '';
    return ARROWS[reading.trend] ?? ARROWS[trendFromSlope(reading.slope)];
}

export function mmolOf(reading) {
    if (!reading) return null;
    return reading.mgdl !== undefined ? reading.mgdl / 18.0182 : reading.mmol;
}

export const MGDL_PER_MMOL = 18.0182;

/** Glucose (given in mmol/L) as text in the chosen units: '6.4' or '115'. */
export function fmtGlucose(mmol, units) {
    return units === 'mgdl' ? String(Math.round(mmol * MGDL_PER_MMOL)) : mmol.toFixed(1);
}

export function unitLabel(units) {
    return units === 'mgdl' ? 'mg/dL' : 'mmol/L';
}

/** 'low' | 'in' | 'high' */
export function rangeOf(mmol, low, high) {
    if (mmol < low) return 'low';
    if (mmol > high) return 'high';
    return 'in';
}

export function dataDir(settings) {
    let d = settings.get_string('data-dir').trim();
    if (!d)
        return GLib.build_filenamev([GLib.get_user_data_dir(), 'xdrip-topbar']);
    if (d === '~' || d.startsWith('~/'))
        d = GLib.get_home_dir() + d.slice(1);
    return d;
}

/** Colours and limits the graph needs, read from settings. */
export function graphOptions(settings) {
    setMaxSpan(settings.get_int('graph-max-hours'));
    return {
        low: settings.get_double('low-mmol'),
        high: settings.get_double('high-mmol'),
        colors: {
            low: settings.get_string('value-color-low'),
            in: settings.get_string('value-color-in'),
            high: settings.get_string('value-color-high'),
        },
        line: settings.get_boolean('graph-show-line'),
        smooth: settings.get_boolean('graph-smooth'),
        lineWidth: settings.get_double('graph-line-width'),
        lineByRange: settings.get_string('graph-line-color-mode') === 'range',
        lineColor: settings.get_string('graph-line-color'),
        dots: settings.get_boolean('graph-show-dots'),
        gapMs: settings.get_int('graph-gap-minutes') * 60000,
        fillGaps: settings.get_boolean('graph-fill-gaps'),
        gapColor: settings.get_string('graph-gap-color'),
        spanHours: settings.get_double('graph-hours'),
        units: settings.get_string('units'),
        eventPopup: settings.get_string('graph-event-info') !== 'status',
    };
}

/** Splits readings into runs with no gap longer than gapMs (the line is broken between runs). */
function runsOf(points, gapMs) {
    const runs = [];
    let cur = [];
    for (const p of points) {
        if (cur.length && p.t - cur[cur.length - 1].t > gapMs) {
            runs.push(cur);
            cur = [];
        }
        cur.push(p);
    }
    if (cur.length)
        runs.push(cur);
    return runs;
}

/**
 * Adds one run to the current path. Smooth = monotone cubic (Fritsch–Carlson): the curve never
 * overshoots the readings, so it can't show a dip or a peak that wasn't measured.
 */
function pathRun(cr, pts, smooth) {
    cr.moveTo(pts[0].x, pts[0].y);
    if (!smooth || pts.length < 3) {
        for (let i = 1; i < pts.length; i++)
            cr.lineTo(pts[i].x, pts[i].y);
        return;
    }
    const n = pts.length;
    const d = [];                                   // secant slopes
    for (let i = 0; i < n - 1; i++) {
        const h = pts[i + 1].x - pts[i].x;
        d.push(h > 0 ? (pts[i + 1].y - pts[i].y) / h : 0);
    }
    const m = new Array(n);                         // tangents
    m[0] = d[0];
    m[n - 1] = d[n - 2];
    for (let i = 1; i < n - 1; i++)
        m[i] = d[i - 1] * d[i] <= 0 ? 0 : (d[i - 1] + d[i]) / 2;
    for (let i = 0; i < n - 1; i++) {
        if (d[i] === 0) {
            m[i] = m[i + 1] = 0;
            continue;
        }
        const a = m[i] / d[i], b = m[i + 1] / d[i], s = a * a + b * b;
        if (s > 9) {
            const t = 3 / Math.sqrt(s);
            m[i] = t * a * d[i];
            m[i + 1] = t * b * d[i];
        }
    }
    for (let i = 0; i < n - 1; i++) {
        const h = (pts[i + 1].x - pts[i].x) / 3;
        cr.curveTo(pts[i].x + h, pts[i].y + m[i] * h,
            pts[i + 1].x - h, pts[i + 1].y - m[i + 1] * h,
            pts[i + 1].x, pts[i + 1].y);
    }
}

export function readJsonAsync(path, callback) {
    const file = Gio.File.new_for_path(path);
    file.load_contents_async(null, (f, res) => {
        let doc = null;
        try {
            const [, bytes] = f.load_contents_finish(res);
            doc = JSON.parse(new TextDecoder().decode(bytes));
        } catch (e) {
            doc = null;
        }
        callback(doc);
    });
}

// ---------------------------------------------------------------- the archive (older history)
/** Parse one archive month (JSON lines, later lines win) into {readings, treatments, deleted, tests}. */
export function parseArchiveMonth(text) {
    const readings = new Map(), treatments = new Map(), tests = new Map();
    for (const line of text.split('\n')) {
        if (!line)
            continue;
        let o;
        try {
            o = JSON.parse(line);
        } catch (e) {
            continue;                       // e.g. a line cut short by a power cut
        }
        const t = Number(o?.t);
        if (!Number.isFinite(t))
            continue;
        if (o.type === 'reading' && o.mgdl !== undefined)
            readings.set(t, o);
        else if (o.type === 'bloodtest' && o.mgdl !== undefined)
            tests.set(t, o);
        else if (o.type === 'treatment' && o.id)
            treatments.set(o.id, o);
        else if (o.type === 'treatment-deleted' && o.id)
            treatments.set(o.id, null);
    }
    return {readings, treatments, tests};
}

/**
 * Older history for the graph: the monthly files in <data folder>/archive (written by "Keep every
 * reading" and by xdrip_db_import.py), read only for the months the graph scrolls back to.
 */
export class ArchiveCache {
    constructor() {
        this._dir = null;
        this._files = [];               // ['2026-06', ...] sorted
        this._months = new Map();       // '2026-06' -> parsed month
        this._loading = new Set();
        this._version = 0;
        this._mergedKey = '';
        this._merged = null;
    }

    /** (Re)read the list of month files; call when the data folder may have changed. */
    scan(dataDirPath) {
        const dir = GLib.build_filenamev([dataDirPath, 'archive']);
        if (dir !== this._dir) {
            this._dir = dir;
            this._months.clear();
            this._loading.clear();
            this._version++;
        }
        const names = [];
        try {
            const en = Gio.File.new_for_path(dir).enumerate_children('standard::name', Gio.FileQueryInfoFlags.NONE, null);
            let info;
            while ((info = en.next_file(null)) !== null) {
                const n = info.get_name();
                if (/^\d{4}-\d{2}\.jsonl$/.test(n))
                    names.push(n.slice(0, 7));
            }
            en.close(null);
        } catch (e) { /* no archive */ }
        this._files = names.sort();
    }

    /** How far back from nowMs the graph may go. */
    reachMs(nowMs = Date.now()) {
        if (!this._files.length)
            return HISTORY_HOURS * 3600000;
        const [y, m] = this._files[0].split('-').map(Number);
        const first = GLib.DateTime.new_local(y, m, 1, 0, 0, 0).to_unix() * 1000;
        return Math.max(HISTORY_HOURS * 3600000, nowMs - first);
    }

    /** Load (in the background) the months covering t0..t1; onLoaded() once each arrives. */
    ensure(t0, t1, onLoaded) {
        if (!this._files.length || t0 > Date.now() - (HISTORY_HOURS - 1) * 3600000)
            return;                     // all within history.json
        const want = [];
        let d = GLib.DateTime.new_from_unix_local(Math.floor((t0 - 3600000) / 1000));
        d = GLib.DateTime.new_local(d.get_year(), d.get_month(), 1, 0, 0, 0);
        while (d.to_unix() * 1000 <= t1 + 3600000) {
            want.push(d.format('%Y-%m'));
            d = d.add_months(1);
        }
        for (const ym of want) {
            if (!this._files.includes(ym) || this._months.has(ym) || this._loading.has(ym))
                continue;
            this._loading.add(ym);
            const dir = this._dir;
            Gio.File.new_for_path(GLib.build_filenamev([dir, `${ym}.jsonl`])).load_contents_async(null, (f, res) => {
                let month = null;
                try {
                    const [, bytes] = f.load_contents_finish(res);
                    month = parseArchiveMonth(new TextDecoder().decode(bytes));
                } catch (e) {
                    month = {readings: new Map(), treatments: new Map(), tests: new Map()};
                }
                if (dir !== this._dir)
                    return;                 // the data folder changed meanwhile
                this._loading.delete(ym);
                this._months.set(ym, month);
                this._version++;
                onLoaded?.();
            });
        }
    }

    /** history.json plus the loaded archive months (history.json wins), sorted by time. */
    merged(history) {
        if (!this._months.size)
            return history;
        const key = `${history?.updated_ms}|${history?.readings?.length}|${this._version}`;
        if (key === this._mergedKey)
            return this._merged;
        const readings = new Map(), treatments = new Map(), tests = new Map();
        for (const ym of [...this._months.keys()].sort()) {
            const m = this._months.get(ym);
            for (const [t, r] of m.readings) readings.set(t, r);
            for (const [t, b] of m.tests) tests.set(t, b);
            for (const [id, tr] of m.treatments) {
                if (tr)
                    treatments.set(id, tr);
                else
                    treatments.delete(id);
            }
        }
        for (const r of history?.readings ?? []) readings.set(r.t, r);
        for (const b of history?.bloodtests ?? []) tests.set(b.t, b);
        for (const tr of history?.treatments ?? []) treatments.set(tr.id, tr);
        const byT = (a, b) => a.t - b.t;
        this._merged = {
            ...(history ?? {}),
            readings: [...readings.values()].sort(byT),
            treatments: [...treatments.values()].sort(byT),
            bloodtests: [...tests.values()].sort(byT),
        };
        this._mergedKey = key;
        return this._merged;
    }
}

// ---------------------------------------------------------------- time, 12 h clock
function localTime(ms) {
    return GLib.DateTime.new_from_unix_local(Math.floor(ms / 1000));
}

export function fmtTime12(ms) {
    return localTime(ms).format('%-I:%M %p');
}

/**
 * The collector's status for the dot on the graph: {state: 'ok' | 'wait' | 'bad', text}.
 * st: latest.json's "status"; problem: a problem the extension found itself (e.g. no sync key).
 */
export function statusInfo(st, problem = null, running = true) {
    if (problem)
        return {state: 'bad', text: problem};
    if (!running)
        return {state: 'wait', text: 'Collector starting…'};
    if (!st)
        return {state: 'wait', text: 'Waiting for the collector…'};
    const parts = [];
    const waiting = st.problem ? `connecting… (${st.problem})` : 'connecting…';
    if (st.source === 'nightscout') {
        parts.push(st.connected ? 'Nightscout: connected' : `Nightscout: ${waiting}`);
        if (st.last_message_ms)
            parts.push(`last checked ${fmtTime12(st.last_message_ms)}`);
    } else {
        parts.push(st.connected ? 'Connected' : waiting[0].toUpperCase() + waiting.slice(1));
        parts.push(st.active ? `active as ${st.name}` : 'passive');
        if (st.last_message_ms)
            parts.push(`last message ${fmtTime12(st.last_message_ms)}`);
    }
    return {state: st.connected ? 'ok' : 'wait', text: parts.join(' · ')};
}

export function fmtMinutesAgo(ms, nowMs) {
    const m = Math.max(0, Math.floor((nowMs - ms) / 60000));
    if (m < 1) return 'now';
    if (m < 60) return `${m}m`;
    const h = Math.floor(m / 60);
    return h < 24 ? `${h}h` : `${Math.floor(h / 24)}d`;
}

// ---------------------------------------------------------------- colours
export function hexToRgb(hex) {
    const m = /^#?([0-9a-f]{6})/i.exec(hex || '');
    if (!m) return [1, 1, 1];
    const n = parseInt(m[1], 16);
    return [((n >> 16) & 255) / 255, ((n >> 8) & 255) / 255, (n & 255) / 255];
}

function setColor(cr, hex, alpha = 1) {
    const [r, g, b] = hexToRgb(hex);
    cr.setSourceRGBA(r, g, b, alpha);
}

// ---------------------------------------------------------------- the graph
const INSULIN_COLOR = '#4da3ff';
const CARBS_COLOR = '#ffa53d';
const FINGER_COLOR = '#ff4040';

function interpMmol(readings, t) {
    if (!readings.length) return null;
    let lo = 0, hi = readings.length - 1;
    if (t <= readings[0].t) return mmolOf(readings[0]);
    if (t >= readings[hi].t) return mmolOf(readings[hi]);
    while (hi - lo > 1) {
        const mid = (lo + hi) >> 1;
        if (readings[mid].t <= t) lo = mid; else hi = mid;
    }
    const a = readings[lo], b = readings[hi];
    if (b.t - a.t > 30 * 60000) return null;            // in a gap: don't invent a level
    const f = (t - a.t) / (b.t - a.t);
    return mmolOf(a) + f * (mmolOf(b) - mmolOf(a));
}

// Text is drawn with Pango (not Cairo's basic "toy" text), so characters missing from the main font,
// such as the trend arrows ↗ ⇈, are taken from another font instead of showing as an empty box.
let fontPx = 12;

function setFont(px) {
    fontPx = px;
}

function textLayout(cr, str) {
    const layout = PangoCairo.create_layout(cr);
    const desc = Pango.FontDescription.from_string('Sans');
    desc.set_absolute_size(fontPx * Pango.SCALE);
    layout.set_font_description(desc);
    layout.set_text(str, -1);
    return layout;
}

/** Width of str in pixels at the current font size. */
function textWidth(cr, str) {
    return textLayout(cr, str).get_pixel_extents()[1].width;
}

/** Draws str with its baseline at y; align: 'left' | 'center' | 'right' around x. */
function text(cr, str, x, y, align = 'left') {
    const layout = textLayout(cr, str);
    const w = layout.get_pixel_extents()[1].width;
    let dx = 0;
    if (align === 'center') dx = -w / 2;
    else if (align === 'right') dx = -w;
    cr.moveTo(x + dx, y - layout.get_baseline() / Pango.SCALE);
    PangoCairo.show_layout(cr, layout);
    cr.newPath();          // don't leave the text position in the next path
}

function fmtUnits(n) {
    return Number.isInteger(n) ? String(n) : n.toFixed(1);
}

// ---------------------------------------------------------------- zoom / pan
export const MIN_SPAN_HOURS = 1;
// widest view (Settings › History, default 48 h); scrolling out further moves back in time
let maxSpanHours = HISTORY_HOURS;
export function setMaxSpan(hours) {
    maxSpanHours = Math.max(2, Number(hours) || HISTORY_HOURS);
}
export function getMaxSpan() {
    return maxSpanHours;
}

// How far back the graph may go: 48 h (history.json), or as far as the archive reaches.
let reachMs = HISTORY_HOURS * 3600000;
export function setReach(ms) {
    reachMs = Math.max(HISTORY_HOURS * 3600000, ms || 0);
}
export function getReachMs() {
    return reachMs;
}

function layout(w, h) {
    const fs = Math.max(9, Math.min(12, h / 22));
    const padL = Math.ceil(fs * 2.4), padR = 8, padT = Math.ceil(fs * 2.0), padB = Math.ceil(fs * 1.9);
    return {fs, padL, padR, padT, padB, pw: Math.max(10, w - padL - padR), ph: Math.max(10, h - padT - padB)};
}

function clampView(spanHours, offsetMs) {
    const reachH = reachMs / 3600000;
    const span = Math.max(MIN_SPAN_HOURS, Math.min(Math.min(maxSpanHours, Math.max(HISTORY_HOURS, reachH)), spanHours));
    const maxOffset = Math.max(0, reachMs - span * 3600000);
    return {spanHours: span, offsetMs: Math.max(0, Math.min(maxOffset, offsetMs))};
}

/**
 * Mouse-wheel zoom around the pointer. view = {spanHours, offsetMs} (offset = how far the right
 * edge is before now). factor < 1 zooms in. Returns the new view.
 */
export function zoomView(view, w, h, mouseX, factor) {
    // zoomed right out: scrolling further "out" moves back through the history (the archive)
    if (factor > 1 && view.spanHours >= Math.min(maxSpanHours, Math.max(HISTORY_HOURS, reachMs / 3600000)) - 1e-6)
        return panView(view, 0.15 * Math.log(factor) / Math.log(1.2));
    if (view.offsetMs < 1000)                                       // showing "now": stay live
        return clampView(view.spanHours * factor, 0);
    const L = layout(w, h);
    const fx = Math.max(0, Math.min(1, (mouseX - L.padL) / L.pw));
    const oldSpan = view.spanHours * 3600000;
    const tAtMouse = -view.offsetMs - oldSpan * (1 - fx);           // relative to now
    const span = clampView(view.spanHours * factor, 0).spanHours;
    const newEnd = tAtMouse + span * 3600000 * (1 - fx);
    return clampView(span, -newEnd);
}

/** Shift+wheel / sideways scroll: move by a fraction of the visible span (+ = further back). */
export function panView(view, fraction) {
    return clampView(view.spanHours, view.offsetMs + fraction * view.spanHours * 3600000);
}

/** Drag-to-scroll: dxPx pixels to the right shows earlier readings. */
export function panViewPixels(view, w, h, dxPx) {
    const L = layout(w, h);
    return clampView(view.spanHours, view.offsetMs + dxPx / L.pw * view.spanHours * 3600000);
}

/** '3:42 PM' for today, 'Sun 3:42 PM' within the week, 'Tue 2 Sep 3:42 PM' before that. */
export function fmtWhen(ms, nowMs = Date.now()) {
    const d = GLib.DateTime.new_from_unix_local(Math.floor(ms / 1000));
    const n = GLib.DateTime.new_from_unix_local(Math.floor(nowMs / 1000));
    const sameDay = d.get_year() === n.get_year() && d.get_day_of_year() === n.get_day_of_year();
    if (sameDay)
        return d.format('%-I:%M %p');
    return d.format(nowMs - ms < 6 * 86400000 ? '%a %-I:%M %p' : '%a %-d %b %-I:%M %p');
}

/** Distance from (x, y) to the segment (x1, y1)–(x2, y2). */
function segDist(x, y, x1, y1, x2, y2) {
    const dx = x2 - x1, dy = y2 - y1;
    const len2 = dx * dx + dy * dy;
    const u = len2 > 0 ? Math.max(0, Math.min(1, ((x - x1) * dx + (y - y1) * dy) / len2)) : 0;
    return Math.hypot(x1 + u * dx - x, y1 + u * dy - y);
}

/** '25 min', '1 h 32 min' */
export function fmtDuration(ms) {
    const min = Math.round(ms / 60000);
    if (min < 60)
        return `${min} min`;
    const h = Math.floor(min / 60), m = min % 60;
    return m ? `${h} h ${m} min` : `${h} h`;
}

/** The item under (x, y) in a graph drawn by drawGraph(), or null. */
export function hitTest(targets, x, y) {
    let best = null, bestD = Infinity;
    for (const t of targets ?? []) {
        if (t.kind === 'gap') {                         // the whole bridging line can be clicked
            const d = segDist(x, y, t.x1, t.y1, t.x2, t.y2) + 2;   // readings at its ends win
            if (d < 10 && d < bestD) {
                // the point on the line nearest the click: its time and estimated value
                const dx = t.x2 - t.x1, dy = t.y2 - t.y1, len2 = dx * dx + dy * dy;
                const u = len2 > 0 ? Math.max(0, Math.min(1, ((x - t.x1) * dx + (y - t.y1) * dy) / len2)) : 0.5;
                best = t.at ? t.at(t.timeAtX(t.x1 + u * dx)) : t;
                bestD = d;
            }
            continue;
        }
        const d = Math.hypot(t.x - x, t.y - y) - (t.kind === 'reading' ? 0 : 6);   // markers win over the line
        if (d < (t.kind === 'reading' ? 14 : 16) && d < bestD) {
            best = t;
            bestD = d;
        }
    }
    return best;
}

function fmtSpan(hours) {
    if (hours > 48.5)
        return `${+(hours / 24).toFixed(1)} days`;
    return hours >= 1.95 ? `${Math.round(hours)} h` : `${Math.round(hours * 60)} min`;
}

/**
 * Draws the history in the style of the xDrip+ main graph: line and/or dots coloured by range,
 * shaded target band, insulin (blue ▼) and carbs (orange ●) markers.
 *   history: parsed history.json (or null)    opts: graphOptions(settings)
 *   view: {spanHours, offsetMs} (default: the whole 48 h ending now)
 */
export function drawGraph(cr, w, h, history, opts, nowMs = Date.now(), view = null) {
    const v0 = clampView(view?.spanHours ?? opts.spanHours ?? HISTORY_HOURS, view?.offsetMs ?? 0);
    const span = v0.spanHours * 3600000;
    const tEnd = nowMs - v0.offsetMs;
    const t0 = tEnd - span;
    // readings are sorted by time; with the archive this can be months of them
    const allR = history?.readings ?? [];
    let allEnd = allR.length;
    while (allEnd > 0 && allR[allEnd - 1].t > nowMs + 600000) allEnd--;
    const all = allEnd === allR.length ? allR : allR.slice(0, allEnd);
    // keep one reading beyond each edge so the line runs right up to the edge
    const firstAtOrAfter = ms => {                  // binary search
        let a = 0, b = all.length;
        while (a < b) {
            const m = (a + b) >> 1;
            if (all[m].t < ms) a = m + 1; else b = m;
        }
        return a;
    };
    const iFirst = firstAtOrAfter(t0);
    const iLast = firstAtOrAfter(tEnd + 1) - 1;
    const readings = all.slice(Math.max(0, iFirst - 1), Math.min(all.length, iLast + 2));
    const visible = all.slice(iFirst, iLast + 1);
    const treatments = (history?.treatments ?? []).filter(t => t.t >= t0 && t.t <= tEnd + (v0.offsetMs ? 0 : 3600000));
    const finger = (history?.bloodtests ?? []).filter(b => b.t >= t0 && b.t <= tEnd);

    // background
    cr.setSourceRGBA(0.11, 0.11, 0.12, 1);
    cr.rectangle(0, 0, w, h);
    cr.fill();

    const {fs, padL, padR, padT, pw, ph} = layout(w, h);
    setFont(fs);

    // vertical scale: at least 2-15 mmol/L (36-270 mg/dL), grows to fit what is on screen, top rounded
    // to a label. Internally everything stays in mmol/L; only the labels use the chosen units.
    const mgdl = opts.units === 'mgdl';
    const k = mgdl ? MGDL_PER_MMOL : 1;
    let lo = 2, hi = 15;
    for (const r of visible) {
        const v = mmolOf(r);
        lo = Math.min(lo, Math.floor(v));
        hi = Math.max(hi, v + 1);
    }
    const loD = mgdl ? Math.floor(lo * k / 10) * 10 : lo;
    const yStep = mgdl ? (hi * k - loD > 360 ? 100 : 50) : (hi - lo > 20 ? 5 : 3);   // in display units
    const vMin = loD / k, vMax = Math.ceil(hi * k / yStep) * yStep / k;
    const X = t => padL + (t - t0) / span * pw;
    const Y = v => padT + ph - (v - vMin) / (vMax - vMin) * ph;
    const clampY = y => Math.max(padT + 2, Math.min(padT + ph - 2, y));

    // target band and limit lines
    cr.setSourceRGBA(0.45, 0.85, 0.45, 0.09);
    cr.rectangle(padL, Y(opts.high), pw, Y(opts.low) - Y(opts.high));
    cr.fill();
    cr.setLineWidth(1);
    cr.setDash([4, 3], 0);
    for (const [v, c] of [[opts.low, opts.colors.low], [opts.high, opts.colors.high]]) {
        setColor(cr, c, 0.55);
        cr.moveTo(padL, Math.round(Y(v)) + 0.5);
        cr.lineTo(padL + pw, Math.round(Y(v)) + 0.5);
        cr.stroke();
    }
    cr.setDash([], 0);

    // y grid + labels
    cr.setSourceRGBA(1, 1, 1, 0.55);
    for (let vD = Math.ceil(vMin * k / yStep - 1e-9) * yStep; vD <= vMax * k + 1e-9; vD += yStep) {
        const v = vD / k;
        const y = Math.round(Y(v)) + 0.5;
        cr.setSourceRGBA(1, 1, 1, 0.07);
        cr.moveTo(padL, y);
        cr.lineTo(padL + pw, y);
        cr.stroke();
        cr.setSourceRGBA(1, 1, 1, 0.55);
        text(cr, String(Math.round(vD)), padL - 5, y + fs * 0.35, 'right');
    }

    // x grid: local-time marks on a 12 h clock, day name at midnight
    const pxPerMin = pw / (span / 60000);
    const stepMin = [15, 30, 60, 120, 180, 360, 720, 1440, 2880, 4320, 10080].find(m => m * pxPerMin >= fs * 5.5) ?? 10080;
    const days = stepMin >= 1440;
    let dt = GLib.DateTime.new_from_unix_local(Math.floor(t0 / 1000));
    dt = dt.add_seconds(-dt.get_seconds()).add_minutes(-(dt.get_minute() % 15));
    const minuteOfDay = d => d.get_hour() * 60 + d.get_minute();
    while ((days ? minuteOfDay(dt) !== 0 : minuteOfDay(dt) % stepMin !== 0) || dt.to_unix() * 1000 < t0)
        dt = dt.add_minutes(15);
    for (; dt.to_unix() * 1000 <= tEnd; dt = days ? dt.add_days(stepMin / 1440) : dt.add_minutes(stepMin)) {
        const x = Math.round(X(dt.to_unix() * 1000)) + 0.5;
        const midnight = minuteOfDay(dt) === 0;
        cr.setSourceRGBA(1, 1, 1, midnight ? 0.18 : 0.07);
        cr.moveTo(x, padT);
        cr.lineTo(x, padT + ph);
        cr.stroke();
        cr.setSourceRGBA(1, 1, 1, midnight ? 0.8 : 0.55);
        const label = days ? dt.format(stepMin >= 4320 ? '%-d %b' : '%a %-d')
            : midnight ? dt.format(span > 2.1 * 86400000 ? '%a %-d' : '%a') : dt.format(stepMin < 60 ? '%-I:%M %p' : '%-I %p');
        if (x - padL > fs * 1.2 && padL + pw - x > fs * 1.2)
            text(cr, label, x, padT + ph + fs * 1.3, 'center');
    }

    // readings: line (coloured by range using clip bands, so the colour changes exactly at the
    // low / high lines) and/or dots
    const pxPerReading = pw / (span / 300000);                  // readings are ~5 min apart
    const rad = Math.max(1.3, Math.min(3.5, pxPerReading * 0.35));
    const showLine = opts.line ?? true;
    const targets = [];
    const units = opts.units;
    const when = ms => fmtWhen(ms, nowMs);
    for (const r of visible) {
        const v = mmolOf(r);
        targets.push({kind: 'reading', key: `r${r.t}`, x: X(r.t), y: Y(v),
            label: `${fmtGlucose(v, units)} ${unitLabel(units)} ${arrowFor(r)} at ${when(r.t)}`});
    }
    const runs = runsOf(readings, opts.gapMs ?? 15 * 60000)
        .map(run => run.map(r => ({t: r.t, x: X(r.t), y: Y(mmolOf(r)), v: mmolOf(r)})));
    // gaps (readings further apart than gapMs): a straight line in the gap colour from the last
    // reading before the gap to the first one after it. Straight on purpose: nothing was measured.
    if (opts.fillGaps) {
        cr.save();
        cr.rectangle(padL, padT - 20, pw, ph + 40);
        cr.clip();
        setColor(cr, opts.gapColor || '#b05cff');
        cr.setLineWidth(opts.lineWidth ?? 2);
        cr.setLineCap(1 /* round */);
        for (let i = 1; i < runs.length; i++) {
            const a = runs[i - 1][runs[i - 1].length - 1], b = runs[i][0];
            if (b.x < padL || a.x > padL + pw)
                continue;
            cr.moveTo(a.x, a.y);
            cr.lineTo(b.x, b.y);
            cr.stroke();
            const x1 = Math.max(a.x, padL), x2 = Math.min(b.x, padL + pw);
            const yAt = x => a.y + (b.y - a.y) * (b.x > a.x ? (x - a.x) / (b.x - a.x) : 0);
            const mx = (x1 + x2) / 2;
            // There are no readings inside a gap: a point on the line is only an estimate (straight
            // line between the readings at its ends), and the label says so.
            const at = ms => {
                const u = b.t > a.t ? Math.max(0, Math.min(1, (ms - a.t) / (b.t - a.t))) : 0;
                const t = a.t + u * (b.t - a.t), v = a.v + u * (b.v - a.v);
                return {kind: 'gap', key: `g${a.t}@${Math.round(t)}`, x: a.x + u * (b.x - a.x), y: a.y + u * (b.y - a.y),
                    label: `${when(t)}  ≈ ${fmtGlucose(v, opts.units)} ${unitLabel(opts.units)}  estimated, ` +
                        `no reading (gap of ${fmtDuration(b.t - a.t)}: ${fmtGlucose(a.v, opts.units)} → ` +
                        `${fmtGlucose(b.v, opts.units)})`};
            };
            const timeAtX = x => (b.x > a.x ? a.t + (x - a.x) / (b.x - a.x) * (b.t - a.t) : a.t);
            targets.push({kind: 'gap', key: `g${a.t}`, x: mx, y: yAt(mx),
                x1, y1: yAt(x1), x2, y2: yAt(x2), at, timeAtX,
                label: at(timeAtX(mx)).label});
        }
        cr.restore();
    }
    if (showLine) {
        const lw = opts.lineWidth ?? 2;
        const bands = opts.lineByRange ?? true
            ? [[padT - 20, Y(opts.high), opts.colors.high], [Y(opts.high), Y(opts.low), opts.colors.in],
                [Y(opts.low), padT + ph + 20, opts.colors.low]]
            : [[padT - 20, padT + ph + 20, opts.lineColor ?? '#e0e0e0']];
        cr.setLineWidth(lw);
        cr.setLineCap(1 /* round */);
        cr.setLineJoin(1 /* round */);
        for (const [top, bottom, color] of bands) {
            cr.save();
            cr.rectangle(padL, top, pw, bottom - top);
            cr.clip();
            setColor(cr, color);
            for (const run of runs) {
                if (run.length === 1) {                    // a lone reading: show it as a dot
                    cr.arc(run[0].x, run[0].y, Math.max(rad, lw), 0, 2 * Math.PI);
                    cr.fill();
                } else {
                    pathRun(cr, run, opts.smooth ?? true);
                    cr.stroke();
                }
            }
            cr.restore();
        }
    }
    if (opts.dots || !showLine) {
        const dotRad = showLine ? rad * 0.8 : rad;
        cr.save();
        cr.rectangle(padL - dotRad, padT - 20, pw + 2 * dotRad, ph + 40);
        cr.clip();
        for (const run of runs) {
            for (const p of run) {
                setColor(cr, opts.colors[rangeOf(p.v, opts.low, opts.high)]);
                cr.arc(p.x, p.y, dotRad, 0, 2 * Math.PI);
                cr.fill();
            }
        }
        cr.restore();
    }

    // finger-sticks
    for (const b of finger) {
        const v = b.mgdl !== undefined ? b.mgdl / 18.0182 : b.mmol;
        cr.setSourceRGBA(1, 1, 1, 1);
        cr.arc(X(b.t), Y(v), rad + 2.5, 0, 2 * Math.PI);
        cr.fill();
        setColor(cr, FINGER_COLOR);
        cr.arc(X(b.t), Y(v), rad + 1.5, 0, 2 * Math.PI);
        cr.fill();
        targets.push({kind: 'finger', key: `f${b.t}`, x: X(b.t), y: Y(v),
            label: `Finger-stick ${fmtGlucose(v, units)} ${unitLabel(units)} at ${when(b.t)}`});
    }

    // treatments: like xDrip+, placed on the glucose line with the amount written next to it
    setFont(fs * 0.9);
    for (const t of treatments) {
        const x = X(Math.min(t.t, nowMs));
        const level = interpMmol(readings, t.t);
        const y = clampY(level === null ? Y((opts.low + opts.high) / 2) : Y(level));
        if (t.insulin > 0) {
            const s = 5;
            const ty = Math.max(padT + 2 * s + fs, y - 6);
            setColor(cr, INSULIN_COLOR);
            cr.moveTo(x - s, ty - 2 * s);
            cr.lineTo(x + s, ty - 2 * s);
            cr.lineTo(x, ty);
            cr.closePath();
            cr.fill();
            text(cr, `${fmtUnits(t.insulin)}U`, x, ty - 2 * s - 3, 'center');
            targets.push({kind: 'insulin', key: `i${t.id ?? t.t}`, x, y: ty - s,
                label: `Insulin ${fmtUnits(t.insulin)}U at ${when(t.t)}`});
        }
        if (t.carbs > 0) {
            const cy = Math.min(padT + ph - 5 - fs, y + 10);
            setColor(cr, CARBS_COLOR);
            cr.arc(x, cy, 4.5, 0, 2 * Math.PI);
            cr.fill();
            text(cr, `${fmtUnits(t.carbs)}g`, x, cy + 5 + fs, 'center');
            targets.push({kind: 'carbs', key: `c${t.id ?? t.t}`, x, y: cy,
                label: `Carbs ${fmtUnits(t.carbs)}g at ${when(t.t)}`});
        }
    }

    // header: latest value, delta, time
    setFont(fs * 1.05);
    const last = all[all.length - 1];
    let leftEnd = padL;
    if (last) {
        const v = mmolOf(last);
        const prev = all[all.length - 2];
        let head = `${fmtGlucose(v, opts.units)} ${unitLabel(opts.units)} ${arrowFor(last)}`;
        if (prev && last.t - prev.t < 16 * 60000) {
            const d = v - mmolOf(prev);
            head += `  ${d >= 0 ? '+' : '−'}${fmtGlucose(Math.abs(d), opts.units)}`;
        }
        setColor(cr, opts.colors[rangeOf(v, opts.low, opts.high)]);
        text(cr, head, padL, fs * 1.35);
        cr.setSourceRGBA(1, 1, 1, 0.6);
        text(cr, `at ${fmtTime12(last.t)}`, padL + textWidth(cr, head) + fs, fs * 1.35);
        leftEnd = padL + textWidth(cr, head) + fs + textWidth(cr, `at ${fmtTime12(last.t)}`);
    } else {
        cr.setSourceRGBA(1, 1, 1, 0.6);
        text(cr, 'No readings yet', padL + pw / 2, padT + ph / 2, 'center');
    }
    cr.setSourceRGBA(1, 1, 1, 0.45);
    const where = v0.offsetMs > 60000 ? ` to ${fmtWhen(tEnd, nowMs)}` : '';
    const spanText = `${fmtSpan(v0.spanHours)}${where} · ${unitLabel(opts.units)}`;
    text(cr, spanText, w - padR, fs * 1.35, 'right');

    // collector status: a dot centred between the value (left) and the time span (right);
    // green connected, amber connecting / starting, red a problem.  Click it for the details.
    if (opts.status) {
        const rightStart = w - padR - textWidth(cr, spanText);
        const r = Math.max(3, fs * 0.32);
        const cx = Math.max(leftEnd + r + 4, Math.min(rightStart - r - 4, (leftEnd + rightStart) / 2));
        const cy = fs * 1.35 - fs * 0.38;
        setColor(cr, {ok: '#2ea043', wait: '#f0a020', bad: '#e04545'}[opts.status.state] ?? '#888888');
        cr.arc(cx, cy, r, 0, 2 * Math.PI);
        cr.fill();
        targets.push({kind: 'status', key: 'status', x: cx, y: cy, label: opts.status.text});
    }

    // the item that was clicked: a ring around it, and its details in a small popup next to it
    let sel = opts.selected ? targets.find(t => t.key === opts.selected) : null;
    if (!sel && opts.selected?.startsWith('g') && opts.selected.includes('@')) {   // a point on a gap line
        const [base, ms] = opts.selected.split('@');
        const g = targets.find(t => t.key === base);
        sel = g ? g.at(Number(ms)) : null;
    }
    if (sel) {
        cr.setLineWidth(2);
        cr.setSourceRGBA(1, 1, 1, 0.9);
        cr.arc(sel.x, sel.y, 7, 0, 2 * Math.PI);
        cr.stroke();
        if (opts.eventPopup ?? true) {
            setFont(fs);
            const bw = textWidth(cr, sel.label) + 14, bh = fs + 12;
            let bx = sel.x + 12, by = sel.y - bh - 10;
            if (bx + bw > w - 2)
                bx = sel.x - 12 - bw;
            if (by < 2)
                by = sel.y + 12;
            bx = Math.max(2, bx);
            cr.setSourceRGBA(0.05, 0.05, 0.06, 0.92);
            cr.rectangle(bx, by, bw, bh);
            cr.fill();
            cr.setSourceRGBA(1, 1, 1, 0.35);
            cr.setLineWidth(1);
            cr.rectangle(bx + 0.5, by + 0.5, bw - 1, bh - 1);
            cr.stroke();
            cr.setSourceRGBA(1, 1, 1, 0.95);
            text(cr, sel.label, bx + 7, by + bh / 2 + fs * 0.35);
        }
    }
    return {targets, selected: sel};
}

// ---------------------------------------------------------------- xDrip+ settings QR code
/**
 * Pulls the sync key out of the text of xDrip+'s "Show Settings QR codes" › "xDrip+ security key
 * settings only" code: 'xdpref:' + base64 of zlib-compressed JSON, or the binary 'xdp2:' variant.
 * Returns the key, or null if the text is not a QR export (then it is treated as the key itself).
 * Throws if it is a QR export without a sync key in it.
 */
export function syncKeyFromQrText(text) {
    text = (text || '').trim();
    let body, format;
    if (text.startsWith('xdpref:')) {
        body = text.slice(7);
        format = Gio.ZlibCompressorFormat.ZLIB;
    } else if (text.startsWith('xdp2:')) {
        body = text.slice(5);
        format = Gio.ZlibCompressorFormat.GZIP;
    } else {
        return null;
    }
    body = body.replace(/-/g, '+').replace(/_/g, '/').replace(/\s/g, '');
    body += '='.repeat((4 - body.length % 4) % 4);
    const packed = GLib.base64_decode(body);
    const input = new Gio.ConverterInputStream({
        base_stream: Gio.MemoryInputStream.new_from_bytes(new GLib.Bytes(packed)),
        converter: new Gio.ZlibDecompressor({format}),
    });
    const out = Gio.MemoryOutputStream.new_resizable();
    out.splice(input, Gio.OutputStreamSpliceFlags.CLOSE_SOURCE | Gio.OutputStreamSpliceFlags.CLOSE_TARGET, null);
    const data = out.steal_as_bytes().toArray();

    let prefs = {};
    if (format === Gio.ZlibCompressorFormat.ZLIB) {
        prefs = JSON.parse(new TextDecoder().decode(data));
    } else {                     // int16 count, then [int16 keylen, key, int16 vallen, value]*, big-endian
        const dv = new DataView(data.buffer, data.byteOffset, data.byteLength);
        let i = 2;
        for (let n = dv.getInt16(0); n > 0; n--) {
            const kl = dv.getInt16(i); i += 2;
            const k = new TextDecoder().decode(data.subarray(i, i + kl)); i += kl;
            const vl = dv.getInt16(i); i += 2;
            prefs[k] = new TextDecoder().decode(data.subarray(i, i + vl)); i += vl;
        }
    }
    const key = prefs.custom_sync_key;
    if (!key)
        throw new Error('this QR code has no sync key in it — use “xDrip+ security key settings only”');
    return String(key).trim();
}
