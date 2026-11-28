"""Build this map's pictures from tarkov.dev (run once; takes a few minutes). Settings: mapconfig.json.

tarkov.dev's maps line up exactly with game coordinates, so no calibration is needed.

* base picture: either tarkov.dev's top-down render (downloaded tiles) or their drawn map (SVG)
* levels: each floor from tarkov.dev's SVG floor plans, drawn over a dimmed base
* data/tiles/<level>/{z}/{x}/{y}.jpg   256 px tiles (zoom 0 = full size, each zoom below halves it)
* data/floors.json                     picture size, game -> pixel transform, each level's box and footprint mask

    python build_map.py
"""
import concurrent.futures as cf
import io
import json
import re
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

HERE = Path(__file__).resolve().parent
DATA = HERE / "data"
TD = DATA / "tarkovdev"
CFG = json.loads((HERE / "mapconfig.json").read_text(encoding="utf8"))
T = 256
MASK_STEP = 8
EMPTY = (26, 32, 38)
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
Image.MAX_IMAGE_PIXELS = None


def mat(a):
    return np.vstack([np.array(a, float), [0, 0, 1]])


# ---------- coordinates ----------

def crs():
    """game (x, z) -> tarkov.dev's zoom-0 map pixel (their Leaflet CRS: rotate, then scale and shift)."""
    t0, t1, t2, t3 = CFG["transform"]
    a = np.radians(CFG.get("rotation", 180))
    c, s = np.cos(a), np.sin(a)
    # rotated: X = x*c - z*s, Y = x*s + z*c ; pixel = (t0*X + t1, -t2*Y + t3)
    return [[t0 * c, -t0 * s, t1], [-t2 * s, -t2 * c, t3]]


def corners_px():
    (bx0, bz0), (bx1, bz1) = CFG["bounds"]
    C = np.array(crs())
    pts = np.array([[x, z, 1] for x in (bx0, bx1) for z in (bz0, bz1)], float) @ C.T
    return pts[:, 0].min(), pts[:, 0].max(), pts[:, 1].min(), pts[:, 1].max()


def game_to_svg():
    """game (x, z) -> SVG user units: tarkov.dev stretches the SVG over the map bounds' pixel rectangle."""
    x0, x1, y0, y1 = corners_px()
    vw, vh = CFG["svg_viewbox"]
    S = np.array([[vw / (x1 - x0), 0, -x0 * vw / (x1 - x0)], [0, vh / (y1 - y0), -y0 * vh / (y1 - y0)], [0, 0, 1]])
    return (S @ mat(crs()))[:2].tolist()


