"""Download tarkov.dev's Ground Zero top-down renders (every level) and stitch each into one picture.

Zoom-z picture pixel (px, py) = 2**z * (-0.524*x + 167.3, 0.524*z + 65.1)  (tarkov.dev's transform, rotated 180).
"""
import concurrent.futures as cf, io, subprocess, sys
from pathlib import Path
from PIL import Image
OUT = Path(__file__).resolve().parent / "data" / "tarkovdev"
LAYERS = {"main": "main_summer", "floor2": "2nd", "floor3": "3rd", "garage": "garage"}
URL = "https://assets.tarkov.dev/maps/groundzero/{layer}/{z}/{x}/{y}.png"
Z = int(sys.argv[1]) if len(sys.argv) > 1 else 4


def get(args):
    layer, x, y = args
    r = subprocess.run(["curl.exe", "-s", "-f", URL.format(layer=layer, z=Z, x=x, y=y)], capture_output=True, timeout=60)
    try:
        return args, Image.open(io.BytesIO(r.stdout)).convert("RGBA") if r.returncode == 0 else None
    except Exception:
        return args, None


n = 2 ** Z
X0, X1, Y0, Y1 = (36 * n) // 256, (220 * n) // 256 + 1, 0, (256 * n) // 256 + 1
for name, layer in LAYERS.items():
    m = Image.new("RGBA", ((X1 - X0) * 256, (Y1 - Y0) * 256), (0, 0, 0, 0))
    got = 0
    with cf.ThreadPoolExecutor(8) as ex:
        for (_, x, y), im in ex.map(get, [(layer, x, y) for x in range(X0, X1) for y in range(Y0, Y1)]):
            if im:
                m.paste(im, ((x - X0) * 256, (y - Y0) * 256)); got += 1
    m.save(OUT / f"{name}_z{Z}.png")
    print(name, "tiles", got, "origin tile", X0, Y0, "size", m.size)
