"""Cut re3mr's Woods image into 256 px map tiles (data/re3mr/tiles/{z}/{x}/{y}.jpg).

Small tiles are far lighter for the browser and graphics card than one 7680 x 5168 picture.
Zoom 0 = the image at full size; each zoom level below halves it.
"""
from pathlib import Path

from PIL import Image

HERE = Path(__file__).resolve().parent
SRC = HERE / "data" / "re3mr" / "WoodsRe3mr.png"
OUT = HERE / "data" / "re3mr" / "tiles"
T = 256
Image.MAX_IMAGE_PIXELS = None


def main():
    full = Image.open(SRC).convert("RGB")
    W, H = full.size
    n = 0
    for z in range(0, -6, -1):
        s = 2.0 ** z
        img = full if z == 0 else full.resize((max(1, round(W * s)), max(1, round(H * s))), Image.LANCZOS)
        for tx in range((img.width + T - 1) // T):
            for ty in range((img.height + T - 1) // T):
                tile = Image.new("RGB", (T, T), (12, 14, 13))
                tile.paste(img.crop((tx * T, ty * T, min((tx + 1) * T, img.width), min((ty + 1) * T, img.height))), (0, 0))
                p = OUT / str(z) / str(tx)
                p.mkdir(parents=True, exist_ok=True)
                tile.save(p / f"{ty}.jpg", quality=85)
                n += 1
    print(f"{n} tiles written to {OUT}")


if __name__ == "__main__":
    main()
