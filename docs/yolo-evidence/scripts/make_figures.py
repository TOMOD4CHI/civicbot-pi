"""Build the side-by-side figures and the results table of README.md from results.json + attribution.json.
Usage (from docs/yolo-evidence): python scripts/make_figures.py"""
import json
from pathlib import Path

from PIL import Image, ImageDraw

root = Path(__file__).resolve().parent.parent
res = json.loads((root / "results.json").read_text())
attr = {a["file"]: a for a in json.loads((root / "attribution.json").read_text())}
cand = res["candidate_conf"]
(root / "side-by-side").mkdir(exist_ok=True)
rows = []
for r in res["images"]:
    f = r["file"]
    left, right = Image.open(root / "raw" / f), Image.open(root / "annotated" / f)
    sheet = Image.new("RGB", (1290, 520), "white")
    sheet.paste(left, (0, 40)); sheet.paste(right, (650, 40))
    d = ImageDraw.Draw(sheet)
    d.text((8, 12), f"{f[:-4]}  photo", fill="black")
    verdict = f"detected, confidence {r['max_conf']:.2f}" if r["detections"] else f"not detected (best score {r['max_conf']:.2f}, threshold {cand})"
    d.text((658, 12), f"{f[:-4]}  detector + overlay: {verdict}", fill="black")
    sheet.save(root / "side-by-side" / f, quality=88)
    a = attr[f]
    rows.append(f"| {f[:-4]} | {'**yes**' if r['detections'] else 'no'} | {r['max_conf']:.2f} | {len(r['detections'])} | "
                f"[{a['title'].removeprefix('File:')}]({a['page']}) | {a['artist']} | {a['license']} |")
(root / "results_table.md").write_text(
    "| Image | Detected | Best score | Boxes drawn | Source (Wikimedia Commons) | Author | Licence |\n|---|---|---|---|---|---|---|\n" + "\n".join(rows) + "\n")
print(len(rows), "figures")
