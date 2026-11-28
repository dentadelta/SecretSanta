"""Fit game (x, z) -> re3mr Terminal pixel.

re3mr's map is a flat top-down drawing, turned ~90° (west at the top). tarkov.dev's drawing is tied
exactly to game coordinates. Step 1: brute-force search (rotation, scale, shift) matching the docks'
outline (everything that isn't water) in both. Step 2: local patch matching on edges to refine,
then a robust affine fit. Writes data/calibration.json.
"""
import json, sys
from pathlib import Path
import numpy as np, cv2
HERE = Path(__file__).resolve().parent.parent
DATA = HERE / "data"
fl_A = None
re_bgr = cv2.imread(str(DATA / "re3mr" / "TerminalRe3mr.jpg"))
sv_bgr = cv2.imread(str(DATA / "tarkovdev" / "svg_ground_4.png"))
SV_A = json.loads((DATA / "svg_frame.json").read_text())["game_to_px"]       # game -> svg_ground_4 px
# masks: "not water"
def re_mask(im):
    b = cv2.blur(im.astype(np.int16), (9, 9))
    B, G, R = b[..., 0], b[..., 1], b[..., 2]
    m = ((np.abs(B - R) < 7) & (np.abs(G - R) < 7) & (R > 15)).astype(np.uint8) * 255
    m[int(0.77 * im.shape[0]):, int(0.66 * im.shape[1]):] = 0     # legend box
    m[:int(0.62 * im.shape[0]), :int(0.11 * im.shape[1])] = 0     # objectives text
    m[:int(0.11 * im.shape[0]), :int(0.24 * im.shape[1])] = 0     # title
    return cv2.medianBlur(m, 5)
def sv_mask(im):
    b = im.astype(np.int16)
    water = (np.abs(b[..., 0] - 150) < 12) & (np.abs(b[..., 1] - 107) < 12) & (np.abs(b[..., 2] - 74) < 12)
    land = (np.abs(b[..., 0] - 84) < 14) & (np.abs(b[..., 1] - 80) < 14) & (np.abs(b[..., 2] - 31) < 14)
    bg = (b.sum(2) < 90)
    m = (~water & ~land & ~bg).astype(np.uint8) * 255
    return cv2.medianBlur(m, 5)
FR, FS = 0.1, 0.25                      # work scales: re3mr 1/10, svg 1/4 (~1 px per m both)
mr = cv2.resize(re_mask(re_bgr), None, fx=FR, fy=FR, interpolation=cv2.INTER_AREA).astype(np.float32) / 255
ms = cv2.resize(sv_mask(sv_bgr), None, fx=FS, fy=FS, interpolation=cv2.INTER_AREA).astype(np.float32) / 255
ys, xs = np.nonzero(ms > 0.5)
best = None
for ang in np.arange(-102, -77, 1.0):
    for sc in np.arange(0.85, 1.25, 0.025):
        M = cv2.getRotationMatrix2D((0, 0), ang, sc)
        cs = np.array([[0, 0, 1], [ms.shape[1], 0, 1], [0, ms.shape[0], 1], [ms.shape[1], ms.shape[0], 1]], float) @ M.T
        off = -cs.min(0); M[:, 2] += off
        size = (int(np.ptp(cs[:, 0])) + 1, int(np.ptp(cs[:, 1])) + 1)
        tpl = cv2.warpAffine(ms, M, size)
        yy, xx = np.nonzero(tpl > 0.5)
        tpl = tpl[yy.min():yy.max() + 1, xx.min():xx.max() + 1]; M[:, 2] -= [xx.min(), yy.min()]
        if tpl.shape[0] > mr.shape[0] or tpl.shape[1] > mr.shape[1]:
            pad = ((0, max(0, tpl.shape[0] - mr.shape[0]) + 2), (0, max(0, tpl.shape[1] - mr.shape[1]) + 2))
            big = np.pad(mr, pad)
        else:
            big = mr
        r = cv2.matchTemplate(big, tpl, cv2.TM_CCORR_NORMED)
        _, mv, _, ml = cv2.minMaxLoc(r)
        if best is None or mv > best[0]:
            Mf = M.copy(); Mf[:, 2] += ml
            best = (mv, ang, sc, Mf)
