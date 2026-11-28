"""One-off: line up game coordinates with re3mr's Woods map image.

re3mr's map is a tilted 3D render, so a flat fit isn't enough. This fits a camera
projection (game x, height y, z -> image pixel) to extract markers whose game
coordinates come from tarkov.dev and whose pixels were read off re3mr's image.
Writes data/re3mr/calibration.json and a check image.
"""
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
DIR = HERE / "data" / "re3mr"
Image.MAX_IMAGE_PIXELS = None

# name, game (x, height, z), re3mr pixel (u, v) on the 7680 x 5168 image
POINTS = [
    ("ZB-016",            (-389.2,   4.2,   11.0), (5597, 2793)),
    ("UN Roadblock",      (-535.6,   1.5,  287.0), (6317, 3525)),
    ("Old Railway Depot", (-517.9,  10.7,  149.2), (6272, 3132)),
    ("Scav House",        ( 413.7, -12.6,  242.2), (1507, 3415)),
    ("Eastern Rocks",     (-509.4,  24.0,  -35.3), (6294, 2746)),
    ("Mountain Stash",    (-210.3,  31.5, -213.5), (4664, 2152)),
    ("Outskirts",         ( 348.1, -10.2,  359.3), (1838, 3740)),
    ("Scav Bunker",       ( 220.4,  20.5, -705.8), (2437,  830)),
    ("RUAF Gate",         (-142.4,  -0.7,  435.0), (4304, 3864)),
    ("ZB-014",            ( 447.2, -13.5,   57.5), (1365, 2926)),
    ("Dead Man's Place",  ( 195.6, -16.7,  259.2), (2652, 3460)),
    ("The Boat",          ( 176.6, -20.7,  215.9), (2733, 3380)),
    ("N. UN Roadblock",   (-557.3,   9.3,  -67.0), (6462, 2544)),
    ("Bridge V-Ex",       (-485.3,  15.6, -504.1), (6053, 1382)),
    ("Friendship Bridge", (  93.2,  16.6, -844.0), (3092,  441)),
]


# Other places named on re3mr's map (pixel positions read off the image), used for
# "120 m NE of Sawmill" text. Exit markers above are added automatically.
LANDMARKS = [
    ("Sunken Village", (4100, 888)), ("Junction", (4032, 1712)), ("Sawmill", (3400, 2740)),
    ("USEC Checkpoint", (2416, 2572)), ("Bunker under the Mountain", (5072, 1572)),
    ("Old Sawmill", (6148, 2072)), ("Train Depot", (6924, 3080)), ("Emercom Base", (4316, 3428)),
    ("Customs road", (4312, 3808)), ("Factory road", (5572, 3744)), ("Reserve (broken LAV)", (2320, 3740)),
    ("Lighthouse campsite", (1100, 3660)), ("Power Line Passage", (1100, 2600)), ("the lake", (3280, 3440)),
    ("the ponds", (3040, 1200)),
]


def fit_dlt(P, uv):
    """3x4 camera matrix from 3D-2D pairs (direct linear transform, normalised)."""
    P = np.asarray(P, float); uv = np.asarray(uv, float)
    mP, sP = P.mean(0), P.std() or 1
    mu, su = uv.mean(0), uv.std() or 1
    Pn, un = (P - mP) / sP, (uv - mu) / su
    rows = []
    for (X, Y, Z), (u, v) in zip(Pn, un):
        rows.append([X, Y, Z, 1, 0, 0, 0, 0, -u * X, -u * Y, -u * Z, -u])
        rows.append([0, 0, 0, 0, X, Y, Z, 1, -v * X, -v * Y, -v * Z, -v])
    _, _, Vt = np.linalg.svd(np.array(rows))
    Mn = Vt[-1].reshape(3, 4)
    T3 = np.eye(4); T3[:3, :3] /= sP; T3[:3, 3] = -mP / sP
    T2i = np.array([[su, 0, mu[0]], [0, su, mu[1]], [0, 0, 1]])
    M = T2i @ Mn @ T3
    return M / M[2, 3]


def fit_homography(P, uv):
    """Flat 3x3 fit that ignores height (for comparison)."""
    rows = []
    for (X, _, Z), (u, v) in zip(P, uv):
        rows.append([X, Z, 1, 0, 0, 0, -u * X, -u * Z, -u])
        rows.append([0, 0, 0, X, Z, 1, -v * X, -v * Z, -v])
    _, _, Vt = np.linalg.svd(np.array(rows, float))
    H = Vt[-1].reshape(3, 3)
    return np.hstack([H[:, :1], np.zeros((3, 1)), H[:, 1:]]) / H[2, 2]   # as 3x4 with no height term


