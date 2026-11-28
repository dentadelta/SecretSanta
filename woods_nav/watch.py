"""Woods live map for a second monitor.

Watches the Screenshots folder. The moment the game finishes saving a screenshot,
the map on your other monitor jumps to where you are and which way you're facing.
Older screenshots are permanently deleted (not sent to the Recycle Bin), so only the newest one is kept.

Only reads the PNG files the game saves. It never touches the game.

    python woods_nav\\watch.py                 # map opens on the right-hand monitor
    python woods_nav\\watch.py --monitor left  # or: left, right, main, or a number 1-3
    python woods_nav\\watch.py --keep-old      # don't delete old screenshots
    python woods_nav\\watch.py --lan           # also reachable from your phone
"""
import argparse
import ctypes
import json
import math
import os
import re
import socket
import subprocess
import threading
import time
import webbrowser
from ctypes import wintypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse


class QuietServer(ThreadingHTTPServer):
    """Web server that doesn't print a scary error when the map window closes a connection
    (switching maps, reloading or closing the window). That's normal, nothing is broken."""

    def handle_error(self, request, client_address):
        import sys
        if isinstance(sys.exc_info()[1], ConnectionError):   # aborted / reset / broken pipe
            return
        super().handle_error(request, client_address)


from PIL import Image

from locate import HERE, NAME_RE, SHOTS, compass, parse_name

WEB = HERE / "web"
RE3 = HERE / "data" / "re3mr"
POLL_SECONDS = 0.25
PNG_END = b"IEND\xaeB`\x82"

cond = threading.Condition()
state = {"version": 0, "shot": None}


# ---------- screenshots ----------

def is_complete(path):
    """True once the game has finished writing the PNG (it ends with the IEND chunk)."""
    try:
        with open(path, "rb") as f:
            f.seek(-len(PNG_END), os.SEEK_END)
            return f.read() == PNG_END
    except OSError:
        return False


def tarkov_shots():
    """Screenshots the game saved (only files whose names carry coordinates)."""
    out = []
    with os.scandir(SHOTS) as it:
        for e in it:
            if e.is_file() and e.name.lower().endswith(".png") and NAME_RE.match(e.name):
                out.append((e.stat().st_mtime, e.name))
    out.sort()
    return [n for _, n in out]


# Any screenshot the game saved, e.g. "2026-11-21[14-08]_7.95 (0).png" from a menu or loading screen (no position in it).
GAME_SHOT_RE = re.compile(r"^\d{4}-\d{2}-\d{2}\[\d{2}-\d{2}\]_.*\.png$", re.IGNORECASE)


def menu_shots():
    """Screenshots the game saved outside a raid (menus, loading screen, hideout): no position, so the map can't use them."""
    with os.scandir(SHOTS) as it:
        return [e.name for e in it if e.is_file() and GAME_SHOT_RE.match(e.name) and not NAME_RE.match(e.name)]


def delete_old(paths):
    """Permanently delete old screenshots (like Shift+Delete: they don't go to the Recycle Bin).

    Only ever called with screenshots the game saved (its own date-stamped names) in the Screenshots folder."""
    for p in paths:
        if p.name in reading:
            continue   # still being read for extracts; it goes next time
        for _ in range(5):   # the game or a viewer may still have it open for a moment
            try:
                p.unlink(missing_ok=True)
                break
            except PermissionError:
                time.sleep(0.5)
            except OSError as e:
                print(f"[delete] could not delete {p.name}: {e}")
                break


FIXES = RE3 / "corrections.json"
SIGMA_M, W0 = 60.0, 0.05     # how far a correction reaches (m), and how strongly it applies


def inv3(m):
    (a, b, c), (d, e, f), (g, h, i) = m
    A, B, C = e * i - f * h, -(d * i - f * g), d * h - e * g
    det = a * A + b * B + c * C
    return [[A / det, -(b * i - c * h) / det, (b * f - c * e) / det],
            [B / det, (a * i - c * g) / det, -(a * f - c * d) / det],
            [C / det, -(a * h - b * g) / det, (a * e - b * d) / det]]


