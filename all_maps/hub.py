"""All maps in one window: pick the map from a drop-down at the top instead of starting each map on its own.

Only the chosen map runs (its own watch.py, started in the background without a window); picking another map
stops it and starts the new one. Everything is shown through this one address, so pins, Read extracts and the
rest work exactly as in each map's own window.

    python hub.py                 opens the window on the right-hand monitor
    python hub.py --monitor main  (or left, or a number counted from the left)
    python hub.py --no-window     just the server: open http://127.0.0.1:8760/ yourself
"""
import argparse
import ctypes
import http.client
import json
import os
import subprocess
import sys
import threading
import time
import webbrowser
from ctypes import wintypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse


class QuietServer(ThreadingHTTPServer):
    """Web server that doesn't print a scary error when the map window closes a connection
    (switching maps, reloading or closing the window). That's normal, nothing is broken."""

    def handle_error(self, request, client_address):
        import sys
        if isinstance(sys.exc_info()[1], ConnectionError):   # aborted / reset / broken pipe
            return
        super().handle_error(request, client_address)


HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
DATA = HERE / "data"
LAST = DATA / "last.json"
PORT = 8760

# key: (name in the list, folder, that map's own port)
MAPS = {
    "customs": ("Customs", "customs_nav", 8772),
    "factory": ("Factory", "factory_nav", 8770),
    "groundzero": ("Ground Zero", "groundzero_nav", 8767),
    "interchange": ("Interchange", "interchange_nav", 8766),
    "lighthouse": ("Lighthouse", "lighthouse_nav", 8773),
    "reserve": ("Reserve", "reserve_nav", 8774),
    "shoreline": ("Shoreline", "shoreline_nav", 8768),
    "streets": ("Streets of Tarkov", "streets_nav", 8769),
    "terminal": ("Terminal", "terminal_nav", 8771),
    "woods": ("Woods", "woods_nav", 8765),
}
MAPS = {k: v for k, v in MAPS.items() if (ROOT / v[1] / "watch.py").exists()}

lock = threading.Lock()
active = {"key": None, "proc": None}
KEEP_OLD = []   # ["--keep-old"] when started with --keep-old (testing)


# ---------- child processes die with this window ----------

_job = None


def _kill_children_with_me():
    """A Windows job object: when this program ends (even if its window is just closed), the map it started ends too."""
    global _job
    try:
        k32 = ctypes.windll.kernel32

        class BASIC(ctypes.Structure):
            _fields_ = [("a", ctypes.c_int64), ("b", ctypes.c_int64), ("LimitFlags", wintypes.DWORD),
                        ("c", ctypes.c_size_t), ("d", ctypes.c_size_t), ("e", wintypes.DWORD),
                        ("f", ctypes.c_size_t), ("g", wintypes.DWORD), ("h", wintypes.DWORD)]

        class IO(ctypes.Structure):
            _fields_ = [(n, ctypes.c_uint64) for n in "abcdef"]

        class EXT(ctypes.Structure):
            _fields_ = [("Basic", BASIC), ("Io", IO), ("p", ctypes.c_size_t), ("j", ctypes.c_size_t),
                        ("pu", ctypes.c_size_t), ("ju", ctypes.c_size_t)]

        k32.CreateJobObjectW.restype = wintypes.HANDLE
        job = k32.CreateJobObjectW(None, None)
        info = EXT()
        info.Basic.LimitFlags = 0x2000   # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        k32.SetInformationJobObject(wintypes.HANDLE(job), 9, ctypes.byref(info), ctypes.sizeof(info))
        _job = job
    except Exception:
        _job = None


def _add_to_job(proc):
    if _job:
        try:
            k32 = ctypes.windll.kernel32
            k32.OpenProcess.restype = wintypes.HANDLE
            h = k32.OpenProcess(0x1F0FFF, False, proc.pid)
            k32.AssignProcessToJobObject(wintypes.HANDLE(_job), wintypes.HANDLE(h))
            k32.CloseHandle(wintypes.HANDLE(h))
        except Exception:
            pass


# ---------- starting and stopping maps ----------

def answering(port):
    try:
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=1)
        c.request("GET", "/meta.json")
        ok = c.getresponse().status == 200
        c.close()
        return ok
    except OSError:
        return False


def stop_active():
    p = active["proc"]
    if p and p.poll() is None:
        p.terminate()
        try:
            p.wait(5)
        except subprocess.TimeoutExpired:
            p.kill()
    active.update(key=None, proc=None)


