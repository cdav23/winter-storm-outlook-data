"""One-time: the lower-48 outline for the app's 54x28 US map.

Writes model/basemap.json: one string per row, "o" = ocean / outside,
"0" = land, "1" = state line, "2" = coast. Run again only to change the size.
"""
import json
from pathlib import Path

HERE = Path(__file__).parent
W, H = 54, 28
LON0, LON1, LAT0, LAT1 = -125.0, -66.5, 24.3, 49.5


def rings_of(g):
    polys = g["coordinates"] if g["type"] == "MultiPolygon" else [g["coordinates"]]
    return [r for p in polys for r in p]


def inside(rings, x, y):
    c = False
    for r in rings:
        j = len(r) - 1
        for i in range(len(r)):
            xi, yi = r[i]
            xj, yj = r[j]
            if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
                c = not c
            j = i
    return c


geo = json.loads((HERE / "geo_states.json").read_text(encoding="utf-8"))
states = [rings_of(f["geometry"]) for f in geo["features"]
          if f["properties"]["name"] not in ("Alaska", "Hawaii", "Puerto Rico")]
sid = []
for y in range(H):
    row = []
    for x in range(W):
        lon = LON0 + (x + 0.5) / W * (LON1 - LON0)
        lat = LAT1 - (y + 0.5) / H * (LAT1 - LAT0)
        row.append(next((i for i, r in enumerate(states) if inside(r, lon, lat)), -1))
    sid.append(row)
rows = []
for y in range(H):
    s = ""
    for x in range(W):
        v = sid[y][x]
        if v < 0:
            s += "o"
            continue
        coast = any(not (0 <= x + dx < W and 0 <= y + dy < H) or sid[y + dy][x + dx] < 0
                    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)))
        line = any(0 <= x + dx < W and 0 <= y + dy < H and sid[y + dy][x + dx] >= 0 and sid[y + dy][x + dx] != v
                   for dx, dy in ((1, 0), (0, 1)))
        s += "2" if coast else ("1" if line else "0")
    rows.append(s)
out = {"w": W, "h": H, "lon0": LON0, "lon1": LON1, "lat0": LAT0, "lat1": LAT1, "rows": rows}
(HERE.parent / "model" / "basemap.json").write_text(json.dumps(out), encoding="utf-8")
print("\n".join(rows))
