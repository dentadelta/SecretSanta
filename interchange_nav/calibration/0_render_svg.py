import subprocess, sys, re
from pathlib import Path
D = Path(sys.argv[1]); S = Path(sys.argv[2])
svg = (D/"Interchange.svg").read_text(encoding="utf8")
svg = re.sub(r'<svg ', '<svg width="4511" height="3788" ', svg, count=1)
edge = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
for name, hide in [("ground", ["First_Floor","Second_Floor"]), ("floor1", ["Ground_Level","Second_Floor"]), ("floor2", ["Ground_Level","First_Floor"])]:
    css = "".join(f"#{h}{{display:none}}" for h in hide)
    html = f"<html><body style='margin:0;background:#000'><style>{css}</style>{svg}</body></html>"
    p = S/f"svg_{name}.html"; p.write_text(html, encoding="utf8")
    out = D/f"svg_{name}.png"
    subprocess.run([edge, "--headless=new", "--disable-gpu", "--hide-scrollbars", f"--screenshot={out}", "--window-size=4511,3788", "--force-device-scale-factor=1", p.as_uri()], timeout=120, capture_output=True)
    print(name, out.exists() and out.stat().st_size)
