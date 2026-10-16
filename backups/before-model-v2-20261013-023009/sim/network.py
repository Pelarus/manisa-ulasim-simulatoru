import json
import math

from . import geo

PERIODS = [
    {"key": "p0", "label": "Sabah erken", "start": "06:00", "end": "07:00"},
    {"key": "p1", "label": "Sabah zirve", "start": "07:00", "end": "09:30"},
    {"key": "p2", "label": "Gün içi", "start": "09:30", "end": "16:00"},
    {"key": "p3", "label": "Akşam zirve", "start": "16:00", "end": "19:30"},
    {"key": "p4", "label": "Gece", "start": "19:30", "end": "23:30"},
]

PERIOD_START_MIN = [360, 420, 570, 960, 1170]
PERIOD_END_MIN = [420, 570, 960, 1170, 1410]
PERIOD_HOURS = [(e - s) / 60.0 for s, e in zip(PERIOD_START_MIN, PERIOD_END_MIN)]
SERVICE_START = 360
SERVICE_END = 1410


def minute_of(hhmm):
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def hhmm_of(minute):
    return "{:02d}:{:02d}".format(int(minute) // 60, int(minute) % 60)


def period_index(minute):
    if minute < 420:
        return 0
    if minute < 570:
        return 1
    if minute < 960:
        return 2
    if minute < 1170:
        return 3
    return 4


def speed_kph(minute):
    if minute < 360 or minute >= 1170:
        return 26
    if minute < 420:
        return 24
    if minute < 570:
        return 16
    if minute < 960:
        return 20
    return 15


def travel_time_min(distance_m, minute):
    return distance_m * 1.35 / (speed_kph(minute) * 1000.0 / 60.0)


def load_stops(path):
    return json.load(open(path, encoding="utf-8"))


def load_lines(path):
    return json.load(open(path, encoding="utf-8"))


def _direction_run_min(ids, stops, m0):
    total = 0.0
    prev = stops[ids[0]]
    for sid in ids[1:]:
        cur = stops[sid]
        total += travel_time_min(
            geo.haversine(prev["lat"], prev["lon"], cur["lat"], cur["lon"]), m0
        )
        prev = cur
    return total


def cycle_time(line, stops, period_idx):
    m0 = PERIOD_START_MIN[period_idx]
    directions = line.get("directions") or {}
    g = directions.get("G") or []
    d = directions.get("D") or []
    if len(g) < 2:
        return 0.0
    rg = _direction_run_min(g, stops, m0)
    if d:
        rd = _direction_run_min(d, stops, m0)
    else:
        a = stops[g[-1]]
        b = stops[g[0]]
        rd = travel_time_min(geo.haversine(a["lat"], a["lon"], b["lat"], b["lon"]), m0)
    return rg + rd + 2.0 * line.get("layover_min", 5) + 0.4 * (len(g) + len(d))


def line_length_km(line, stops):
    out = {}
    directions = line.get("directions") or {}
    for di in ("G", "D"):
        ids = directions.get(di) or []
        total = 0.0
        for a, b in zip(ids, ids[1:]):
            total += geo.haversine(
                stops[a]["lat"], stops[a]["lon"], stops[b]["lat"], stops[b]["lon"]
            )
        out[di] = round(total / 1000.0, 2)
    return out


class RoutingIndex:
    def __init__(self, lines, stops, transfer_radius_m=400.0):
        self.stops = stops
        self.routes = []
        self.served = set()
        m0 = PERIOD_START_MIN[2]
        for line in lines:
            if not line.get("active", True):
                continue
            directions = line.get("directions") or {}
            g = directions.get("G") or []
            if len(g) < 2:
                continue
            for di in ("G", "D"):
                ids = directions.get(di) or []
                if len(ids) < 2:
                    continue
                pos = {}
                for i, sid in enumerate(ids):
                    pos.setdefault(sid, []).append(i)
                cum = [0.0]
                prev = stops[ids[0]]
                for sid in ids[1:]:
                    cur = stops[sid]
                    cum.append(
                        cum[-1]
                        + travel_time_min(
                            geo.haversine(
                                prev["lat"], prev["lon"], cur["lat"], cur["lon"]
                            ),
                            m0,
                        )
                    )
                    prev = cur
                self.routes.append(
                    {
                        "key": (line["id"], di),
                        "line": line,
                        "ids": ids,
                        "pos": pos,
                        "cum": cum,
                    }
                )
                self.served.update(ids)
        self._by_stop = {}
        for ri, r in enumerate(self.routes):
            for sid in set(r["ids"]):
                self._by_stop.setdefault(sid, []).append(ri)
        self._names = {}
        for sid, s in stops.items():
            self._names.setdefault(s["name"], []).append(sid)
        grid = geo.SpatialGrid()
        for r in self.routes:
            for sid in r["ids"]:
                grid.add(stops[sid]["lat"], stops[sid]["lon"], sid)
        self._near = {}
        for r in self.routes:
            for sid in r["ids"]:
                if sid in self._near:
                    continue
                s = stops[sid]
                self._near[sid] = [
                    (v, dist)
                    for v, dist in grid.within_radius(
                        s["lat"], s["lon"], float(transfer_radius_m)
                    )
                    if v != sid
                ]
        self._reach = {}
        self._dcache = {}
        self._icache = {}

    def direct_keys(self, o, d):
        if (o, d) in self._dcache:
            return self._dcache[(o, d)]
        res = []
        for r in self.routes:
            po = r["pos"].get(o)
            pd = r["pos"].get(d)
            if po is None or pd is None:
                continue
            fo = po[0]
            if any(i > fo for i in pd):
                res.append(r["key"])
        self._dcache[(o, d)] = res
        return res

    def _ivt(self, r, o, d):
        fo = r["pos"][o][0]
        for i in r["pos"][d]:
            if i > fo:
                return r["cum"][i] - r["cum"][fo]
        return None

    def _siblings(self, sid):
        out = {sid: 0.0}
        for s in self._names.get(self.stops[sid]["name"], []):
            if s in self._by_stop:
                out.setdefault(s, 0.0)
        for s, dist in self._near.get(sid, []):
            if s not in out or dist < out[s]:
                out[s] = dist
        return out

    def _reach_to(self, d):
        cached = self._reach.get(d)
        if cached is not None:
            return cached
        reach = {}
        for ri in self._by_stop.get(d, []):
            r = self.routes[ri]
            last_d = r["pos"][d][-1]
            for i in range(last_d):
                t = r["ids"][i]
                if t == d:
                    continue
                ivt = self._ivt(r, t, d)
                if ivt is None:
                    continue
                cur = reach.get(t)
                if cur is None or ivt < cur[0]:
                    reach[t] = (ivt, r["key"])
        self._reach[d] = reach
        return reach

    def _best_transfer(self, o, d):
        reach = self._reach_to(d)
        if not reach:
            return None
        best = None
        for r1i in self._by_stop[o]:
            r1 = self.routes[r1i]
            fo = r1["pos"][o][0]
            for i in range(fo + 1, len(r1["ids"])):
                t = r1["ids"][i]
                c1 = r1["cum"][i] - r1["cum"][fo]
                for t2, walk in self._siblings(t).items():
                    hit = reach.get(t2)
                    if hit is None or hit[1] == r1["key"]:
                        continue
                    tot = c1 + hit[0] + 5.0 + walk / 80.0
                    if best is None or tot < best[0]:
                        best = (tot, (r1["key"], t), (hit[1], t2))
        if best is None:
            return None
        _, (k1, t1), (k2, t2) = best
        return [(o, t1, frozenset([k1])), (t2, d, frozenset([k2]))]

    def itinerary(self, o, d):
        if (o, d) in self._icache:
            return self._icache[(o, d)]
        res = None
        if o in self._by_stop and d in self._by_stop:
            dks = self.direct_keys(o, d)
            if dks:
                best = None
                best_ivt = None
                for r in self.routes:
                    if r["key"] not in dks:
                        continue
                    ivt = self._ivt(r, o, d)
                    if ivt is not None and (best is None or ivt < best_ivt):
                        best = r["key"]
                        best_ivt = ivt
                res = [(o, d, frozenset([best]))]
            else:
                res = self._best_transfer(o, d)
        self._icache[(o, d)] = res
        return res