def switch(key):
    """Make `key` the running map. Returns (ok, message)."""
    if key not in MAPS:
        return False, "Unknown map."
    name, folder, port = MAPS[key]
    with lock:
        if active["key"] == key and (active["proc"] is None or active["proc"].poll() is None) and answering(port):
            return True, f"{name} ready."
        stop_active()
        if answering(port):     # that map is already open on its own (its own .bat): just show it
            active.update(key=key, proc=None)
        else:
            proc = subprocess.Popen(
                [sys.executable, "-u", "watch.py", "--no-window", "--port", str(port)] + KEEP_OLD, cwd=ROOT / folder,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0))
            _add_to_job(proc)
            active.update(key=key, proc=proc)
            for _ in range(120):
                if answering(port):
                    break
                if proc.poll() is not None:
                    active.update(key=None, proc=None)
                    return False, f"{name} could not start (try its own .bat to see the error)."
                time.sleep(0.25)
            else:
                return False, f"{name} is taking too long to start."
        try:
            DATA.mkdir(exist_ok=True)
            LAST.write_text(json.dumps({"map": key}), encoding="utf8")
        except OSError:
            pass
        print(f"[{time.strftime('%H:%M:%S')}] Showing {name}")
        return True, f"{name} ready."


def last_map():
    try:
        k = json.loads(LAST.read_text(encoding="utf8"))["map"]
        return k if k in MAPS else None
    except (OSError, ValueError, KeyError):
        return None


# ---------- web server: the drop-down page, and everything else passed on to the running map ----------

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def send(self, code, body, ctype, extra=()):
        try:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            for k, v in extra:
                self.send_header(k, v)
            if not any(k == "Cache-Control" for k, _ in extra):
                self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
        except (ConnectionError, OSError):
            pass

    def do_GET(self):
        p = urlparse(self.path).path
        if p in ("/", "/index.html"):
            return self.send(200, (HERE / "web" / "index.html").read_bytes(), "text/html; charset=utf-8")
        if p == "/hub/maps":
            body = {"maps": [{"key": k, "name": v[0]} for k, v in sorted(MAPS.items(), key=lambda kv: kv[1][0])],
                    "active": active["key"], "last": last_map()}
            return self.send(200, json.dumps(body).encode(), "application/json")
        if p.startswith("/map/"):
            return self.forward("GET")
        self.send(404, b"not found", "text/plain")

    def do_POST(self):
        p = urlparse(self.path).path
        if p == "/hub/switch":
            try:
                n = int(self.headers.get("Content-Length", 0))
                key = json.loads(self.rfile.read(min(n, 1000)) or b"{}").get("map")
            except (ValueError, AttributeError):
                key = None
            ok, msg = switch(key)
            return self.send(200, json.dumps({"ok": ok, "message": msg}).encode(), "application/json")
        if p.startswith("/map/"):
            return self.forward("POST")
        self.send(404, b"not found", "text/plain")

    def forward(self, method):
        """/map/<key>/<rest> -> the running map's own server. Each map keeps its own address under /map/<key>/,
        so the browser never mixes up one map's pictures with another's."""
        parts = self.path.split("/", 3)          # '', 'map', key, rest
        key = parts[2] if len(parts) > 2 else ""
        rest = "/" + (parts[3] if len(parts) > 3 else "")
        body = None
        if method == "POST":
            n = int(self.headers.get("Content-Length", 0) or 0)
            body = self.rfile.read(n) if n else b""
        if key != active["key"] or key not in MAPS:
            return self.send(503, b"map not running", "text/plain")
        try:
            c = http.client.HTTPConnection("127.0.0.1", MAPS[key][2], timeout=40)   # /state waits up to 20 s
            hdr = {"Content-Type": self.headers.get("Content-Type", "application/octet-stream")} if body is not None else {}
            c.request(method, rest, body=body, headers=hdr)
            r = c.getresponse()
            data = r.read()
            extra = [(h, r.getheader(h)) for h in ("Cache-Control",) if r.getheader(h)]
            self.send(r.status, data, r.getheader("Content-Type", "application/octet-stream"), extra)
            c.close()
        except OSError:
            self.send(502, b"map not answering", "text/plain")


# ---------- the window (same as each map's own) ----------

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
    found.sort(key=lambda m: m["x"])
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
                      "--disable-features=CalculateNativeWinOcclusion",
                      "--disable-backgrounding-occluded-windows",
                      "--disable-renderer-backgrounding",
                      "--disable-background-timer-throttling"],
                     creationflags=getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0))
    threading.Thread(target=_lower_window_priority, args=(profile,), daemon=True).start()
    print(f"Map window opened on the {choice} monitor (press F11 there for full screen).")


def _lower_window_priority(profile):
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


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument("--monitor", default="right", help="left, right, main, or a number counted from the left")
    ap.add_argument("--no-window", action="store_true", help="don't open the window")
    ap.add_argument("--keep-old", action="store_true", help="don't delete old screenshots")
    a = ap.parse_args()
    if a.keep_old:
        KEEP_OLD.append("--keep-old")
    _kill_children_with_me()
    try:
        import psutil
        psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    except Exception:
        pass
    DATA.mkdir(exist_ok=True)
    srv = QuietServer(("127.0.0.1", a.port), Handler)
    srv.daemon_threads = True
    url = f"http://127.0.0.1:{a.port}/"
    print(f"All maps: {url}")
    print("Pick the map at the top of the window. Close this window to stop.")
    if not a.no_window:
        open_window(url, a.monitor)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop_active()


if __name__ == "__main__":
    main()