def project(M, P):
    P = np.asarray(P, float)
    h = np.hstack([P, np.ones((len(P), 1))]) @ M.T
    return h[:, :2] / h[:, 2:3]


def px_per_m(M):
    a = project(M, [(0, 0, 0), (1, 0, 0), (0, 0, 1)])
    return (np.linalg.norm(a[1] - a[0]) + np.linalg.norm(a[2] - a[0])) / 2


def report(name, fit):
    P = [p for _, p, _ in POINTS]; uv = np.array([q for _, _, q in POINTS], float)
    M = fit(P, uv)
    err = np.linalg.norm(project(M, P) - uv, axis=1)
    loo = []
    for i in range(len(POINTS)):
        keep = [j for j in range(len(POINTS)) if j != i]
        Mi = fit([P[j] for j in keep], uv[keep])
        loo.append(np.linalg.norm(project(Mi, [P[i]])[0] - uv[i]))
    k = px_per_m(M)
    print(f"{name:12s} fit error median {np.median(err) / k:5.1f} m, max {err.max() / k:5.1f} m | "
          f"leave-one-out median {np.median(loo) / k:5.1f} m, max {max(loo) / k:5.1f} m")
    return M, err / k, np.array(loo) / k


def main():
    Mh, _, _ = report("flat", fit_homography)
    M, err, loo = report("3D camera", fit_dlt)
    for (n, _, _), e, l in zip(POINTS, err, loo):
        print(f"   {n:18s} fit {e:5.1f} m   left-out {l:5.1f} m")
    best = M if np.median(loo) <= np.median(report("flat", fit_homography)[2]) else Mh
    im = Image.open(DIR / "WoodsRe3mr.png")
    # Landmarks in game coordinates: exit markers as-is, other labels via the inverse fit (ground level).
    H = best[:, [0, 2, 3]]
    Hi = np.linalg.inv(H)
    places = [{"name": n, "x": p[0], "z": p[2]} for n, p, _ in POINTS]
    for n, (u, v) in LANDMARKS:
        g = Hi @ [u, v, 1]
        places.append({"name": n, "x": round(g[0] / g[2], 1), "z": round(g[1] / g[2], 1), "px": [u, v]})
    DIR.joinpath("calibration.json").write_text(json.dumps({
        "image": "WoodsRe3mr.jpg", "width": im.width, "height": im.height,
        "camera": best.tolist(), "px_per_m": px_per_m(best),
        "loo_median_m": float(np.median(loo)), "places": places,
        "points": [{"name": n, "game": p, "px": q} for n, p, q in POINTS],
    }, indent=1))
    jpg = DIR / "WoodsRe3mr.jpg"
    if not jpg.exists():
        im.convert("RGB").save(jpg, quality=90)
    print("saved calibration.json, using", "3D camera" if best is M else "flat")

    # check image: fitted position (magenta ring) vs marker read off the map (cyan dot)
    small = im.convert("RGB").resize((1920, round(1920 * im.height / im.width)))
    d = ImageDraw.Draw(small); f = 1920 / im.width
    fnt = ImageFont.truetype("arial.ttf", 14)
    pr = project(best, [p for _, p, _ in POINTS])
    for (n, _, q), (u, v) in zip(POINTS, pr):
        d.ellipse([q[0] * f - 4, q[1] * f - 4, q[0] * f + 4, q[1] * f + 4], fill=(0, 255, 255))
        d.ellipse([u * f - 9, v * f - 9, u * f + 9, v * f + 9], outline=(255, 0, 255), width=3)
    for name, g in (("Bus Stop shot", (-248.45, 1.75, 361.64)), ("22:01 shot", (-519.9, 17.25, -177.5))):
        u, v = project(best, [g])[0]
        d.ellipse([u * f - 8, v * f - 8, u * f + 8, v * f + 8], fill=(255, 60, 40), outline=(255, 255, 255), width=2)
        d.text((u * f + 12, v * f - 8), name, fill=(255, 255, 255), font=fnt, stroke_width=2, stroke_fill=(0, 0, 0))
    small.save(DIR / "calibration_check.jpg", quality=85)


if __name__ == "__main__":
    main()
