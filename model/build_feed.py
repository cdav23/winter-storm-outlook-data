"""Winter Storm Outlook feed builder.

Every run pulls the Weather Prediction Center's winter layers from NOAA's
public map service (no keys), burns them onto a 0.1-degree grid over the lower
48, and writes:

  feed/national.json      map, hot spots, alert counts, WPC headline, the
                          cities with any risk (for "nearest storm"), and the
                          list of grid tiles that have anything in them
  feed/t/r<R>c<C>.json    one file per 1x1-degree tile with winter weather:
                          {"<cell>": "<code>"} for each cell with a value

Cell code (50 characters):
  35  WSSI-P chance of each impact level (Winter Weather Area, Minor,
      Moderate, Major, Extreme) for each of 7 local days, level-major;
      one character each from PROB_CH (0,5,10,20,...,90,95 %)
  12  snow/ice odds for days 0-2: 4 in+, 8 in+, 12 in+, ice 0.25 in+;
      0 = under 10%, 1 = 10-39%, 2 = 40-69%, 3 = 70%+
   3  WSSI (deterministic) worst impact for days 0-2: "-" none, 0 = Winter
      Weather Area, 1 = Minor ... 4 = Extreme

WPC layers come from separate runs; a layer more than 6 hours older than the
newest in its group is dropped, and snow odds are kept consistent
(4 in+ >= 8 in+ >= 12 in+).
"""
import datetime as dt
import gzip
import hashlib
import html
import json
import math
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path
from zoneinfo import ZoneInfo

import softfail
from wpc_headline import headline

HERE = Path(__file__).parent
ROOT = HERE.parent
FEED = ROOT / "feed"
STATE = HERE / "state"
# (WPC blocks user agents containing the word "outlook")
UA = {"User-Agent": "wso-feed-builder (github.com/cdav23)"}
SVC = "https://mapservices.weather.noaa.gov/vector/rest/services"
ET = ZoneInfo("America/New_York")

LON0, LAT1, RES = -125.0, 49.5, 0.1
GW, GH = 585, 252                      # 125W..66.5W x 49.5N..24.3N
TILE = 10
LV = ["wwa", "minor", "moderate", "major", "extreme"]
PROBS = [0, 5, 10, 20, 30, 40, 50, 60, 70, 80, 90, 95]
PROB_CH = "0123456789AB"
CAT = {"Slight (10-39%)": 1, "Moderate (40-69%)": 2, "High (70-100%)": 3}
DLEV = {"WINTER WEATHER AREA": 0, "MINOR": 1, "MODERATE": 2, "MAJOR": 3, "EXTREME": 4}
WSSIP = {"wwa": 10, "minor": 1, "moderate": 2, "major": 3, "extreme": 4}
SNOW = {"s4": 1, "s8": 2, "s12": 3, "ice": 4}       # + (day-1)*5
DAYN = ["MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"]


def get(url, tries=3, raw=False):
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=90) as r:
                b = r.read()
            return b.decode("utf-8", "replace") if raw else json.loads(b)
        except Exception:
            if i == tries - 1:
                raise
            time.sleep(4 * (i + 1))


def layer(path, lid):
    base = {"where": "1=1", "outFields": "*", "returnGeometry": "true", "outSR": 4326,
            "maxAllowableOffset": 0.02, "geometryPrecision": 3, "f": "json"}
    feats, off = [], 0
    while True:
        q = urllib.parse.urlencode({**base, "resultOffset": off, "resultRecordCount": 200})
        d = get(f"{SVC}/{path}/MapServer/{lid}/query?{q}")
        if "error" in d and off == 0 and "pagination" in str(d["error"]).lower():
            # the service sometimes drops paging for a while; a layer fits in one unpaged reply
            d = get(f"{SVC}/{path}/MapServer/{lid}/query?{urllib.parse.urlencode(base)}")
            if "error" not in d:
                if d.get("exceededTransferLimit"):
                    raise urllib.error.URLError(f"{path}/{lid}: unpaged reply cut off at the record limit")
                return d.get("features", [])
        if "error" in d:
            raise urllib.error.URLError(f"{path}/{lid}: {d['error']}")
        f = d.get("features", [])
        feats += f
        if not d.get("exceededTransferLimit") or not f:
            return feats
        off += len(f)


