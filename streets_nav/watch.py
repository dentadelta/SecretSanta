"""Live map for a second monitor (which map: see mapconfig.json).

Watches the Screenshots folder. The moment the game finishes saving a screenshot,
the map on your other monitor jumps to where you are and which way you're facing,
and switches to the level you're on. You can switch levels yourself with the buttons on the map.
Older screenshots are permanently deleted (not sent to the Recycle Bin), so only the newest one is kept.

Only reads the PNG files the game saves. It never touches the game.

    python watch.py                 # map opens on the right-hand monitor
    python watch.py --monitor left  # or: left, right, main, or a number 1-3
    python watch.py --keep-old      # don't delete old screenshots
    python watch.py --lan           # also reachable from your phone
"""
import argparse
import ctypes
import io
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
DATA = HERE / "data"
POLL_SECONDS = 0.25
PNG_END = b"IEND\xaeB`\x82"

CFG = json.loads((HERE / "mapconfig.json").read_text(encoding="utf8"))
# Levels and the heights (game y) they cover, from tarkov.dev's layers. A level only counts where that
# level has floor (its footprint mask), so open ground at the same height stays on the ground level.
FLOOR_NAMES = {CFG["ground"]["id"]: CFG["ground"]["name"], **{lv["id"]: lv["name"] for lv in CFG["levels"]}}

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


# ---------- map ----------