class Re3mrMap:
    """Game (x, z) -> pixel on re3mr's Woods image.

    A flat fit (calibrate.py) plus local corrections: the exit markers and every
    "Fix my position" click pull the map into line around themselves, fading out
    with distance (Gaussian, SIGMA_M)."""

    def __init__(self):
        self.cal = json.loads((RE3 / "calibration.json").read_text(encoding="utf8"))
        self.H = [[r[0], r[2], r[3]] for r in self.cal["camera"]]
        self.Hi = inv3(self.H)
        self.reload()

    @staticmethod
    def _apply(m, a, b):
        u, v, w = (r[0] * a + r[1] * b + r[2] for r in m)
        return u / w, v / w

    def reload(self):
        self.fixes = json.loads(FIXES.read_text(encoding="utf8")) if FIXES.exists() else []
        pts = [(p["game"][0], p["game"][2], p["px"][0], p["px"][1]) for p in self.cal["points"]]
        pts += [(f["x"], f["z"], f["u"], f["v"]) for f in self.fixes]
        self.ctrl = []
        for x, z, u, v in pts:
            bu, bv = self._apply(self.H, x, z)
            self.ctrl.append((x, z, u - bu, v - bv))
        self.places = []
        for p in self.cal["places"]:
            if "px" in p:   # a label read off the image: find its game position through the corrected map
                gx, gz = self.to_game(*p["px"])
                self.places.append({"name": p["name"], "x": gx, "z": gz})
            else:
                self.places.append(p)

    def corr(self, x, z):
        sw, su, sv = W0, 0.0, 0.0
        for cx, cz, ru, rv in self.ctrl:
            w = math.exp(-((x - cx) ** 2 + (z - cz) ** 2) / (2 * SIGMA_M ** 2))
            sw += w; su += w * ru; sv += w * rv
        return su / sw, sv / sw

    def to_px(self, x, z):
        bu, bv = self._apply(self.H, x, z)
        cu, cv = self.corr(x, z)
        return bu + cu, bv + cv

    def to_game(self, u, v):
        x, z = self._apply(self.Hi, u, v)
        for _ in range(10):
            cu, cv = self.corr(x, z)
            x, z = self._apply(self.Hi, u - cu, v - cv)
        return x, z

    def model(self):
        return {"H": self.H, "ctrl": self.ctrl, "sigma": SIGMA_M, "w0": W0, "fixes": len(self.fixes)}

    def add_fix(self, x, z, u, v, file):
        self.fixes.append({"x": round(x, 2), "z": round(z, 2), "u": round(u, 1), "v": round(v, 1),
                           "file": file, "added": time.strftime("%Y-%m-%d %H:%M:%S")})
        FIXES.write_text(json.dumps(self.fixes, indent=1), encoding="utf8")
        self.reload()

    def undo_fix(self):
        if self.fixes:
            self.fixes.pop()
            FIXES.write_text(json.dumps(self.fixes, indent=1), encoding="utf8")
            self.reload()

    def nearest(self, x, z, n=3):
        out = []
        for p in self.places:
            a, b = self.to_px(p["x"], p["z"]), self.to_px(x, z)
            _, word = compass(b[0] - a[0], b[1] - a[1])   # direction from the place to you
            out.append((math.hypot(p["x"] - x, p["z"] - z), p["name"], word))
        return sorted(out)[:n]


def describe(wm, name):
    shot = parse_name(name)
    a = wm.to_px(shot["x"], shot["z"])
    b = wm.to_px(shot["x"] + shot["fx"], shot["z"] + shot["fz"])
    bearing, word = compass(b[0] - a[0], b[1] - a[1])
    return {
        "file": name, "time": shot["time"], "seen": (SHOTS / name).stat().st_mtime,
        "x": round(shot["x"], 2), "y": round(shot["y"], 2), "z": round(shot["z"], 2),
        "fx": round(shot["fx"], 4), "fz": round(shot["fz"], 4), "pitch": round(shot["pitch"], 1),
        "bearing": round(bearing), "facing": word,
        "near": [{"m": round(d), "dir": w, "place": p} for d, p, w in wm.nearest(shot["x"], shot["z"])],
    }