# ---------- grid burning ----------

def spans(rings):
    """Scanline fill (even-odd over all rings): {row: [(col0, col1), ...]}."""
    cross = {}
    for ring in rings:
        n = len(ring)
        for k in range(n - 1):
            x1, y1 = ring[k]
            x2, y2 = ring[k + 1]
            if y1 == y2:
                continue
            lo, hi = min(y1, y2), max(y1, y2)
            # one spare row each way: rounding here must not drop a row, the test below decides
            r0 = max(0, math.ceil((LAT1 - hi) / RES - 0.5) - 1)
            r1 = min(GH - 1, math.floor((LAT1 - lo) / RES - 0.5) + 1)
            for r in range(r0, r1 + 1):
                lat = LAT1 - (r + 0.5) * RES
                if (y1 > lat) != (y2 > lat):
                    cross.setdefault(r, []).append(x1 + (lat - y1) * (x2 - x1) / (y2 - y1))
    out = {}
    for r, xs in cross.items():
        xs.sort()
        for a, b in zip(xs[0::2], xs[1::2]):
            c0 = max(0, math.ceil((a - LON0) / RES - 0.5))
            c1 = min(GW - 1, math.floor((b - LON0) / RES - 0.5))
            if c0 <= c1:
                out.setdefault(r, []).append((c0, c1))
    return out


def burn_max(grid, rings, value, lon_day=None):
    """grid[r*GW+c] = max(existing, value); lon_day(lon) -> grid (per-day) when the
    value's day depends on the cell's longitude (local midnight)."""
    for r, segs in spans(rings).items():
        for c0, c1 in segs:
            g = grid
            if lon_day is not None:
                g = lon_day(LON0 + ((c0 + c1) / 2 + 0.5) * RES)
                if g is None:
                    continue
            base = r * GW
            for i in range(base + c0, base + c1 + 1):
                if g[i] < value:
                    g[i] = value


def issue_ms(a):
    for k in ("idp_filedate", "idp_ingestdate"):
        if a.get(k):
            return a[k]
    return 0


