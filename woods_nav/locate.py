"""Woods locator: reads Tarkov screenshot filenames and plots where you stood.

Only reads image files from the Screenshots folder. It never touches the game.

Usage (from the Screenshots folder):
    python woods_nav\\locate.py            # latest screenshot
    python woods_nav\\locate.py --all      # every screenshot
    python woods_nav\\locate.py "<file>"   # one specific screenshot
"""
import argparse
import json
import math
import re
import sys
from pathlib import Path

import requests
from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
SHOTS = HERE.parent
DATA = HERE / "data"
TILES = DATA / "tiles"
OUT = HERE / "output"

TILE_URL = "https://assets.tarkov.dev/maps/woods/main_0.16/{z}/{x}/{y}.png"
MAPS_JSON_URL = "https://raw.githubusercontent.com/the-hideout/tarkov-dev/main/src/data/maps.json"
TILE = 256

# e.g. 2026-11-14[21-46]_-248.45, 1.75, 361.64_0.01275, -0.61467, -0.00993, -0.78862_13.38 (0).png
NUM = r"(-?\d+(?:\.\d+)?)"
NAME_RE = re.compile(
    r"^(?P<date>\d{4}-\d{2}-\d{2})\[(?P<hh>\d{2})-(?P<mm>\d{2})\]_"
    + rf"{NUM}, {NUM}, {NUM}_{NUM}, {NUM}, {NUM}, {NUM}_"
)


def load_woods():
    path = DATA / "maps.json"
    if not path.exists():
        DATA.mkdir(parents=True, exist_ok=True)
        path.write_bytes(requests.get(MAPS_JSON_URL, timeout=30).content)
    for group in json.loads(path.read_text(encoding="utf8")):
        if group.get("normalizedName") == "woods":
            return next(m for m in group["maps"] if m["key"] == "woods")
    sys.exit("Woods not found in maps.json")


def parse_name(name):
    m = NAME_RE.match(name)
    if not m:
        return None
    x, y, z, qx, qy, qz, qw = (float(v) for v in m.groups()[3:10])
    # Unity forward vector (0,0,1) rotated by the quaternion; only the ground plane matters.
    fx = 2 * (qx * qz + qw * qy)
    fz = 1 - 2 * (qx * qx + qy * qy)
    pitch = math.degrees(math.asin(max(-1, min(1, -2 * (qy * qz - qw * qx)))))
    return {
        "time": f"{m['date']} {m['hh']}:{m['mm']}",
        "x": x, "y": y, "z": z,
        "fx": fx, "fz": fz, "pitch": pitch,
    }