def publish(entry=None, model=None, exfils=None):
    with cond:
        if entry is not None:
            state["shot"] = entry
        if model is not None:
            state["model"] = model
        if exfils is not None:
            state["exfils"] = exfils
        state["page"] = page_stamp()
        state["version"] += 1
        cond.notify_all()


def page_stamp():
    return (WEB / "index.html").stat().st_mtime


# ---------- extract list (double-tap O in game) ----------

EXFIL_FILE = HERE / "data" / "exfils.json"
OCR_PS1 = HERE / "ocr.ps1"
# Every Woods extract (built from game data by build_extracts.py). Co-op extracts and transits are skipped.
EXTRACTS = {e["name"]: e for e in json.loads((HERE / "data" / "extracts.json").read_text(encoding="utf8"))["extracts"]}


def _norm(s):
    s = re.sub(r"\((flare|co-?op|car)\)", "", s.lower().replace("ø", "0"))
    s = re.sub(r"^the ", "", s.strip())
    return "".join(ch for ch in s if ch.isalnum())

def _fold(s):
    """Letters the text reader mixes up with digits count as the same (ZB-1011 is often read as ZB-IØII)."""
    return s.translate(str.maketrans("ilo", "110"))


def green_bar_share(im):
    """Share of the top-right header strip that is the bright green 'Find an extraction point' bar."""
    W, Hh = im.size
    bar = im.convert("RGB").crop((int(W * 0.71), int(Hh * 0.008), int(W * 0.92), int(Hh * 0.05))).resize((120, 12))
    px = list(bar.getdata())
    return sum(1 for r, g, b in px if g > 110 and g - r > 25 and b < 70) / len(px)


def read_exfil_screen(path):
    """OCR the top-right of a screenshot. Returns the extract list if it's the 'Find an extraction point' screen.

    A cheap colour check runs first, so the (heavier) text reading only happens on extract-list screenshots."""
    import difflib
    tmp = HERE / "data" / "ocr_crop.png"
    with Image.open(path) as im:
        if green_bar_share(im) < 0.4:
            return None
        W, Hh = im.size
        c = im.convert("RGB").crop((int(W * 0.69), 0, W, int(Hh * 0.55)))
        c.resize((c.width * 2, c.height * 2), Image.LANCZOS).save(tmp)
    try:
        out = subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(OCR_PS1), str(tmp)],
                             capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
                             | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    lines = [l.strip() for l in out.splitlines() if l.strip()]
    keys = {_fold(_norm(k)): k for k in EXTRACTS}
    found = []
    # Row labels differ (PMC "EXFIL01", scav "EXIT01") and the reader sometimes puts the label and
    # the name on separate lines, so: drop labels and timers, then look for a known extract name.
    for l in lines:
        raw = l.replace("Ø", "0").replace("ø", "0")
        low = raw.lower()
        if "transit" in low or "ransit" in low or "co-op" in low or "coop" in low:
            continue
        name = re.sub(r"(?i)\b[a-z]*(xfil|xit)\s*[0-9oil]{0,2}\b", " ", raw)      # EXFIL01 / EXIT01 labels
        name = re.sub(r"[\d?]{1,2}:[\d?]{2}:[\d?]{2}", " ", name)                   # timers like 0:34:36 or ??:??:??
        name = re.sub(r"^\W+", "", name).strip()
        if len(_norm(name)) < 3:
            continue
        best = difflib.get_close_matches(_fold(_norm(name)), list(keys), n=1, cutoff=0.75)
        if not best:
            continue
        e = EXTRACTS[keys[best[0]]]
        if e["kind"] == "coop" or e["name"] in [f["name"] for f in found]:
            continue
        found.append({"name": e["name"], "x": e["x"], "z": e["z"], "kind": e["kind"]})
    return found


reading = set()   # screenshots still being read; delete_old leaves them alone until the next round