def build():
    now = dt.datetime.now(dt.timezone.utc)
    today = now.astimezone(ET).date()
    days = [today + dt.timedelta(days=i) for i in range(7)]

    # WSSI-P: 24-hour windows every 6 hours, chance of each impact level
    wp = {k: [bytearray(GW * GH) for _ in range(7)] for k in LV}
    for k in LV:
        for f in layer("outlooks/wpc_wssi_p", WSSIP[k]):
            a, g = f["attributes"], (f.get("geometry") or {}).get("rings")
            if not g:
                continue
            centre = a["validstartdatetime"] / 1000 + 12 * 3600
            pi = PROBS.index(int(a["prob"])) if int(a["prob"]) in PROBS else 0

            def lon_day(lon, centre=centre, k=k):
                local = dt.datetime.fromtimestamp(centre, dt.timezone.utc) + dt.timedelta(hours=round(lon / 15))
                i = (local.date() - today).days
                return wp[k][i] if 0 <= i < 7 else None
            burn_max(None, g, pi, lon_day)

    # snow/ice odds, days 1-3 (12Z-12Z windows), stale layers dropped
    snow = {(d, k): bytearray(GW * GH) for d in range(3) for k in SNOW}
    raw = {}
    for d in (1, 2, 3):
        for k, off in SNOW.items():
            raw[(d, k)] = layer("precip/wpc_prob_winter_precip", (d - 1) * 5 + off)
    newest = max((issue_ms(f["attributes"]) for fs in raw.values() for f in fs), default=0)
    dropped = []
    for (d, k), fs in raw.items():
        if not fs:
            continue
        if newest - max(issue_ms(f["attributes"]) for f in fs) > 6 * 3600 * 1000:
            dropped.append(f"day{d}_{k}")
            continue
        for f in fs:
            a, g = f["attributes"], (f.get("geometry") or {}).get("rings")
            v = CAT.get(a.get("outlook"), 0)
            if not g or not v:
                continue
            m = re.match(r"(\d\d)Z (\d\d)/(\d\d)/(\d\d)", a.get("valid_time", ""))
            if not m:
                continue
            start = dt.datetime(2000 + int(m.group(4)), int(m.group(2)), int(m.group(3)), int(m.group(1)), tzinfo=dt.timezone.utc)
            i = (start.astimezone(ET).date() - today).days
            if 0 <= i < 3:
                burn_max(snow[(i, k)], g, v)
    for i in range(3):
        s4, s8, s12 = snow[(i, "s4")], snow[(i, "s8")], snow[(i, "s12")]
        for j in range(GW * GH):
            if s12[j] > s8[j]:
                s8[j] = s12[j]
            if s8[j] > s4[j]:
                s4[j] = s8[j]

    # WSSI deterministic, days 1-3
    wd = [bytearray(GW * GH) for _ in range(3)]       # stored as level + 1
    for d in (1, 2, 3):
        for f in layer("outlooks/wpc_wssi", d):
            a, g = f["attributes"], (f.get("geometry") or {}).get("rings")
            if not g or a.get("impact") not in DLEV:
                continue
            m = re.match(r"(\d\d)Z (\d\d)/(\d\d)/(\d\d)", a.get("start_time", "") or a.get("valid_time", ""))
            if not m:
                continue
            start = dt.datetime(2000 + int(m.group(4)), int(m.group(2)), int(m.group(3)), int(m.group(1)), tzinfo=dt.timezone.utc)
            i = (start.astimezone(ET).date() - today).days
            if 0 <= i < 3:
                burn_max(wd[i], g, DLEV[a["impact"]] + 1)

    # cell codes -> tiles
    tiles = {}
    for j in range(GW * GH):
        code = "".join(PROB_CH[wp[k][d][j]] for k in LV for d in range(7))
        code += "".join(str(snow[(d, k)][j]) for d in range(3) for k in SNOW)
        code += "".join("-" if wd[d][j] == 0 else str(wd[d][j] - 1) for d in range(3))
        if code.strip("0-") == "":
            continue
        r, c = divmod(j, GW)
        tiles.setdefault(f"r{r // TILE}c{c // TILE}", {})[str((r % TILE) * TILE + c % TILE)] = code

    def cell(lat, lon):
        r, c = int((LAT1 - lat) / RES), int((lon - LON0) / RES)
        if not (0 <= r < GH and 0 <= c < GW):
            return None
        return tiles.get(f"r{r // TILE}c{c // TILE}", {}).get(str((r % TILE) * TILE + c % TILE))

    def decode(code):
        if not code:
            return None
        p = [[PROBS[PROB_CH.index(code[li * 7 + d])] for d in range(7)] for li in range(5)]
        sn = [[int(code[35 + d * 4 + k]) for k in range(4)] for d in range(3)]
        return p, sn

    # national map: worst level with >= 30% on any day, 3x3 cells around each pixel centre
    base = json.loads((HERE / "basemap.json").read_text(encoding="utf-8"))
    BW, BH = base["w"], base["h"]
    lv_rows = []
    for y in range(BH):
        s = ""
        for x in range(BW):
            if base["rows"][y][x] == "o":
                s += "o"
                continue
            lon = base["lon0"] + (x + 0.5) / BW * (base["lon1"] - base["lon0"])
            lat = base["lat1"] - (y + 0.5) / BH * (base["lat1"] - base["lat0"])
            best = -1
            for dy in (-RES, 0, RES):
                for dx in (-RES, 0, RES):
                    v = decode(cell(lat + dy, lon + dx))
                    if v:
                        for li in range(5):
                            if max(v[0][li]) >= 30:
                                best = max(best, li)
            s += str(best + 1)
        lv_rows.append(s)

    # cities: hot spots + anywhere with risk (the app finds the nearest)
    cities = json.loads((ROOT / "tools" / "cities.json").read_text(encoding="utf-8"))
    risk = []
    for name, st, lat, lon in cities:
        v = decode(cell(lat, lon))
        if not v:
            continue
        p, sn = v
        minor, mod, major = max(p[1]), max(p[2]), max(max(p[3]), max(p[4]))
        s8 = max(sn[d][1] for d in range(3))
        if minor < 30 and s8 == 0 and mod == 0:
            continue
        day = max(range(7), key=lambda d: (max(p[3][d], p[4][d]), p[2][d], p[1][d]))
        risk.append({"n": name.upper(), "st": st, "lat": lat, "lon": lon, "minor": minor, "mod": mod,
                     "major": major, "day": day, "s8": s8})
    hot = sorted([r for r in risk if r["mod"] > 0 or r["minor"] >= 30],
                 key=lambda r: (-r["mod"], -r["major"], -r["minor"]))[:8]

    # national winter alert counts
    al = get("https://api.weather.gov/alerts/active?status=actual&message_type=alert,update")
    counts = {}
    for f in al.get("features", []):
        e = f["properties"]["event"]
        if re.search(r"Winter|Blizzard|Ice Storm|Lake Effect Snow|Snow Squall", e):
            counts[e] = counts.get(e, 0) + 1

    # WPC heavy snow discussion headline
    wpc = {}
    try:
        t = get("https://www.wpc.ncep.noaa.gov/discussions/hpcdiscussions.php?disc=qpfhsd", raw=True)
        t = html.unescape(re.sub(r"<[^>]+>", " ", t)).replace("\r", "")
        t = t[t.find("Probabilistic Heavy Snow"):]
        flat = " ".join(t.split())
        m = re.search(r"(\d{3,4}) ([AP]M) ([A-Z]{3}) (\w{3}) (\w{3}) (\d+) \d{4}", flat)
        h = headline(t)
        if m and h:
            hm = m.group(1)
            wpc = {"issued": f"{int(hm[:-2])}:{hm[-2:]} {m.group(2)} {m.group(3)} {m.group(4).upper()} {m.group(5).upper()} {m.group(6)}",
                   "main": h}
    except Exception as e:  # headline is a nice-to-have; keep the rest of the feed
        print("WPC discussion unavailable:", e)

    national = {
        "v": 1, "as_of": now.strftime("%Y-%m-%dT%H:%MZ"),
        "days": [x.isoformat() for x in days], "dn": [DAYN[x.weekday()] for x in days], "dd": [x.day for x in days],
        "mon": [x.strftime("%b").upper() for x in days],
        "grid": {"lon0": LON0, "lat1": LAT1, "res": RES, "w": GW, "h": GH, "tile": TILE},
        "map": {"w": BW, "h": BH, "lon0": base["lon0"], "lon1": base["lon1"], "lat0": base["lat0"], "lat1": base["lat1"],
                "base": base["rows"], "lv": lv_rows},
        "hot": hot, "risk": risk, "counts": counts, "wpc": wpc,
        "tiles": sorted(tiles), "dropped": dropped,
    }

    # write fresh feed dir
    if FEED.exists():
        for p in sorted(FEED.rglob("*"), reverse=True):
            p.unlink() if p.is_file() else p.rmdir()
    (FEED / "t").mkdir(parents=True)
    for name, cells in tiles.items():
        (FEED / "t" / f"{name}.json").write_text(json.dumps(cells, separators=(",", ":")), encoding="utf-8")
    (FEED / "national.json").write_text(json.dumps(national, separators=(",", ":")), encoding="utf-8")
    sig = hashlib.sha256(json.dumps({k: v for k, v in national.items() if k != "as_of"}, sort_keys=True).encode()
                         + json.dumps(tiles, sort_keys=True).encode()).hexdigest()[:12]
    (STATE).mkdir(exist_ok=True)
    (STATE / "last.json").write_text(json.dumps({"as_of": national["as_of"], "sig": sig, "tiles": len(tiles),
                                                  "risk": len(risk), "dropped": dropped}, indent=1), encoding="utf-8")
    print(f"tiles {len(tiles)}  risk cities {len(risk)}  hot {[h['n'] for h in hot[:3]]}  dropped {dropped}")
    print("BUILD=1", flush=True)


if __name__ == "__main__":
    softfail.run(build, keep=[STATE], marker=STATE / "source_down.json")
