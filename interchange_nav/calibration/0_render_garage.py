import subprocess, sys, re
from pathlib import Path
D = Path(sys.argv[1]).resolve(); S = Path(sys.argv[2])
svg = (D/"Interchange.svg").read_text(encoding="utf8")
svg = re.sub(r'<svg ', '<svg width="4511" height="3788" ', svg, count=1)
edge = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
hide = ["First_Floor", "Second_Floor", "Base_Terrain", "Water", "Gravel", "Roads", "Rocks", "Pavement", "Outdoors", "Train_Tracks", "Buildings", "Limit", "Danger", "Powerline_Towers", "Powerlines", "Fence"]
css = "".join(f"#{h}{{display:none}}" for h in hide)
p = S/"svg_garage.html"; p.write_text(f"<html><body style='margin:0;background:#000'><style>{css}</style>{svg}</body></html>", encoding="utf8")
out = D/"svg_garage.png"
subprocess.run([edge, "--headless=new", "--disable-gpu", "--hide-scrollbars", f"--screenshot={out}", "--window-size=4511,3788", "--force-device-scale-factor=1", p.as_uri()], timeout=120, capture_output=True)
print(out.stat().st_size)