class WoodsMap:
    def __init__(self, meta):
        self.sx, self.mx, self.sy, self.my = meta["transform"]
        self.rot = math.radians(meta.get("coordinateRotation", 0))
        self.labels = meta.get("labels", [])
        self.session = requests.Session()
        self.session.headers["User-Agent"] = "woods-locator/1.0"

    def to_px(self, x, z, zoom):
        """Game (x, z) -> map pixel at a zoom level (same maths as tarkov.dev's Leaflet CRS)."""
        c, s = math.cos(self.rot), math.sin(self.rot)
        rx, rz = x * c - z * s, x * s + z * c
        k = 2 ** zoom
        return (self.sx * rx + self.mx) * k, (-self.sy * rz + self.my) * k

    def dir_px(self, fx, fz):
        """Game facing vector -> unit vector in image space (y down)."""
        x0, y0 = self.to_px(0, 0, 0)
        x1, y1 = self.to_px(fx, fz, 0)
        dx, dy = x1 - x0, y1 - y0
        n = math.hypot(dx, dy) or 1
        return dx / n, dy / n

    def tile(self, zoom, tx, ty):
        f = TILES / str(zoom) / str(tx) / f"{ty}.png"
        if not f.exists():
            f.parent.mkdir(parents=True, exist_ok=True)
            r = self.session.get(TILE_URL.format(z=zoom, x=tx, y=ty), timeout=30)
            if r.status_code != 200 or not r.content.startswith(b"\x89PNG"):
                return Image.new("RGB", (TILE, TILE), (30, 30, 30))
            f.write_bytes(r.content)
        return Image.open(f).convert("RGB")

    def crop(self, cx, cy, zoom, w, h):
        left, top = int(cx - w / 2), int(cy - h / 2)
        img = Image.new("RGB", (w, h))
        for tx in range(left // TILE, (left + w) // TILE + 1):
            for ty in range(top // TILE, (top + h) // TILE + 1):
                if tx < 0 or ty < 0 or tx >= 2 ** zoom or ty >= 2 ** zoom:
                    continue
                img.paste(self.tile(zoom, tx, ty), (tx * TILE - left, ty * TILE - top))
        return img, left, top


def compass(dx, dy):
    """Image-space direction -> map compass word (map top = north)."""
    bearing = (math.degrees(math.atan2(dx, -dy)) + 360) % 360
    words = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE",
             "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"]
    return bearing, words[int((bearing + 11.25) // 22.5) % 16]


def font(size):
    for name in ("arialbd.ttf", "arial.ttf", "DejaVuSans-Bold.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            pass
    return ImageFont.load_default()


def draw_marker(d, x, y, ux, uy, length, color, cone=True):
    if cone:
        half = math.radians(35)
        pts = [(x, y)]
        for a in (-half, half):
            cx = ux * math.cos(a) - uy * math.sin(a)
            cy = ux * math.sin(a) + uy * math.cos(a)
            pts.append((x + cx * length * 1.6, y + cy * length * 1.6))
        d.polygon(pts, fill=(*color, 60))
    tip = (x + ux * length, y + uy * length)
    d.line([(x, y), tip], fill=(*color, 255), width=max(3, length // 12))
    px, py = -uy, ux
    head = length * 0.35
    d.polygon([tip,
               (tip[0] - ux * head + px * head * 0.5, tip[1] - uy * head + py * head * 0.5),
               (tip[0] - ux * head - px * head * 0.5, tip[1] - uy * head - py * head * 0.5)],
              fill=(*color, 255))
    r = max(6, length // 6)
    d.ellipse([x - r, y - r, x + r, y + r], fill=(*color, 255), outline=(0, 0, 0, 255), width=2)


def draw_labels(d, wm, zoom, left, top, w, h, size):
    f = font(size)
    for lab in wm.labels:
        lx, lz = lab["position"]
        px, py = wm.to_px(lx, lz, zoom)
        px, py = px - left, py - top
        if -50 < px < w + 50 and -20 < py < h + 20:
            d.text((px, py), lab["text"], font=f, fill=(255, 255, 255, 255),
                   anchor="mm", stroke_width=3, stroke_fill=(0, 0, 0, 255))


def render(wm, shot, name, out_path):
    ux, uy = wm.dir_px(shot["fx"], shot["fz"])
    RED = (255, 60, 40)

    # Close-up: zoom 5, about 270 m across.
    zc = 5
    cx, cy = wm.to_px(shot["x"], shot["z"], zc)
    close, left, top = wm.crop(cx, cy, zc, 900, 900)
    layer = Image.new("RGBA", close.size)
    d = ImageDraw.Draw(layer)
    draw_labels(d, wm, zc, left, top, 900, 900, 26)
    draw_marker(d, cx - left, cy - top, ux, uy, 70, RED)
    # 50 m scale bar
    m50 = 50 * abs(wm.sx) * 2 ** zc
    d.rectangle([20, 860, 20 + m50, 868], fill=(255, 255, 255, 255), outline=(0, 0, 0, 255))
    d.text((20, 835), "50 m", font=font(20), fill=(255, 255, 255, 255), stroke_width=2, stroke_fill=(0, 0, 0, 255))
    close = Image.alpha_composite(close.convert("RGBA"), layer)

    # Overview: zoom 2, whole map.
    zo = 2
    ox, oy = wm.to_px(shot["x"], shot["z"], zo)
    full = 2 ** zo * TILE
    over, l2, t2 = wm.crop(full / 2, full / 2, zo, full, full)
    layer2 = Image.new("RGBA", over.size)
    d2 = ImageDraw.Draw(layer2)
    draw_labels(d2, wm, zo, l2, t2, full, full, 16)
    draw_marker(d2, ox - l2, oy - t2, ux, uy, 34, RED, cone=False)
    # box showing where the close-up is
    s = 900 / 2 ** (zc - zo)
    d2.rectangle([ox - l2 - s / 2, oy - t2 - s / 2, ox - l2 + s / 2, oy - t2 + s / 2], outline=(255, 230, 0, 255), width=2)
    over = Image.alpha_composite(over.convert("RGBA"), layer2).resize((900, 900), Image.LANCZOS)

    # Screenshot thumbnail
    thumb = Image.open(SHOTS / name).convert("RGBA")
    thumb.thumbnail((900, 900))

    W = 1800
    canvas = Image.new("RGBA", (W, 900 + 60 + thumb.height + 20), (18, 18, 18, 255))
    canvas.paste(close, (0, 60))
    canvas.paste(over, (900, 60))
    canvas.paste(thumb, ((W - thumb.width) // 2, 960 + 10))
    return canvas, ux, uy


def nearest(wm, x, z, n=3):
    out = []
    for lab in wm.labels:
        lx, lz = lab["position"]
        a = wm.to_px(lx, lz, 0)
        b = wm.to_px(x, z, 0)
        # direction from the place to you, in map space
        _, word = compass(b[0] - a[0], b[1] - a[1])
        out.append((math.hypot(lx - x, lz - z), lab["text"], word))
    return sorted(out)[:n]


def locate(wm, path):
    shot = parse_name(path.name)
    if not shot:
        print(f"Skipped (no coordinates in name): {path.name}")
        return
    OUT.mkdir(exist_ok=True)
    idx = re.search(r"\((\d+)\)$", path.stem)
    out_path = OUT / (shot["time"].replace(" ", "_").replace(":", "-") + f"_{idx.group(1) if idx else 0}.png")
    canvas, ux, uy = render(wm, shot, path.name, out_path)
    bearing, word = compass(ux, uy)
    near = nearest(wm, shot["x"], shot["z"])

    head = (f"{shot['time']}   pos x={shot['x']:.1f} z={shot['z']:.1f} (height {shot['y']:.1f})   "
            f"facing {word} ({bearing:.0f}°)   ~{near[0][0]:.0f} m {near[0][2]} of {near[0][1]}")
    d = ImageDraw.Draw(canvas)
    d.text((20, 18), head, font=font(24), fill=(255, 255, 255, 255))
    canvas.convert("RGB").save(out_path, quality=90)

    print(f"\n{path.name}")
    print(f"  Position : x={shot['x']:.1f}  z={shot['z']:.1f}  height={shot['y']:.1f}")
    print(f"  Facing   : {word} ({bearing:.0f}° on the map, map top = north), looking {'up' if shot['pitch'] > 0 else 'down'} {abs(shot['pitch']):.0f}°")
    for dist, label, w in near:
        print(f"  Near     : {dist:5.0f} m {w} of {label}")
    print(f"  Map image: {out_path}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("file", nargs="?")
    ap.add_argument("--all", action="store_true")
    a = ap.parse_args()
    wm = WoodsMap(load_woods())
    shots = sorted(SHOTS.glob("*.png"), key=lambda p: p.stat().st_mtime)
    if a.file:
        targets = [Path(a.file) if Path(a.file).is_absolute() else SHOTS / a.file]
    elif a.all:
        targets = shots
    else:
        targets = shots[-1:]
    if not targets:
        sys.exit("No screenshots found.")
    for p in targets:
        locate(wm, p)


if __name__ == "__main__":
    main()