def handle_exfils(path):
    """Read the extract list from one screenshot (only when you press 'Read extracts'). Returns a short message."""
    reading.add(path.name)
    try:
        found = read_exfil_screen(path)
    finally:
        reading.discard(path.name)
    if found is None:
        return False, "Your latest screenshot isn't the extract list. Double-tap O, take a screenshot, then press the button."
    if not found:   # the screen was there but no names could be read: keep the circles you have
        return False, "Saw the extract list but couldn't read any names. Kept your previous circles."
    ex = {"time": time.strftime("%H:%M"), "list": found}
    EXFIL_FILE.write_text(json.dumps(ex, indent=1), encoding="utf8")
    publish(exfils=ex)
    names = ", ".join(f["name"] for f in found)
    print(f"[exfil] {len(found)} extract(s): {names}")
    return True, f"Circled {len(found)}: {names}"


def watcher(wm, keep_old):
    current = None
    while True:
        try:
            names = tarkov_shots()
            newest = names[-1] if names else None
            # Plot straight away: no delay, and no text reading (that only runs when you press 'Read extracts').
            if newest and newest != current and is_complete(SHOTS / newest):
                entry = describe(wm, newest)
                publish(entry)
                current = newest
                n = entry["near"][0]
                print(f"[{time.strftime('%H:%M:%S')}] {n['m']} m {n['dir']} of {n['place']}, facing {entry['facing']} ({entry['bearing']}°)")
                if not keep_old:
                    old = [SHOTS / x for x in names[:-1] + menu_shots()]
                    threading.Thread(target=delete_old, args=(old,), daemon=True).start()
            if page_stamp() != state.get("page"):
                publish()   # page file was updated: open windows reload themselves
        except Exception as e:  # keep watching whatever happens
            print("[watch error]", e)
        time.sleep(POLL_SECONDS)


# ---------- ready-made map pictures (the page just shows them; far cheaper than an interactive map) ----------

VIEW_SCALE = 2 ** -0.5               # map zoom: re3mr pixels shown per screen pixel
MINI_W, MINI_H = 420, 216
MINI_REGION = (0.08, 0.06, 1.0, 0.765)   # play area on re3mr's image (fractions), without title and legend
_view = {"base": None, "cache": {}}


def view_base():
    """re3mr's map pre-shrunk to the view zoom, kept in memory (built once, then loaded from disk)."""
    if _view["base"] is None:
        f = RE3 / "view_base.jpg"
        if not f.exists():
            Image.MAX_IMAGE_PIXELS = None
            with Image.open(RE3 / "WoodsRe3mr.jpg") as im:
                im.convert("RGB").resize((round(im.width * VIEW_SCALE), round(im.height * VIEW_SCALE)),
                                         Image.LANCZOS).save(f, quality=88)
        with Image.open(f) as im:
            _view["base"] = im.convert("RGB")
    return _view["base"]


def render_view(u, v, w, h):
    """The map around re3mr pixel (u, v), w x h screen pixels, as JPEG bytes."""
    key = (u, v, w, h)
    if key not in _view["cache"]:
        import io
        cx, cy = u * VIEW_SCALE, v * VIEW_SCALE
        img = view_base().crop((round(cx - w / 2), round(cy - h / 2), round(cx - w / 2) + w, round(cy - h / 2) + h))
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=82)
        _view["cache"] = {key: buf.getvalue()}
    return _view["cache"][key]


def render_mini(width, height):
    f = RE3 / "mini.jpg"
    if not f.exists():
        Image.MAX_IMAGE_PIXELS = None
        x0, y0, x1, y1 = MINI_REGION
        with Image.open(RE3 / "WoodsRe3mr.jpg") as im:
            im.convert("RGB").crop((round(x0 * width), round(y0 * height), round(x1 * width), round(y1 * height))) \
              .resize((MINI_W, MINI_H), Image.LANCZOS).save(f, quality=85)
    return f.read_bytes()


_photo_cache = {}


