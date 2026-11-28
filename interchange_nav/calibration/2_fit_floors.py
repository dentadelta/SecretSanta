import sys, json, numpy as np, cv2
sys.path.insert(0, ".")
import svgmap
S = sys.argv[1]
A = np.array(json.load(open(f"{S}/fit2.json"))["game_to_px"])     # game -> main px (full)
F = 0.5
re = cv2.imread("data/re3mr/InterchangeRe3mr.png", cv2.IMREAD_GRAYSCALE)
reS = cv2.resize(re, None, fx=F, fy=F, interpolation=cv2.INTER_AREA)
g3 = np.array([[0, 0, 1], [100, 0, 1], [0, 100, 1]], float)
B = (np.array([svgmap.game_to_svg(x, z) for x, z, _ in g3]).T) @ np.linalg.inv(g3.T)
G = np.linalg.inv(np.vstack([B, [0, 0, 1]]))[:2]                  # svg -> game
def prep(im):
    im = cv2.GaussianBlur(im.astype(np.float32), (0, 0), 2.0)
    g = cv2.magnitude(cv2.Sobel(im, cv2.CV_32F, 1, 0), cv2.Sobel(im, cv2.CV_32F, 0, 1))
    return cv2.GaussianBlur(g, (0, 0), 2.0)
insets = {"floor1": (7000, 1450, 8680, 4150), "floor2": (8650, 2100, 9450, 3450)}
scales = [float(s) for s in sys.argv[2].split(",")] if len(sys.argv) > 2 else list(np.linspace(0.86, 1.04, 19))
out = {}
for name, (x0, y0, x1, y1) in insets.items():
    sv = cv2.imread(f"data/tarkovdev/svg_{name}.png", cv2.IMREAD_GRAYSCALE)
    tpl = prep(reS[int(y0 * F):int(y1 * F), int(x0 * F):int(x1 * F)])
    res = []
    for s in scales:
        L = s * A[:, :2] * F                                       # game -> small px (linear)
        Msv = np.hstack([L @ G[:, :2], (L @ G[:, 2])[:, None]])    # svg -> small px, no translation yet
        cs = np.array([[0, 0], [sv.shape[1], 0], [0, sv.shape[0]], [sv.shape[1], sv.shape[0]]], float) @ Msv[:, :2].T + Msv[:, 2]
        off = -cs.min(0) + 150; Msv[:, 2] += off
        size = (int(cs[:, 0].max() - cs[:, 0].min() + 300), int(cs[:, 1].max() - cs[:, 1].min() + 300))
        wp = prep(cv2.warpAffine(sv, Msv, size))
        r = cv2.matchTemplate(wp, tpl, cv2.TM_CCOEFF_NORMED)
        th, tw = tpl.shape
        cover = cv2.boxFilter((wp > 0.02 * wp.max()).astype(np.float32), -1, (tw, th), anchor=(0, 0), normalize=True, borderType=cv2.BORDER_CONSTANT)[:r.shape[0], :r.shape[1]]
        r[~np.isfinite(r)] = 0; r[cover < 0.15] = 0
        _, mv, _, ml = cv2.minMaxLoc(r)
        # inset small px q = Msv(svg) - ml + (x0,y0)*F  ->  game->inset full px: s*A_lin g + t
        # Msv(svg(g)) = L g + Msv_t'  where svg(g)=B g ; L@G@B = L ; Msv[:,2] = L@G_t + off
        t = (L @ (G[:, :2] @ B[:, 2] + G[:, 2]) + off - np.array(ml) + np.array([x0, y0]) * F) / F
        res.append((mv, s, t.tolist()))
    res.sort(reverse=True)
    for r_ in res[:4]: print(name, "cc %.3f scale %.3f t %s" % (r_[0], r_[1], np.round(r_[2], 1)))
    mv, s, t = res[0]
    out[name] = {"game_to_px": np.hstack([s * A[:, :2], np.array(t)[:, None]]).tolist(), "cc": mv, "scale": s}
json.dump(out, open(f"{S}/floors.json", "w"), indent=1)
