"""Street heights for this map from tarkov.dev's game data -> data/ground.json.

Spawn points, extracts and BTR stops are all at street level, so they show how high the street is
in each part of the map. watch.py uses them to tell the ground floor from one floor up.
Re-run after a game update:  python build_ground.py
"""
import json
from pathlib import Path

import requests

HERE = Path(__file__).resolve().parent


def main():
    name = json.loads((HERE / "mapconfig.json").read_text(encoding="utf8"))["normalized_name"]
    s = requests.Session()
    s.headers["User-Agent"] = "map-tool/1.0"
    maps = s.get("https://json.tarkov.dev/regular/maps", timeout=60).json()["data"]["maps"]
    maps = list(maps.values()) if isinstance(maps, dict) else maps
    m = next(x for x in maps if x.get("normalizedName") == name)
    out = []
    for key in ("spawns", "extracts", "btrStops", "transits"):
        for o in m.get(key) or []:
            p = o.get("position") or {}
            if "y" in p:
                out.append([round(p["x"], 1), round(p["y"], 2), round(p["z"], 1)])
    (HERE / "data" / "ground.json").write_text(json.dumps(out), encoding="utf8")
    print(f"{name}: {len(out)} street-level points")


if __name__ == "__main__":
    main()