def small_photo(path):
    """The screenshot shrunk to 640 px wide JPEG: far less for the browser to decode than the 1080p PNG."""
    key = (path.name, path.stat().st_mtime)
    if key not in _photo_cache:
        import io
        with Image.open(path) as im:
            im = im.convert("RGB")
            im.thumbnail((640, 640))
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=80)
        _photo_cache.clear()
        _photo_cache[key] = buf.getvalue()
    return _photo_cache[key]


def lower_priority(pid=None):
    """Below-normal CPU priority, so the game always wins."""
    try:
        import psutil
        psutil.Process(pid).nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    except Exception:
        pass


# ---------- web server ----------

# ---------- your own pins (saved in data/pins.json) ----------

PINS_FILE = HERE / "data" / "pins.json"


def load_pins():
    try:
        return json.loads(PINS_FILE.read_text(encoding="utf8"))
    except (OSError, ValueError):
        return []


def save_pins(pins):
    PINS_FILE.write_text(json.dumps(pins, indent=1, ensure_ascii=False), encoding="utf8")
    with cond:
        state["pins"] = pins
        state["version"] += 1
        cond.notify_all()


def px_to_game(m, u, v):
    """Map picture pixel -> game (x, z)."""
    if hasattr(m, "to_game"):
        return m.to_game(u, v)
    a = m.A
    det = a[0][0] * a[1][1] - a[0][1] * a[1][0]
    du, dv = u - a[0][2], v - a[1][2]
    return (a[1][1] * du - a[0][1] * dv) / det, (-a[1][0] * du + a[0][0] * dv) / det


