"""Build the extract library (data/extracts.json) from tarkov.dev's game data.

Every extract with its in-game English name, exact position, who can use it, and kind
(car = pay-to-ride V-Ex, flare = needs a flare, coop = needs a scav/PMC partner,
item = needs an item). Re-run after a game update:  python <map>_nav\\build_extracts.py
"""
import json
from pathlib import Path

import requests

HERE = Path(__file__).resolve().parent
OUT = HERE / "data" / "extracts.json"
MAPS = "https://json.tarkov.dev/regular/maps"
NAMES = "https://json.tarkov.dev/regular/maps_en"


def main():
    s = requests.Session()
    s.headers["User-Agent"] = "tarkov-locator/1.0"
    data = s.get(MAPS, timeout=60).json()["data"]["maps"]
    en = s.get(NAMES, timeout=60).json()["data"]
    maps = list(data.values()) if isinstance(data, dict) else data
    name = json.loads((HERE / "mapconfig.json").read_text(encoding="utf8"))["normalized_name"]
    ic = next(m for m in maps if m.get("normalizedName") == name)
    lib = {}
    for e in ic["extracts"]:
        name = en.get(e["name"], e["name"])
        low = name.lower()
        if "(co-op)" in low:
            kind = "coop"
        elif "(flare)" in low:
            kind = "flare"
        elif "v-ex" in low:
            kind = "car"
        elif e.get("transferItem"):
            kind = "item"
        else:
            kind = "normal"
        p = e["position"]
        entry = lib.setdefault(name, {"name": name, "kind": kind, "factions": [], "x": round(p["x"], 1), "z": round(p["z"], 1)})
        entry["factions"].append(e["faction"])
    transits = [{"name": en.get(t["description"], t["description"]), "x": round(t["position"]["x"], 1),
                 "z": round(t["position"]["z"], 1)} for t in ic.get("transits", [])]
    OUT.write_text(json.dumps({"extracts": sorted(lib.values(), key=lambda e: e["name"]), "transits": transits}, indent=1),
                   encoding="utf8")
    for e in sorted(lib.values(), key=lambda e: e["name"]):
        print(f"  {e['name']:30s} {e['kind']:6s} {'/'.join(e['factions']):12s} x={e['x']:7.1f} z={e['z']:7.1f}")
    print(f"{len(lib)} extracts, {len(transits)} transits -> {OUT}")


if __name__ == "__main__":
    main()
