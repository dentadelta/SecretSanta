import sys, json, numpy as np, cv2
S = sys.argv[1]
A0 = np.array([[-5.12, 0, 3004.3], [0, 5.12, 3106.2]])        # rough game -> re3mr px
F = 0.5                                                          # work at 2.56 px/m
re = cv2.imread("data/re3mr/InterchangeRe3mr.png", cv2.IMREAD_GRAYSCALE)
re = cv2.resize(re, None, fx=F, fy=F, interpolation=cv2.INTER_AREA)
td = cv2.imread("data/tarkovdev/main_z4.png", cv2.IMREAD_GRAYSCALE)
# mosaic px -> game (affine)
Mg = np.array([[-1 / (16 * 0.265), 0, (150.6 + 256 / 16) / 0.265], [0, 1 / (16 * 0.265), -134.6 / 0.265]])
Mf = np.vstack([A0 * F, [0, 0, 1]]) @ np.vstack([Mg, [0, 0, 1]])  # mosaic -> re small
h, w = re.shape
wp = cv2.warpAffine(td, Mf[:2], (w, h))
def prep(im):
    im = cv2.GaussianBlur(im.astype(np.float32), (0, 0), 1.2)
    g = cv2.magnitude(cv2.Sobel(im, cv2.CV_32F, 1, 0), cv2.Sobel(im, cv2.CV_32F, 0, 1))
    return cv2.GaussianBlur(g, (0, 0), 1.5)
GR, GW = prep(re), prep(wp)
P, R = 64, 60        # 50 m patches, +-23 m search
src, dst, q = [], [], []
for cy in range(int(700 * F) + P + R, int(5350 * F) - P - R, 40):
    for cx in range(int(250 * F) + P + R, int(5000 * F) - P - R, 40):
        t = GW[cy - P:cy + P, cx - P:cx + P]
        if (wp[cy - P:cy + P, cx - P:cx + P] == 0).mean() > 0.05: continue
        s = GR[cy - P - R:cy + P + R, cx - P - R:cx + P + R]
        r = cv2.matchTemplate(s, t, cv2.TM_CCOEFF_NORMED)
        _, mv, _, ml = cv2.minMaxLoc(r)
        r2 = r.copy(); cv2.circle(r2, ml, 8, -1, -1)
        if mv > 0.3 and mv - r2.max() > 0.06:
            src.append((cx, cy)); dst.append((cx + ml[0] - R, cy + ml[1] - R)); q.append(mv)
src, dst = np.float32(src), np.float32(dst)
print("matches", len(src))
C, inl = cv2.estimateAffine2D(src, dst, ransacReprojThreshold=4, maxIters=20000, confidence=0.9999)
inl = inl.ravel().astype(bool)
res = np.linalg.norm(np.hstack([src, np.ones((len(src), 1))]) @ C.T - dst, axis=1)
print("inliers", inl.sum(), "median resid m %.2f, 90%% %.2f" % (np.median(res[inl]) / F / 5.12, np.percentile(res[inl], 90) / F / 5.12))
A = (np.vstack([C, [0, 0, 1]]) @ np.vstack([A0 * F, [0, 0, 1]]))[:2] / F
print("game->re3mr px", A.tolist())
# store inlier game<->px pairs for local corrections
Ainv = np.linalg.inv(np.vstack([A0 * F, [0, 0, 1]]))
g = (np.hstack([src[inl], np.ones((inl.sum(), 1))]) @ Ainv.T)[:, :2]
json.dump({"game_to_px": A.tolist(), "pairs": np.hstack([g, dst[inl] / F]).tolist()}, open(f"{S}/fit2.json", "w"))
wp2 = cv2.warpAffine(td, (np.vstack([C, [0, 0, 1]]) @ Mf)[:2], (w, h))
col = cv2.cvtColor(re, cv2.COLOR_GRAY2BGR)
blend = col.copy(); blend[:, :, 2] = wp2
for (c, d), k in zip(dst, inl): cv2.circle(blend, (int(c), int(d)), 4, (0, 255, 0) if k else (255, 0, 255), 1)
cv2.imwrite(f"{S}/ov3.jpg", cv2.resize(blend[int(600 * F):, :int(5100 * F)], None, fx=0.6, fy=0.6), [cv2.IMWRITE_JPEG_QUALITY, 85])
