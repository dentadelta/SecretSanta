"""Build the Ground Zero map pictures (run once, after fetch_tdtiles.py).

The map is tarkov.dev's top-down render of Ground Zero (zoom 4, ~8.4 px per metre), which lines up
exactly with game coordinates, so no calibration is needed.

* data/tiles/ground/...     the ground-level render cut into 256 px tiles (zoom 0 = full size, each level below halves it)
* data/tiles/<level>/...    the ground render dimmed, with that level drawn on top (only tiles around the level)
* data/floors.json          picture size, game -> pixel transform, and a footprint mask for each level
                            (used to tell whether you're inside one of those floors)
"""
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

HERE = Path(__file__).resolve().parent
DATA = HERE / "data"
TD = DATA / "tarkovdev"
Z, X0 = 4, 2            # tarkov.dev zoom of the stitched pictures, and their first tile column
T = 256
ZOOMS = range(0, -5, -1)
LEVELS = ["garage", "floor2", "floor3"]
MASK_STEP = 8           # footprint mask: one cell per 8 pixels (~1 m)
EMPTY = (26, 32, 38)    # where the render has nothing (inside tall buildings)

# game (x, z) -> picture pixel: tarkov.dev's transform [0.524, 167.3, 0.524, 65.1], rotated 180°, at zoom 4
K = 2 ** Z
GAME_TO_PX = [[-0.524 * K, 0.0, 167.3 * K - X0 * T], [0.0, 0.524 * K, 65.1 * K]]


def write_tiles(img, out, box=None):
    n = 0
    W, H = img.size
    for z in ZOOMS:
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
    return n


def main():
    main_rgba = Image.open(TD / f"main_z{Z}.png").convert("RGBA")
    W, H = main_rgba.size
    ground = Image.new("RGB", (W, H), EMPTY)
    ground.paste(main_rgba, (0, 0), main_rgba)
    print("ground tiles:", write_tiles(ground, DATA / "tiles" / "ground"))
    dim = Image.eval(ground, lambda v: int(v * 0.3))
    info = {"width": W, "height": H, "game_to_px": GAME_TO_PX, "mask_step": MASK_STEP, "floors": {}}
    for lv in LEVELS:
        layer = Image.open(TD / f"{lv}_z{Z}.png").convert("RGBA")
        alpha = layer.getchannel("A").point(lambda a: 255 if a > 40 else 0)
        bbox = alpha.getbbox()
        bx0, by0 = max(0, bbox[0] - 16), max(0, bbox[1] - 16)
        bx1, by1 = min(W, bbox[2] + 16), min(H, bbox[3] + 16)
        comp = dim.copy()
        comp.paste(layer, (0, 0), layer)
        n = write_tiles(comp, DATA / "tiles" / lv, (bx0, by0, bx1, by1))
        foot = alpha.crop((bx0, by0, bx1, by1)).filter(ImageFilter.MaxFilter(9))
        foot = foot.resize(((bx1 - bx0) // MASK_STEP, (by1 - by0) // MASK_STEP), Image.BILINEAR)
        rows = ["".join("1" if v > 60 else "0" for v in row) for row in np.asarray(foot)]
        info["floors"][lv] = {"box": [bx0, by0, bx1, by1], "mask": rows}
        print(f"{lv}: box {bx0},{by0} - {bx1},{by1}, {n} tiles")
    (DATA / "floors.json").write_text(json.dumps(info), encoding="utf8")


if __name__ == "__main__":
    main()