def handle_pins(path, data, m):
    pins = load_pins()
    if path == "/pins/add":
        u, v = float(data["u"]), float(data["v"])
        x, z = px_to_game(m, u, v)
        name = str(data.get("name") or "").strip()[:40] or f"Pin {len(pins) + 1}"
        pins.append({"id": int(time.time() * 1000), "name": name, "u": round(u, 1), "v": round(v, 1),
                     "x": round(x, 2), "z": round(z, 2), "floor": data.get("floor"), "added": time.strftime("%Y-%m-%d %H:%M")})
    elif path == "/pins/rename":
        for p in pins:
            if p["id"] == data["id"]:
                p["name"] = str(data.get("name") or "").strip()[:40] or p["name"]
    elif path == "/pins/delete":
        pins = [p for p in pins if p["id"] != data["id"]]
    save_pins(pins)
    return pins


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, body, ctype, cache=False):
        try:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "max-age=86400" if cache else "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except (ConnectionError, OSError):
            pass  # page closed or reloaded

    def do_GET(self):
        url = urlparse(self.path)
        p = unquote(url.path)
        if p in ("/", "/index.html"):
            return self.send(200, (WEB / "index.html").read_bytes(), "text/html; charset=utf-8")
        if p == "/meta.json":
            return self.send(200, json.dumps(self.server.meta).encode(), "application/json")
        if p == "/view.jpg":
            q = parse_qs(url.query)
            try:
                u, v = int(q["u"][0]), int(q["v"][0])
                w, h = min(max(int(q["w"][0]), 100), 3840), min(max(int(q["h"][0]), 100), 2160)
            except (KeyError, ValueError):
                return self.send(400, b"bad request", "text/plain")
            return self.send(200, render_view(u, v, w, h), "image/jpeg")
        if p == "/mini.jpg":
            return self.send(200, render_mini(self.server.wm.cal["width"], self.server.wm.cal["height"]), "image/jpeg", cache=True)
        if p.startswith("/tiles/"):
            parts = p.split("/")[2:]   # z, x, y.jpg
            if len(parts) == 3 and all(re.fullmatch(r"-?\d+", q) for q in (parts[0], parts[1], parts[2][:-4])) and parts[2].endswith(".jpg"):
                f = RE3 / "tiles" / parts[0] / parts[1] / parts[2]
                if f.is_file():
                    return self.send(200, f.read_bytes(), "image/jpeg", cache=True)
            return self.send(404, b"", "text/plain")
        if p == "/state":
            # Long poll: answer as soon as there's a newer screenshot than the page has.
            try:
                have = int(parse_qs(url.query).get("v", ["-1"])[0])
            except ValueError:
                have = -1
            with cond:
                cond.wait_for(lambda: state["version"] != have, timeout=20)
                body = json.dumps(state).encode()
            return self.send(200, body, "application/json")
        if p.startswith("/shot/"):
            name = Path(p).name
            with cond:
                ok = state["shot"] and state["shot"]["file"] == name
            if ok and (SHOTS / name).is_file():
                return self.send(200, small_photo(SHOTS / name), "image/jpeg")
        self.send(404, b"not found", "text/plain")

    def do_POST(self):
        p = urlparse(self.path).path
        wm = self.server.wm
        if p.startswith("/pins/"):   # your own pins
            try:
                n = int(self.headers.get("Content-Length", 0))
                data = json.loads(self.rfile.read(min(n, 4000)) or b"{}")
                pins = handle_pins(p, data, self.server.pinmap)
            except (ValueError, KeyError, TypeError) as e:
                return self.send(400, json.dumps({"error": str(e)}).encode(), "application/json")
            return self.send(200, json.dumps(pins).encode(), "application/json")
        if p == "/read-exfils":   # the 'Read extracts' button
            with cond:
                shot = state["shot"]
            if not shot or not (SHOTS / shot["file"]).is_file():
                body = {"ok": False, "message": "No screenshot to read yet."}
            else:
                ok, msg = handle_exfils(SHOTS / shot["file"])
                body = {"ok": ok, "message": msg}
            return self.send(200, json.dumps(body).encode(), "application/json")
        if p == "/clear-exfils":
            EXFIL_FILE.unlink(missing_ok=True)
            publish(exfils={"time": None, "list": []})
            return self.send(200, b"{}", "application/json")
        if p not in ("/fix", "/unfix"):
            return self.send(404, b"not found", "text/plain")
        with cond:
            shot = state["shot"]
        if p == "/fix":
            try:
                n = int(self.headers.get("Content-Length", 0))
                data = json.loads(self.rfile.read(min(n, 2000)))
                u, v = float(data["u"]), float(data["v"])
            except (ValueError, KeyError, TypeError):
                return self.send(400, b"bad request", "text/plain")
            if not shot or not (0 <= u <= wm.cal["width"] and 0 <= v <= wm.cal["height"]):
                return self.send(400, b"no screenshot yet, or click outside the map", "text/plain")
            wm.add_fix(shot["x"], shot["z"], u, v, shot["file"])
            print(f"[fix] correction #{len(wm.fixes)} saved for {shot['time']}")
        else:
            wm.undo_fix()
            print(f"[fix] last correction removed ({len(wm.fixes)} left)")
        entry = describe(wm, shot["file"]) if shot and (SHOTS / shot["file"]).is_file() else None
        if entry:
            entry["seen"] = shot["seen"]
        publish(entry, wm.model())
        self.send(200, json.dumps({"fixes": len(wm.fixes)}).encode(), "application/json")


# ---------- second-monitor window ----------

def monitors():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except (AttributeError, OSError):
        pass

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                    ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]

    found = []
    PROC = ctypes.WINFUNCTYPE(ctypes.c_int, wintypes.HMONITOR, wintypes.HDC,
                              ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)

    def cb(h, *_):
        mi = MONITORINFO()
        mi.cbSize = ctypes.sizeof(MONITORINFO)
        ctypes.windll.user32.GetMonitorInfoW(h, ctypes.byref(mi))
        w = mi.rcWork
        found.append({"primary": bool(mi.dwFlags & 1), "x": w.left, "y": w.top,
                      "w": w.right - w.left, "h": w.bottom - w.top})
        return 1

    ctypes.windll.user32.EnumDisplayMonitors(None, None, PROC(cb), 0)
    found.sort(key=lambda m: m["x"])  # left to right
    return found


def pick_monitor(choice):
    mons = monitors()
    if not mons:
        return None
    main_i = next((i for i, m in enumerate(mons) if m["primary"]), 0)
    if choice == "main":
        return mons[main_i]
    if choice == "left":
        return mons[main_i - 1] if main_i > 0 else mons[main_i]
    if choice == "right":
        return mons[main_i + 1] if main_i + 1 < len(mons) else (mons[main_i - 1] if main_i > 0 else mons[main_i])
    if choice.isdigit() and 1 <= int(choice) <= len(mons):
        return mons[int(choice) - 1]
    return mons[main_i]


