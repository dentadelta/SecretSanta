"""Shared bits: where the screenshots are, and reading position + facing out of a Tarkov screenshot's file name."""
import math
import os
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
SHOTS = Path(os.environ.get("TARKOV_SHOTS", HERE.parent))   # TARKOV_SHOTS: only for testing

# e.g. 2026-11-14[21-46]_-248.45, 1.75, 361.64_0.01275, -0.61467, -0.00993, -0.78862_13.38 (0).png
NUM = r"(-?\d+(?:\.\d+)?)"
NAME_RE = re.compile(
    r"^(?P<date>\d{4}-\d{2}-\d{2})\[(?P<hh>\d{2})-(?P<mm>\d{2})\]_"
    + rf"{NUM}, {NUM}, {NUM}_{NUM}, {NUM}, {NUM}, {NUM}_"
)


def parse_name(name):
    m = NAME_RE.match(name)
    if not m:
        return None
    x, y, z, qx, qy, qz, qw = (float(v) for v in m.groups()[3:10])
    # Unity forward vector (0,0,1) rotated by the quaternion; only the ground plane matters.
    fx = 2 * (qx * qz + qw * qy)
    fz = 1 - 2 * (qx * qx + qy * qy)
    pitch = math.degrees(math.asin(max(-1, min(1, -2 * (qy * qz - qw * qx)))))
    return {"time": f"{m['date']} {m['hh']}:{m['mm']}", "x": x, "y": y, "z": z, "fx": fx, "fz": fz, "pitch": pitch}


def compass(dx, dy):
    """Image-space direction -> map compass word (map top = north)."""
    bearing = (math.degrees(math.atan2(dx, -dy)) + 360) % 360
    words = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE",
             "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"]
    return bearing, words[int((bearing + 11.25) // 22.5) % 16]
