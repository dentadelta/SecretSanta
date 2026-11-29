"""Danger areas for this map from tarkov.dev's game data -> data/hazards.json.

minefield = mines, sniper = border snipers shoot you there, artillery = mortar strike zone.
Re-run after a game update:  python build_hazards.py
"""
import json
from pathlib import Path

import requests

HERE = Path(__file__).resolve().parent
FOLDER_MAP = {"woods_nav": "woods", "interchange_nav": "interchange", "groundzero_nav": "ground-zero"}


def map_name():
    cfg = HERE / "mapconfig.json"
    if cfg.exists():
        return json.loads(cfg.read_text(encoding="utf8"))["normalized_name"]
    return FOLDER_MAP[HERE.name]


def main():
    name = map_name()
    s = requests.Session()
    s.headers["User-Agent"] = "tarkov-locator/1.0"
    maps = s.get("https://json.tarkov.dev/regular/maps", timeout=60).json()["data"]["maps"]
    maps = list(maps.values()) if isinstance(maps, dict) else maps
    m = next(x for x in maps if x.get("normalizedName") == name)
    out = []
    for h in m.get("hazards") or []:
        # Sniper zones left out on Streets: the game data shades most of Klimov St, which you can walk safely.
        # The real kill zones at the blocked street ends are already drawn (red) in the map picture itself.
        if name == "streets-of-tarkov" and h["hazardType"] == "sniper":
            continue
        if len(h.get("outline") or []) >= 3:
            out.append({"type": h["hazardType"], "outline": [[round(p["x"], 1), round(p["z"], 1)] for p in h["outline"]]})
    for zn in ((m.get("artillery") or {}).get("zones") or []):
        if len(zn.get("outline") or []) >= 3:
            out.append({"type": "artillery", "outline": [[round(p["x"], 1), round(p["z"], 1)] for p in zn["outline"]]})
    (HERE / "data" / "hazards.json").write_text(json.dumps(out), encoding="utf8")
    counts = {}
    for h in out:
        counts[h["type"]] = counts.get(h["type"], 0) + 1
    print(f"{name}: {counts or 'no danger areas'}")


if __name__ == "__main__":
    main()