class LevelMap:
    """Game (x, z) -> pixel on the map picture, and which level you're on."""

    def __init__(self):
        fl = json.loads((DATA / "floors.json").read_text(encoding="utf8"))
        self.A = fl["game_to_px"]
        self.width, self.height, self.step, self.min_zoom = fl["width"], fl["height"], fl["mask_step"], fl["min_zoom"]
        self.floors = fl["floors"]
        self.levels = [lv for lv in CFG["levels"] if lv["id"] in self.floors]
        self.places = json.loads((DATA / "places.json").read_text(encoding="utf8"))
        gp = DATA / "ground.json"   # street heights (only maps that need them: build_ground.py)
        self.ground = json.loads(gp.read_text(encoding="utf8")) if gp.exists() else []

    def to_px(self, x, z):
        a = self.A
        return a[0][0] * x + a[0][1] * z + a[0][2], a[1][0] * x + a[1][1] * z + a[1][2]

    def _inside(self, floor, u, v):
        f = self.floors[floor]
        bx0, by0, _, _ = f["box"]
        r, c = int((v - by0) // self.step), int((u - bx0) // self.step)
        rows = f["mask"]
        return 0 <= r < len(rows) and 0 <= c < len(rows[0]) and rows[r][c] == "1"

    def ground_at(self, x, z):
        """Street height near (x, z), from where you spawn and extract (build_ground.py). None if not known."""
        if not self.ground:
            return None
        near = sorted(self.ground, key=lambda p: (p[0] - x) ** 2 + (p[2] - z) ** 2)[:4]
        return sorted(p[1] for p in near)[len(near) // 2 - 1 if len(near) > 1 else 0]

    def _band(self, lv, x, y, z):
        """(height range, your height) for a level. Most use the game height; levels with "above_ground"
        use how far above the street nearby you are (Streets is hilly: the street is anywhere from -2 to +4 m)."""
        if "above_ground" in lv:
            g = self.ground_at(x, z)
            return lv["above_ground"], y - (g if g is not None else 0)
        return lv["y"], y

    def floor_at(self, x, y, z):
        u, v = self.to_px(x, z)
        here = [(lv, *self._band(lv, x, y, z)) for lv in self.levels if self._inside(lv["id"], u, v)]
        for lv, rng, h in here:                      # a level covering this height and this spot
            if rng[0] <= h < rng[1]:
                return lv["id"]
        # Higher than the levels drawn here (e.g. that wing has no 3rd floor): the highest upper floor below you.
        upper = [(rng[0], lv) for lv, rng, h in here if -999 < rng[0] <= h]
        if upper:
            return max(upper, key=lambda t: t[0])[1]["id"]
        return CFG["ground"]["id"]

    def nearest(self, x, z, floor, n=3):
        out = []
        b = self.to_px(x, z)
        for p in self.places:
            a = self.to_px(p["x"], p["z"])
            _, word = compass(b[0] - a[0], b[1] - a[1])   # direction from the place to you
            out.append((math.hypot(p["x"] - x, p["z"] - z), p["name"], word))
        return sorted(out)[:n]


def describe(im, name):
    shot = parse_name(name)
    a = im.to_px(shot["x"], shot["z"])
    b = im.to_px(shot["x"] + shot["fx"], shot["z"] + shot["fz"])
    bearing, word = compass(b[0] - a[0], b[1] - a[1])
    floor = im.floor_at(shot["x"], shot["y"], shot["z"])
    return {
        "file": name, "time": shot["time"], "seen": (SHOTS / name).stat().st_mtime,
        "x": round(shot["x"], 2), "y": round(shot["y"], 2), "z": round(shot["z"], 2),
        "fx": round(shot["fx"], 4), "fz": round(shot["fz"], 4), "pitch": round(shot["pitch"], 1),
        "bearing": round(bearing), "facing": word, "floor": floor, "floorName": FLOOR_NAMES[floor],
        "near": [{"m": round(d), "dir": w, "place": p} for d, p, w in im.nearest(shot["x"], shot["z"], floor)],
        "above": above_street(im, shot["x"], shot["y"], shot["z"]),
    }


def above_street(im, x, y, z):
    """How high above the street nearby you are (m): the 3D view lifts your dot by this much."""
    g = im.ground_at(x, z) if hasattr(im, "ground_at") else None
    return 0.0 if g is None else round(max(0.0, y - g), 1)


def publish(entry=None, exfils=None):
    with cond:
        if entry is not None:
            state["shot"] = entry
        if exfils is not None:
            state["exfils"] = exfils
        state["page"] = page_stamp()
        state["version"] += 1
        cond.notify_all()


def page_stamp():
    return (WEB / "index.html").stat().st_mtime


# ---------- extract list (double-tap O in game) ----------

EXFIL_FILE = DATA / "exfils.json"
OCR_PS1 = HERE / "ocr.ps1"
# Every extract on this map (built from game data by build_extracts.py). Co-op extracts and transits are skipped.
EXTRACTS = {e["name"]: e for e in json.loads((DATA / "extracts.json").read_text(encoding="utf8"))["extracts"]}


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
    """OCR the top-right of a screenshot. Returns the extract list if it's the 'Find an extraction point' screen."""
    import difflib
    tmp = DATA / "ocr_crop.png"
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
        # EXFIL01 / EXIT01 row labels. Upper case only, so the word "Exfil" in "Railway Exfil" stays.
        name = re.sub(r"\b[A-Z]*(XFIL|XIT)\s*[0-9OIL]{0,2}\b", " ", raw)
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


def watcher(im, keep_old):
    current = None
    while True:
        try:
            names = tarkov_shots()
            newest = names[-1] if names else None
            # Plot straight away: no delay, and no text reading (that only runs when you press 'Read extracts').
            if newest and newest != current and is_complete(SHOTS / newest):
                entry = describe(im, newest)
                publish(entry)
                current = newest
                n = entry["near"][0]
                print(f"[{time.strftime('%H:%M:%S')}] {entry['floorName']}: {n['m']} m {n['dir']} of {n['place']}, "
                      f"facing {entry['facing']} ({entry['bearing']}°)")
                if not keep_old:
                    old = [SHOTS / x for x in names[:-1] + menu_shots()]
                    threading.Thread(target=delete_old, args=(old,), daemon=True).start()
            if page_stamp() != state.get("page"):
                publish()   # page file was updated: open windows reload themselves
        except Exception as e:  # keep watching whatever happens
            print("[watch error]", e)
        time.sleep(POLL_SECONDS)


_photo_cache = {}


def small_photo(path):
    """The screenshot shrunk to 640 px wide JPEG: far less for the browser to decode than the 1080p PNG."""
    key = (path.name, path.stat().st_mtime)
    if key not in _photo_cache:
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

TILE_SETS = tuple([CFG["ground"]["id"]] + [lv["id"] for lv in CFG["levels"]] + ["3d"])
WARP3D = HERE / "data" / "s3d" / "warp.json"   # the 3D picture's fit (build_3d.py); no file = flat map only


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
        if p.startswith("/tiles/"):
            parts = p.split("/")[2:]   # set, z, x, y.jpg
            if (len(parts) == 4 and parts[0] in TILE_SETS and parts[3].endswith(".jpg")
                    and all(re.fullmatch(r"-?\d+", q) for q in (parts[1], parts[2], parts[3][:-4]))):
                f = DATA / "tiles" / parts[0] / parts[1] / parts[2] / parts[3]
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
        self.send(404, b"not found", "text/plain")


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
    profile = DATA / "browser-window"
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
    ap.add_argument("--port", type=int, default=CFG["port"])
    ap.add_argument("--monitor", default="right", help="left, right, main, or a number counted from the left")
    ap.add_argument("--keep-old", action="store_true", help="don't delete old screenshots")
    ap.add_argument("--lan", action="store_true", help="allow other devices on your network (e.g. your phone)")
    ap.add_argument("--no-window", action="store_true", help="don't open the map window")
    a = ap.parse_args()

    lower_priority()
    im = LevelMap()
    host = "0.0.0.0" if a.lan else "127.0.0.1"
    ThreadingHTTPServer.daemon_threads = True
    srv = QuietServer((host, a.port), Handler)
    srv.meta = {"width": im.width, "height": im.height, "A": im.A,
                "boxes": {k: v["box"] for k, v in im.floors.items()}, "floorNames": FLOOR_NAMES,
                "title": CFG["title"], "ground": CFG["ground"]["id"], "minZoom": im.min_zoom,
                "buttons": [b for b in CFG["buttons"] if b == CFG["ground"]["id"] or b in im.floors]}
    srv.meta["places"] = [{"name": p["name"], "x": p["x"], "z": p["z"], "where": p.get("where", "any")} for p in im.places ]   # names shown on the map
    srv.pinmap = im
    state["pins"] = load_pins()
    hz = HERE / "data" / "hazards.json"   # danger areas (build_hazards.py)
    srv.meta["hazards"] = json.loads(hz.read_text(encoding="utf8")) if hz.exists() else []
    if WARP3D.exists() and (DATA / "tiles" / "3d").is_dir():
        srv.meta["view3d"] = json.loads(WARP3D.read_text(encoding="utf8"))
    saved =json.loads(EXFIL_FILE.read_text(encoding="utf8")) if EXFIL_FILE.exists() else {"time": None, "list": []}
    publish(exfils=saved)

    print(f"Watching {SHOTS}")
    print("Old screenshots: " + ("kept" if a.keep_old else "permanently deleted when a new one arrives"))
    threading.Thread(target=watcher, args=(im, a.keep_old), daemon=True).start()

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
