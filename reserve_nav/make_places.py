"""Named places for the 'you are 40 m NE of ...' line: tarkov.dev's map labels plus the extracts."""
import json
from pathlib import Path
HERE = Path(__file__).resolve().parent
CFG = json.loads((HERE / "mapconfig.json").read_text(encoding="utf8"))
groups = json.loads((HERE.parent / "woods_nav" / "data" / "maps.json").read_text(encoding="utf8"))
m = next(m for g in groups if g["normalizedName"] == CFG["normalized_name"] for m in g["maps"] if m.get("projection") == "interactive")
(bx0, bz0), (bx1, bz1) = CFG["bounds"]
inb = lambda x, z: min(bx0, bx1) - 60 <= x <= max(bx0, bx1) + 60 and min(bz0, bz1) - 60 <= z <= max(bz0, bz1) + 60
places, seen = [], set()
for l in m.get("labels", []):
    if l["text"] not in seen:
        places.append({"name": l["text"], "x": l["position"][0], "z": l["position"][1], "where": "any"}); seen.add(l["text"])
for e in json.loads((HERE / "data" / "extracts.json").read_text(encoding="utf8"))["extracts"]:
    if e["kind"] != "coop" and inb(e["x"], e["z"]) and e["name"].replace(" (Flare)", "") not in seen:
        places.append({"name": e["name"].replace(" (Flare)", ""), "x": e["x"], "z": e["z"], "where": "any"})
(HERE / "data" / "places.json").write_text(json.dumps(places, indent=1, ensure_ascii=False), encoding="utf8")
print(len(places), "places")