def open_window(url, choice):
    browsers = [Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / r"Microsoft\Edge\Application\msedge.exe",
                Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / r"Google\Chrome\Application\chrome.exe"]
    exe = next((b for b in browsers if b.exists()), None)
    mon = pick_monitor(choice)
    if not exe or not mon:
        webbrowser.open(url)
        return
    profile = HERE / "data" / "browser-window"
    subprocess.Popen([str(exe), f"--app={url}", f"--user-data-dir={profile}",
                      f"--window-position={mon['x']},{mon['y']}", f"--window-size={mon['w']},{mon['h']}",
                      "--no-first-run", "--no-default-browser-check",
                      # Keep the map live while a full-screen game has focus: by default Edge decides
                      # windows on other monitors are "hidden" and pauses them.
                      "--disable-features=CalculateNativeWinOcclusion",
                      "--disable-backgrounding-occluded-windows",
                      "--disable-renderer-backgrounding",
                      "--disable-background-timer-throttling"],
                     creationflags=getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0))
    threading.Thread(target=_lower_window_priority, args=(profile,), daemon=True).start()
    print(f"Map window opened on the {choice} monitor (press F11 there for full screen).")


def _lower_window_priority(profile):
    """Edge starts helper processes after launch; give every one of this window's processes low priority."""
    try:
        import psutil
    except ImportError:
        return
    for _ in range(10):
        time.sleep(3)
        for pr in psutil.process_iter(["name", "cmdline"]):
            try:
                if pr.info["name"] == "msedge.exe" and any(str(profile) in a for a in (pr.info["cmdline"] or [])):
                    if pr.nice() != psutil.BELOW_NORMAL_PRIORITY_CLASS:
                        pr.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
            except (psutil.Error, OSError):
                pass


def lan_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--monitor", default="right", help="left, right, main, or a number counted from the left")
    ap.add_argument("--keep-old", action="store_true", help="don't delete old screenshots")
    ap.add_argument("--lan", action="store_true", help="allow other devices on your network (e.g. your phone)")
    ap.add_argument("--no-window", action="store_true", help="don't open the map window")
    a = ap.parse_args()

    lower_priority()
    wm = Re3mrMap()
    host = "0.0.0.0" if a.lan else "127.0.0.1"
    ThreadingHTTPServer.daemon_threads = True
    srv = QuietServer((host, a.port), Handler)
    srv.meta = {"width": wm.cal["width"], "height": wm.cal["height"], "scale": VIEW_SCALE,
                "mini": {"region": MINI_REGION, "w": MINI_W, "h": MINI_H}}
    view_base()   # load the map picture now, not on the first screenshot
    srv.wm = wm
    srv.pinmap = wm
    state["pins"] = load_pins()
    hz = HERE / "data" / "hazards.json"   # danger areas (build_hazards.py)
    srv.meta["hazards"] = json.loads(hz.read_text(encoding="utf8")) if hz.exists() else []
    saved = json.loads(EXFIL_FILE.read_text(encoding="utf8")) if EXFIL_FILE.exists() else {"time": None, "list": []}
    publish(model=wm.model(), exfils=saved)

    print(f"Watching {SHOTS}")
    print("Old screenshots: " + ("kept" if a.keep_old else "permanently deleted when a new one arrives"))
    threading.Thread(target=watcher, args=(wm, a.keep_old), daemon=True).start()

    url = f"http://127.0.0.1:{a.port}/"
    print(f"Live map: {url}")
    if a.lan and lan_ip():
        print(f"On your phone (same Wi-Fi): http://{lan_ip()}:{a.port}/")
    if not a.no_window:
        open_window(url, a.monitor)
    print("Press your screenshot key in game. Close this window to stop.")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("Stopped.")


if __name__ == "__main__":
    main()
