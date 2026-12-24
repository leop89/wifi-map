"""Builds index.html from page/template.html, page/layout.json and every walk in data/. Needs only Python.

To add a walk: copy its wifi_walk_*.csv into data/ and run  python page/build.py
"""
import csv, datetime, json, math, pathlib, re

here = pathlib.Path(__file__).resolve().parent
root = here.parent
layout = json.loads((here / "layout.json").read_text())


def coverage(points):
    """Share of the floor within 0.7 m of a reading, the distance one reading colours."""
    cells = [(x / 4 + .125, y / 4 + .125) for x in range(int(layout["size"][0] * 4)) for y in range(int(layout["size"][1] * 4))
             if any(a <= x / 4 + .125 <= c and b <= y / 4 + .125 <= d for a, b, c, d in layout["rooms"])]
    spots = {(round(x * 5) / 5, round(y * 5) / 5) for x, y in points}
    return sum(any(math.dist(c, s) < .7 for s in spots) for c in cells) / len(cells)


def read(path):
    m = re.fullmatch(r"wifi_walk_(\d{4}-\d\d-\d\d)_(\d{4})(\d\d)?", path.stem)
    when = datetime.datetime.strptime(m[1] + m[2], "%Y-%m-%d%H%M")
    quality, strength = [], []
    with open(path, newline="") as f:
        for r in csv.DictReader(f):
            kind = {"quality_percent": quality, "signal_dbm": strength}[r["kind"]]
            kind.append((round(float(r["x_m"]), 2), round(float(r["y_m"]), 2), round(float(r["value"]))))
    if len({v for *_, v in strength}) <= 5:
        strength = []                        # a value that never changes is not a measurement
    part = coverage([q[:2] for q in quality + strength])
    name = f"{when:%b} {when.day}, {when.hour % 12 or 12}:{when:%M %p}"
    print(f"{name}: {len(quality)} quality, {len(strength)} strength, {part:.0%} of the floor")
    return dict(id=path.name, name=name, note="partial" if part < .6 else "",
                layers=dict(quality=[v for q in quality for v in q], strength=[v for q in strength for v in q]))


walks = [read(f) for f in sorted((root / "data").glob("wifi_walk_*.csv"))]
page = (here / "template.html").read_text(encoding="utf-8")
(root / "index.html").write_text(page.replace("/*DATA*/null", json.dumps({**layout, "walks": walks}, separators=(",", ":"))), encoding="utf-8")
