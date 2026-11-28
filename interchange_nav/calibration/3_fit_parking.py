import sys, json, numpy as np, cv2
sys.path.insert(0, ".")
import svgmap
S = sys.argv[1]
A = np.array(json.load(open(f"{S}/fit2.json"))["game_to_px"])
fl = json.load(open(f"{S}/floors.json"))
F = 0.25
re = cv2.imread("data/re3mr/InterchangeRe3mr.png")
reS = cv2.resize(re, None, fx=F, fy=F, interpolation=cv2.INTER_AREA)
g3 = np.array([[0, 0, 1], [100, 0, 1], [0, 100, 1]], float)
B = (np.array([svgmap.game_to_svg(x, z) for x, z, _ in g3]).T) @ np.linalg.inv(g3.T)
G = np.linalg.inv(np.vstack([B, [0, 0, 1]]))[:2]
def svg_to_px(Ag):        # compose svg -> game -> px (full) as 2x3
    return (np.vstack([Ag, [0, 0, 1]]) @ np.vstack([G, [0, 0, 1]]))[:2]
# parking: binary mask match
x0, y0, x1, y1 = 5400, 1420, 6900, 4200
ins = cv2.cvtColor(reS[int(y0*F):int(y1*F), int(x0*F):int(x1*F)], cv2.COLOR_BGR2GRAY)
im = (cv2.GaussianBlur(ins, (0, 0), 2) > 45).astype(np.float32)
sv = cv2.imread("data/tarkovdev/svg_garage.png", cv2.IMREAD_GRAYSCALE)
best = None
for s in [0.94, 0.95, 0.96, 0.97, 0.98]:
    Ag = np.hstack([s * A[:, :2], [[0], [0]]])
    M = svg_to_px(Ag) * F
    cs = np.array([[0, 0], [sv.shape[1], 0], [0, sv.shape[0]], [sv.shape[1], sv.shape[0]]], float) @ M[:, :2].T + M[:, 2]
    off = -cs.min(0) + 100; M[:, 2] += off
    size = (int(np.ptp(cs[:, 0]) + 200), int(np.ptp(cs[:, 1]) + 200))
    wp = (cv2.warpAffine(sv, M, size) > 10).astype(np.float32)
    r = cv2.matchTemplate(wp, im, cv2.TM_CCOEFF_NORMED); r[~np.isfinite(r)] = 0
    _, mv, _, ml = cv2.minMaxLoc(r)
    # game g -> warped px = F*s*A_lin g + off (since M includes G and svg(g)); inset small px = warped - ml + (x0,y0)F
    t = (off - np.array(ml)) / F + np.array([x0, y0])
    print("parking s %.2f cc %.3f t %s" % (s, mv, np.round(t, 1)))
    if best is None or mv > best[0]: best = (mv, s, t)
mv, s, t = best
fl["parking"] = {"game_to_px": np.hstack([s * A[:, :2], t[:, None]]).tolist(), "cc": mv, "scale": s}
fl["outside"] = {"game_to_px": A.tolist()}
json.dump(fl, open(f"{S}/floors.json", "w"), indent=1)
# overlay svg edges on all insets
col = reS.copy()
for name, svgname in [("parking", "garage"), ("floor1", "floor1"), ("floor2", "floor2"), ("outside", "ground")]:
    Ag = np.array(fl[name]["game_to_px"])
    M = svg_to_px(Ag) * F
    w = cv2.warpAffine(cv2.imread(f"data/tarkovdev/svg_{svgname}.png", cv2.IMREAD_GRAYSCALE), M, (col.shape[1], col.shape[0]))
    col[cv2.Canny(w, 20, 60) > 0] = (0, 0, 255) if name != "outside" else (0, 255, 255)
cv2.imwrite(f"{S}/ov_floors.jpg", col[int(1100*F):int(4400*F), int(5200*F):], [cv2.IMWRITE_JPEG_QUALITY, 90])
