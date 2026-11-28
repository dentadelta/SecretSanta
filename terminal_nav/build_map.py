"""Build the Terminal map pictures (run once).

The map is re3mr's Terminal drawing (what TarkovForge shows). It is turned ~105° (north points right),
and calibration/fit_re3mr.py lines it up with tarkov.dev's game-aligned drawing (median error < 1 m).

* data/tiles/ground/{z}/{x}/{y}.jpg   256 px tiles (zoom 0 = full size, each zoom below halves it)
* data/floors.json                    picture size and game -> pixel transform (Terminal has no level data yet)
* data/places.json                    named spots, read off re3mr's labels and turned into game positions
"""
import json
from pathlib import Path

import numpy as np
from PIL import Image

HERE = Path(__file__).resolve().parent
DATA = HERE / "data"
T = 256
Image.MAX_IMAGE_PIXELS = None

# re3mr pixel positions of the places he labels on the map
PLACES_PX = {
    "Seaport Terminal": (8200, 1433), "Armory": (8000, 2033), "Admin Building": (7000, 2600),
    "Pump Station": (3133, 1333), "Oil Tanks": (4000, 1600), "Warehouses": (6000, 2400),
    "Infiltration": (9467, 3333), "ZUBR (Escape from Tarkov)": (3867, 6033), "Cranes": (4000, 4267),
    "West Pier": (1533, 4667), "Rail Yard": (4667, 3467), "Passenger Berths": (8267, 867),
}


def write_tiles(img, out):
    n = 0
    W, H = img.size
    zmin = -max(0, int(np.ceil(np.log2(max(W, H) / T))))
    for z in range(0, zmin - 1, -1):
        s = 2.0 ** z
        im = img if z == 0 else img.resize((max(1, round(W * s)), max(1, round(H * s))), Image.LANCZOS)
        for tx in range((im.width + T - 1) // T):
            for ty in range((im.height + T - 1) // T):
                tile = Image.new("RGB", (T, T), (12, 14, 13))
                tile.paste(im.crop((tx * T, ty * T, min((tx + 1) * T, im.width), min((ty + 1) * T, im.height))), (0, 0))
                p = out / str(z) / str(tx)
                p.mkdir(parents=True, exist_ok=True)
                tile.save(p / f"{ty}.jpg", quality=85)
                n += 1
    return n, zmin


def main():
    A = json.loads((DATA / "calibration.json").read_text(encoding="utf8"))["game_to_px"]
    img = Image.open(DATA / "re3mr" / "TerminalRe3mr.jpg").convert("RGB")
    n, zmin = write_tiles(img, DATA / "tiles" / "ground")
    print(f"{n} tiles")
    W, H = img.size
    (DATA / "floors.json").write_text(json.dumps({"width": W, "height": H, "game_to_px": A, "mask_step": 8,
                                                  "min_zoom": zmin, "floors": {}}), encoding="utf8")
    Ai = np.linalg.inv(np.vstack([np.array(A), [0, 0, 1]]))
    places = []
    for name, (u, v) in PLACES_PX.items():
        x, z, _ = Ai @ [u, v, 1]
        places.append({"name": name, "x": round(x, 1), "z": round(z, 1), "where": "any"})
    (DATA / "places.json").write_text(json.dumps(places, indent=1), encoding="utf8")
    print(f"{len(places)} places")


if __name__ == "__main__":
    main()