print("coarse: score %.3f angle %.1f scale %.3f" % best[:3])
# svg px -> re3mr px (full):  re = (1/FR) * Mf * (FS * svg)
Mf = best[3]
C = np.vstack([Mf, [0, 0, 1]]) @ np.diag([FS, FS, 1]); C = np.diag([1 / FR, 1 / FR, 1]) @ C
# refine with local patches on edges at 0.4 px/re3mr px
F = 0.25
re_g = cv2.resize(cv2.cvtColor(re_bgr, cv2.COLOR_BGR2GRAY), None, fx=F, fy=F, interpolation=cv2.INTER_AREA)
h, w = re_g.shape
W2 = (np.diag([F, F, 1]) @ C)[:2]
sv_w = cv2.warpAffine(cv2.cvtColor(sv_bgr, cv2.COLOR_BGR2GRAY), W2, (w, h))
mk = cv2.warpAffine(np.full(sv_bgr.shape[:2], 255, np.uint8), W2, (w, h))
def edges(im):
    im = cv2.GaussianBlur(im.astype(np.float32), (0, 0), 2.0)
    g = cv2.magnitude(cv2.Sobel(im, cv2.CV_32F, 1, 0), cv2.Sobel(im, cv2.CV_32F, 0, 1))
    return cv2.GaussianBlur(g, (0, 0), 2.0)
ER, EW = edges(re_g), edges(sv_w)
ok_re = cv2.resize(re_mask(re_bgr), (w, h)) > 0
P_, R_ = 70, 45
src, dst = [], []
for cy in range(P_ + R_, h - P_ - R_, 35):
    for cx in range(P_ + R_, w - P_ - R_, 35):
        if (mk[cy - P_:cy + P_, cx - P_:cx + P_] == 0).any() or ok_re[cy - P_:cy + P_, cx - P_:cx + P_].mean() < 0.3:
            continue
        t = EW[cy - P_:cy + P_, cx - P_:cx + P_]
        if t.std() < 1e-3: continue
        s = ER[cy - P_ - R_:cy + P_ + R_, cx - P_ - R_:cx + P_ + R_]
        r = cv2.matchTemplate(s, t, cv2.TM_CCOEFF_NORMED)
        _, mv, _, ml = cv2.minMaxLoc(r)
        r2 = r.copy(); cv2.circle(r2, ml, 8, -1, -1)
        if mv > 0.35 and mv - r2.max() > 0.04:
            src.append((cx, cy)); dst.append((cx + ml[0] - R_, cy + ml[1] - R_))
src, dst = np.float32(src), np.float32(dst)
Cc, inl = cv2.estimateAffine2D(src, dst, ransacReprojThreshold=4, maxIters=20000, confidence=0.9999)
inl = inl.ravel().astype(bool)
res = np.linalg.norm(np.hstack([src, np.ones((len(src), 1))]) @ Cc.T - dst, axis=1)[inl] / F
# game -> re3mr full px
G2R = np.diag([1 / F, 1 / F, 1]) @ np.vstack([Cc, [0, 0, 1]]) @ np.diag([F, F, 1]) @ C @ np.vstack([np.array(SV_A), [0, 0, 1]])
pxm = abs(np.linalg.det(G2R[:2, :2])) ** 0.5
print(f"refine: {len(src)} matches, {inl.sum()} kept, median {np.median(res) / pxm:.2f} m, 90% {np.percentile(res, 90) / pxm:.2f} m, {pxm:.2f} px/m")
print("game->px", G2R[:2].tolist())
(DATA / "calibration.json").write_text(json.dumps({"game_to_px": G2R[:2].tolist(),
    "_note": "game (x, z) -> re3mr Terminal pixel; made by calibration/fit_re3mr.py"}, indent=1))
if len(sys.argv) > 1:
    big = cv2.warpAffine(sv_bgr, (np.diag([1 / F, 1 / F, 1]) @ np.vstack([Cc, [0, 0, 1]]) @ np.diag([F, F, 1]) @ C)[:2] * 0.15 + [[0, 0, 0], [0, 0, 0]], (int(re_bgr.shape[1] * 0.15), int(re_bgr.shape[0] * 0.15)))
    small = cv2.resize(re_bgr, (big.shape[1], big.shape[0]))
    e = cv2.Canny(cv2.cvtColor(big, cv2.COLOR_BGR2GRAY), 40, 120)
    small[e > 0] = (0, 0, 255)
    cv2.imwrite(sys.argv[1], small, [cv2.IMWRITE_JPEG_QUALITY, 88])