def base_frame():
    """game -> base picture pixel, and the picture size."""
    base = CFG["base"]
    if base["type"] == "render":
        k = 2 ** base["zoom"]
        x0, x1, y0, y1 = (v * k for v in corners_px())
        X0, Y0 = int(x0 // T), int(y0 // T)
        X1, Y1 = int(x1 // T) + 1, int(y1 // T) + 1
        A = (np.array([[1, 0, -X0 * T], [0, 1, -Y0 * T], [0, 0, 1]]) @ np.diag([k, k, 1]) @ mat(crs()))[:2].tolist()
        return A, ((X1 - X0) * T, (Y1 - Y0) * T), (X0, X1, Y0, Y1)
    s = base["px_per_unit"]
    G = mat(game_to_svg())
    A = (np.diag([s, s, 1]) @ G)[:2].tolist()
    vw, vh = CFG["svg_viewbox"]
    return A, (int(vw * s), int(vh * s)), None


# ---------- tarkov.dev render tiles ----------

def fetch_render(tiles, url=None, name="render"):
    X0, X1, Y0, Y1 = tiles
    z = CFG["base"]["zoom"]
    url = url or CFG["base"]["url"]
    out = TD / f"{name}_z{z}.png"
    if out.exists():
        return Image.open(out).convert("RGBA")

    def get(t):
        x, y = t
        r = subprocess.run(["curl.exe", "-s", "-f", url.format(z=z, x=x, y=y)], capture_output=True, timeout=60)
        try:
            return t, Image.open(io.BytesIO(r.stdout)).convert("RGBA") if r.returncode == 0 else None
        except Exception:
            return t, None

    m = Image.new("RGBA", ((X1 - X0) * T, (Y1 - Y0) * T), (0, 0, 0, 0))
    got = 0
    with cf.ThreadPoolExecutor(8) as ex:
        for (x, y), im in ex.map(get, [(x, y) for x in range(X0, X1) for y in range(Y0, Y1)]):
            if im:
                m.paste(im, ((x - X0) * T, (y - Y0) * T)); got += 1
    print(f"{name}: {got} tiles downloaded")
    m.save(out)
    return m


# ---------- SVG layers ----------

_svg_text = None


def svg_text():
    global _svg_text
    if _svg_text is None:
        _svg_text = (TD / CFG["svg_file"]).read_text(encoding="utf8")
    return _svg_text


def top_groups():
    root = ET.fromstring(svg_text().encode("utf8"))
    return [g.get("id") for g in root if g.tag.endswith("}g") and g.get("id")]


def render_svg(layers, u0, v0, uw, vh, W, H, bg):
    """Render SVG region (u0, v0, uw, vh) in SVG units showing only `layers`, at W x H px, on colour bg."""
    hide = [g for g in top_groups() if g not in layers]
    css = "".join(f"#{g}{{display:none !important}}" for g in hide)
    svg = svg_text()
    svg = re.sub(r"<svg\b([^>]*)>", lambda m: "<svg" + re.sub(r'\s(width|height|viewBox|preserveAspectRatio)="[^"]*"', "", m.group(1))
                 + f' width="{W}" height="{H}" viewBox="{u0} {v0} {uw} {vh}" preserveAspectRatio="none">', svg, count=1)
    page = TD / "_render.html"
    page.write_text(f"<html><body style='margin:0;background:{bg}'><style>{css}</style>{svg}</body></html>", encoding="utf8")
    out = TD / "_render.png"
    out.unlink(missing_ok=True)
    subprocess.run([EDGE, "--headless=new", "--disable-gpu", "--hide-scrollbars", f"--screenshot={out}",
                    f"--window-size={W},{H}", "--force-device-scale-factor=1", page.as_uri()], timeout=300, capture_output=True)
    im = Image.open(out).convert("RGB")
    im.load()
    return im


def svg_layer(layers, A, size, box=None, max_side=4000):
    """The given SVG layers drawn in the base picture's pixel frame (RGBA, transparent where empty).

    Rendered twice (on black and on white) to get exact transparency."""
    W, H = size
    bx0, by0, bx1, by1 = box or (0, 0, W, H)
    P2S = np.linalg.inv(mat(A)) @ np.eye(3)            # base px -> game
    P2S = mat(game_to_svg()) @ P2S                     # base px -> svg units
    out = Image.new("RGBA", (bx1 - bx0, by1 - by0), (0, 0, 0, 0))
    for cy in range(by0, by1, max_side):
        for cx in range(bx0, bx1, max_side):
            cw, ch = min(max_side, bx1 - cx), min(max_side, by1 - cy)
            (u0, v0, _), (u1, v1, _) = P2S @ [cx, cy, 1], P2S @ [cx + cw, cy + ch, 1]
            ua, ub, va, vb = min(u0, u1), max(u0, u1), min(v0, v1), max(v0, v1)
            blk = np.asarray(render_svg(layers, ua, va, ub - ua, vb - va, cw, ch, "#000"), np.float32)
            wht = np.asarray(render_svg(layers, ua, va, ub - ua, vb - va, cw, ch, "#fff"), np.float32)
            a = np.clip(1 - (wht - blk).mean(2) / 255, 0, 1)
            rgb = np.where(a[..., None] > 0.01, blk / np.maximum(a[..., None], 0.01), 0)
            tile = np.dstack([np.clip(rgb, 0, 255), a * 255]).astype(np.uint8)
            im = Image.fromarray(tile, "RGBA")
            if u1 < u0:
                im = im.transpose(Image.FLIP_LEFT_RIGHT)
            if v1 < v0:
                im = im.transpose(Image.FLIP_TOP_BOTTOM)
            out.paste(im, (cx - bx0, cy - by0))
    return out


# ---------- tiles ----------

def write_tiles(img, out, box=None):
    n = 0
    W, H = img.size
    zmin = -max(0, int(np.ceil(np.log2(max(W, H) / T))))
    for z in range(0, zmin - 1, -1):
        s = 2.0 ** z
        im = img if z == 0 else img.resize((max(1, round(W * s)), max(1, round(H * s))), Image.LANCZOS)
        nx, ny = (im.width + T - 1) // T, (im.height + T - 1) // T
        xs, ys = range(nx), range(ny)
        if box:
            xs = range(max(0, int(box[0] * s) // T), min(nx, int(box[2] * s) // T + 1))
            ys = range(max(0, int(box[1] * s) // T), min(ny, int(box[3] * s) // T + 1))
        for tx in xs:
            for ty in ys:
                tile = Image.new("RGB", (T, T), (12, 14, 13))
                tile.paste(im.crop((tx * T, ty * T, min((tx + 1) * T, im.width), min((ty + 1) * T, im.height))), (0, 0))
                p = out / str(z) / str(tx)
                p.mkdir(parents=True, exist_ok=True)
                tile.save(p / f"{ty}.jpg", quality=85)
                n += 1
    return n, zmin


def main():
    A, (W, H), tiles = base_frame()
    print(f"picture {W} x {H}")
    if CFG["base"]["type"] == "render":
        r = fetch_render(tiles)
        ground = Image.new("RGB", (W, H), EMPTY)
        ground.paste(r, (0, 0), r)
    else:
        ground = Image.new("RGB", (W, H), EMPTY)
    extra = CFG["base"].get("svg_layers", [])
    if extra:
        lay = svg_layer(extra, A, (W, H))
        ground.paste(lay, (0, 0), lay)
    n, zmin = write_tiles(ground, DATA / "tiles" / "ground")
    print(f"ground: {n} tiles")
    dim = Image.eval(ground, lambda v: int(v * 0.3))
    info = {"width": W, "height": H, "game_to_px": A, "mask_step": MASK_STEP, "min_zoom": zmin, "floors": {}}
    for lv in CFG["levels"]:
        if "url" in lv:   # tarkov.dev has a render of this level
            whole = fetch_render(tiles, lv["url"], lv["id"])
            bb = whole.getchannel("A").point(lambda a: 255 if a > 30 else 0).getbbox()
            if not bb:
                print(f"{lv['id']}: empty, skipped"); continue
            box = [max(0, bb[0] - 24), max(0, bb[1] - 24), min(W, bb[2] + 24), min(H, bb[3] + 24)]
            layer = whole.crop(box)
        else:
            # find where the level has anything, at low resolution first
            s = 0.125
            probe = svg_layer(lv["svg"], [[c * s for c in row] for row in A], (int(W * s), int(H * s)))
            bb = probe.getchannel("A").point(lambda a: 255 if a > 30 else 0).getbbox()
            if not bb:
                print(f"{lv['id']}: empty, skipped"); continue
            box = [max(0, int(bb[0] / s) - 24), max(0, int(bb[1] / s) - 24), min(W, int(bb[2] / s) + 24), min(H, int(bb[3] / s) + 24)]
            layer = svg_layer(lv["svg"], A, (W, H), box)
        comp = dim.crop(box)
        comp.paste(layer, (0, 0), layer)
        full = dim.copy()
        full.paste(comp, (box[0], box[1]))
        n, _ = write_tiles(full, DATA / "tiles" / lv["id"], box)
        alpha = layer.getchannel("A").point(lambda a: 255 if a > 60 else 0).filter(ImageFilter.MaxFilter(9))
        foot = alpha.resize((max(1, (box[2] - box[0]) // MASK_STEP), max(1, (box[3] - box[1]) // MASK_STEP)), Image.BILINEAR)
        rows = ["".join("1" if v > 60 else "0" for v in row) for row in np.asarray(foot)]
        info["floors"][lv["id"]] = {"box": box, "mask": rows}
        print(f"{lv['id']}: box {box}, {n} tiles")
    (DATA / "floors.json").write_text(json.dumps(info), encoding="utf8")
    for f in ("_render.html", "_render.png"):
        (TD / f).unlink(missing_ok=True)


if __name__ == "__main__":
    main()
