"""Exact game <-> tarkov.dev SVG pixel mapping for Interchange (from tarkov.dev's maps.json)."""
SCALE = 4                      # svg_*.png are rendered at 4x the SVG viewBox
VB = (1127.6852, 947.02582)
T = (0.265, 150.6, 0.265, 134.6)
BX = (598, -433)               # tarkov.dev bounds, x
BZ = (-442, 426)               # tarkov.dev bounds, z


def _px(x): return -T[0] * x + T[1]
def _py(z): return T[2] * z + T[3]


KU = VB[0] / (_px(BX[1]) - _px(BX[0]))
KV = VB[1] / (_py(BZ[1]) - _py(BZ[0]))


def game_to_svg(x, z):
    return (_px(x) - _px(BX[0])) * KU * SCALE, (_py(z) - _py(BZ[0])) * KV * SCALE


def svg_to_game(u, v):
    px = u / SCALE / KU + _px(BX[0])
    py = v / SCALE / KV + _py(BZ[0])
    return (T[1] - px) / T[0], (py - T[3]) / T[2]
