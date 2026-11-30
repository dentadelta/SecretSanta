"""Build the 3D view of Streets (run once; takes about a minute).

The picture is re3mr's 3D map of Streets (the one tarkov.dev shows at /map/streets-3d). It is drawn at a
slant and is an artist's model, not an exact copy of the game, so it is lined up with the game using
matching points (data/s3d/points.json):
  * "exact":      landmarks found on both maps by eye (road crossings, the basketball courts, fountains, ...)
  * "spawn ring": re3mr's 40 PMC-spawn rings matched to the real spawn spots from tarkov.dev
A plain projection is fitted first, then a smooth bend on top so it follows the picture where the model is
stretched (mostly in the south and east). Expect it to be within about 2-5 m near the exact points and
5-8 m elsewhere.

Writes:
  data/tiles/3d/...      the picture cut into 256 px tiles
  data/s3d/warp.json     the fitted projection + bend (used by watch.py and the page)
"""
import json
from pathlib import Path

import numpy as np
import requests
from PIL import Image

HERE = Path(__file__).resolve().parent
DATA = HERE / "data"
S3D = DATA / "s3d"
SRC = S3D / "streets-3d.jpg"
URL = "https://tarkov.dev/maps/streets-3d.jpg"
T = 256
BEND_M = 80        # how far the bend from one matching point reaches (m)
SMOOTH = 2.0       # how much the bend may ignore a single spawn ring that's a bit off
EXACT_WEIGHT = 8.0 # landmarks found by eye count this many times a spawn ring
UP_PX_PER_M = 4.4  # one metre higher in the game = this many pixels up the picture (from the fitted view angle)
Image.MAX_IMAGE_PIXELS = None


def fit_projection(G, I, W):
    rows, ww = [], []
    for (x, z), (u, v), w in zip(G, I, W):
        rows += [[x, z, 1, 0, 0, 0, -u * x, -u * z, -u], [0, 0, 0, x, z, 1, -v * x, -v * z, -v]]
        ww += [w, w]
    _, _, vt = np.linalg.svd(np.array(rows) * np.array(ww)[:, None])
    H = vt[-1].reshape(3, 3)
    return H / H[2, 2]


def project(H, G):
    q = np.c_[G, np.ones(len(G))] @ H.T
    return q[:, :2] / q[:, 2:]


def main():
    if not SRC.exists():
        print("downloading the 3D picture ...")
        r = requests.get(URL, headers={"User-Agent": "map-tool/1.0"}, timeout=120)
        r.raise_for_status()
        SRC.write_bytes(r.content)
    img = Image.open(SRC).convert("RGB")
    W_, H_ = img.size

    pts = json.loads((S3D / "points.json").read_text(encoding="utf8"))
    G = np.array([p["game"] for p in pts], float)
    I = np.array([p["px"] for p in pts], float)
    W = np.array([EXACT_WEIGHT if p["kind"] == "exact" else 1.0 for p in pts])
    H = fit_projection(G, I, W)
    R = I - project(H, G)
    K = np.exp(-((G[:, None] - G[None]) ** 2).sum(2) / (2 * BEND_M ** 2))
    alpha = np.linalg.solve(K + np.diag(SMOOTH / W), R)
    fitted = project(H, G) + K @ alpha
    err = np.linalg.norm(fitted - I, axis=1) / 6.5   # ~6.5 px per metre
    ex = err[W > 1]
    print(f"fit: exact points within {np.median(ex):.1f} m (worst {ex.max():.1f} m), spawn rings within {np.median(err[W == 1]):.1f} m")

    # Where the streets sit on the picture (frames the small corner map; the matching points span the playable area).
    pad = 160
    area = [int(max(0, I[:, 0].min() - pad)), int(max(0, I[:, 1].min() - pad)),
            int(min(W_, I[:, 0].max() + pad)), int(min(H_, I[:, 1].max() + pad))]

    out = DATA / "tiles" / "3d"
    n = 0
    zmin = -max(0, int(np.ceil(np.log2(max(W_, H_) / T))))
    for z in range(0, zmin - 1, -1):
        s = 2.0 ** z
        im = img if z == 0 else img.resize((max(1, round(W_ * s)), max(1, round(H_ * s))), Image.LANCZOS)
        for tx in range((im.width + T - 1) // T):
            for ty in range((im.height + T - 1) // T):
                tile = Image.new("RGB", (T, T), (12, 14, 13))
                tile.paste(im.crop((tx * T, ty * T, min((tx + 1) * T, im.width), min((ty + 1) * T, im.height))), (0, 0))
                p = out / str(z) / str(tx)
                p.mkdir(parents=True, exist_ok=True)
                tile.save(p / f"{ty}.jpg", quality=82)
                n += 1
    warp = {"_note": "game (x, z) -> 3D picture pixel: projection H, plus a smooth bend sum(alpha_i * exp(-d_i^2 / (2 L^2))) "
                     "over the matching points. Made by build_3d.py.",
            "width": W_, "height": H_, "min_zoom": zmin, "area": area, "up_px_per_m": UP_PX_PER_M,
            "H": H.tolist(), "L": BEND_M, "centers": G.round(2).tolist(), "alpha": alpha.round(3).tolist()}
    (S3D / "warp.json").write_text(json.dumps(warp), encoding="utf8")
    print(f"3d: {W_} x {H_}, {n} tiles, zoom {zmin}..0, map area {area}")


if __name__ == "__main__":
    main()
