"""Download tarkov.dev's Interchange top-down render (zoom 4) and stitch it. Used only for calibration."""
import concurrent.futures as cf, io, subprocess
from pathlib import Path
from PIL import Image
Z = 4
OUT = Path(__file__).resolve().parent / "data" / "tarkovdev"
URL = "https://assets.tarkov.dev/maps/interchange/main/{z}/{x}/{y}.png"
def get(t):
    x, y = t
    r = subprocess.run(["curl.exe", "-s", "-f", URL.format(z=Z, x=x, y=y)], capture_output=True, timeout=60)
    try:
        return t, Image.open(io.BytesIO(r.stdout)).convert("RGB") if r.returncode == 0 else None
    except Exception:
        return t, None
X0, X1, Y0, Y1 = -1, 17, 0, 16
m = Image.new("RGB", ((X1 - X0) * 256, (Y1 - Y0) * 256))
n = 0
with cf.ThreadPoolExecutor(8) as ex:
    for (x, y), im in ex.map(get, [(x, y) for x in range(X0, X1) for y in range(Y0, Y1)]):
        n += im is not None
        if im: m.paste(im, ((x - X0) * 256, (y - Y0) * 256))
m.save(OUT / f"main_z{Z}.png")
print("tiles", n, "origin tile", X0, Y0, "size", m.size)
