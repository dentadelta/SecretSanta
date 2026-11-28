"""Build the Interchange map pictures (run once; takes a minute or two).

* data/tiles/base/...       re3mr's Interchange map cut into 256 px tiles (zoom 0 = full size, each level below halves it)
* data/tiles/<floor>/...    the same map with that floor's plan laid over the mall (only the tiles around the mall)
* data/floors.json          where each floor overlay sits, plus a small footprint mask used to tell
                            whether you're inside the mall

The floor plans are re3mr's own Parking / First Floor / Second Floor drawings (beside the main map on
his image), moved and scaled onto the mall. Calibration numbers come from calibration/ (see README there).
"""
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

HERE = Path(__file__).resolve().parent
DATA = HERE / "data"
SRC = DATA / "re3mr" / "InterchangeRe3mr.png"
CAL = json.loads((DATA / "calibration.json").read_text(encoding="utf8"))
T = 256
ZOOMS = range(0, -6, -1)
Image.MAX_IMAGE_PIXELS = None

FLOORS = ["parking", "floor1", "floor2"]
MASK_STEP = 8          # footprint mask: one cell per 8 map pixels (~1.5 m)


def mat(a):
    return np.vstack([np.array(a, float), [0, 0, 1]])


def write_tiles(img, out, box=None):
    """Cut img into tiles. box = (x0, y0, x1, y1) in full-size pixels: only tiles touching it are written."""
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
    base = Image.open(SRC).convert("RGB")
    W, H = base.size
    print(f"base tiles: {write_tiles(base, DATA / 'tiles' / 'base')}")

    main_m = mat(CAL["outside"]["game_to_px"])
    info = {"width": W, "height": H, "mask_step": MASK_STEP, "floors": {}}
    for f in FLOORS:
        x0, y0, x1, y1 = CAL[f]["crop"]
        inset = base.crop((x0, y0, x1, y1))
        # inset pixel -> main-map pixel: through game coordinates
        M = main_m @ np.linalg.inv(mat(CAL[f]["game_to_px"])) @ np.array([[1, 0, x0], [0, 1, y0], [0, 0, 1]], float)
        corners = np.array([[0, 0, 1], [inset.width, 0, 1], [0, inset.height, 1], [inset.width, inset.height, 1]], float) @ M.T
        bx0, by0 = np.floor(corners[:, :2].min(0)).astype(int) - 4
        bx1, by1 = np.ceil(corners[:, :2].max(0)).astype(int) + 4
        bw, bh = bx1 - bx0, by1 - by0
        # PIL's transform wants output pixel -> input pixel
        to_out = np.array([[1, 0, -bx0], [0, 1, -by0], [0, 0, 1]], float) @ M
        inv = np.linalg.inv(to_out)
        plan = inset.transform((bw, bh), Image.AFFINE, tuple(inv[:2].ravel()), resample=Image.BICUBIC, fillcolor=(0, 0, 0))
        # Opaque where the drawing is (its background is black), with a soft edge.
        lum = np.asarray(plan.convert("L"), np.float32)
        alpha = Image.fromarray(((lum > 22) * 255).astype(np.uint8)).filter(ImageFilter.MaxFilter(5)).filter(ImageFilter.GaussianBlur(1.5))
        comp = base.copy()
        region = base.crop((bx0, by0, bx1, by1))
        dark = Image.eval(region, lambda v: int(v * 0.28))   # dim the mall roof under the plan
        dark.paste(plan, (0, 0), alpha)
        comp.paste(dark, (bx0, by0))
        n = write_tiles(comp, DATA / "tiles" / f, (bx0, by0, bx1, by1))
        # Footprint mask (where the plan has floor), in main-map pixels / MASK_STEP
        foot = alpha.filter(ImageFilter.MaxFilter(9)).resize((bw // MASK_STEP, bh // MASK_STEP), Image.BILINEAR)
        rows = ["".join("1" if v > 60 else "0" for v in row) for row in np.asarray(foot)]
        info["floors"][f] = {"box": [int(bx0), int(by0), int(bx1), int(by1)], "mask": rows}
        print(f"{f}: overlay box {bx0},{by0} - {bx1},{by1}, {n} tiles")
    (DATA / "floors.json").write_text(json.dumps(info), encoding="utf8")
    # small preview so you can eyeball it
    comp.resize((W // 6, H // 6)).save(DATA / "preview_floor2.jpg", quality=80)


if __name__ == "__main__":
    main()
