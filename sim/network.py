import json

from . import geo, geometry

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


def speed_kph(minute, params=None):
    params = params or {}
    speeds = params.get("speeds_kph", [24, 16, 20, 15, 26])
    return float(speeds[period_index(minute)]) * float(params.get("speed_factor", 1))


def travel_time_min(distance_m, minute, params=None, road_distance=False):
    params = params or {}
    factor = 1 if road_distance else float(params.get("fallback_detour", 1.35))
    return distance_m * factor / (speed_kph(minute, params) * 1000.0 / 60.0)


def load_stops(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def load_lines(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def timetable_times(line, direction, params=None):
    """Published departure minutes for one direction, or None to fall back to headway stepping.

    A line's "timetable" (scripts/import_schedules.py) is used only while its headways are still
    the ones derived from that timetable and no headway scenario factor is applied, so edits from
    the UI, the optimizer or the headway scenarios keep working through headways."""
    params = params or {}
    table = line.get("timetable")
    if not isinstance(table, dict) or float(params.get("headway_factor", 1)) != 1:
        return None
    if list(line.get("headways") or []) != list(table.get("basis_headways") or []):
        return None
    day = table.get("weekend" if params.get("day_type") == "weekend" else "weekday")
    if not isinstance(day, dict):
        return None
    return sorted(t for t in day.get(direction) or [] if SERVICE_START <= t < SERVICE_END)


def cycle_time(line, stops, period_idx, params=None):
    params = params or {}
    m0 = PERIOD_START_MIN[period_idx]
    directions = [di for di in ("G", "D") if len(line.get("directions", {}).get(di, [])) >= 2]
    if not directions:
        return 0.0
    total = 0
    for i, di in enumerate(directions):
        ids = line["directions"][di]
        metrics = geometry.direction_metrics(line, di, stops, params)
        total += sum(travel_time_min(d, m0, params, True) for d in metrics["distances_m"])
        total += len(ids) * float(params.get("dwell_base_min", .25))
        total += float(line.get("layover_min", 5))
        next_ids = line["directions"][directions[(i+1) % len(directions)]]
        a, b = stops[ids[-1]], stops[next_ids[0]]
        # Empty repositioning only, not a fabricated passenger return route.
        total += travel_time_min(geo.haversine(a["lat"], a["lon"], b["lat"], b["lon"]), m0, params)
    return total


def line_length_km(line, stops, params=None):
    return {di: round(sum(geometry.direction_metrics(line, di, stops, params)["distances_m"]) / 1000, 2)
            for di in ("G", "D")}


class RoutingIndex:
    def __init__(self, lines, stops, transfer_radius_m=400.0, params=None):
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
                for distance in geometry.direction_metrics(line, di, stops, params)["distances_m"]:
                    cum.append(cum[-1] + travel_time_min(distance, m0, params, True))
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
        grid = geo.SpatialGrid()
        for sid in sorted(self.served):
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
        self._sibs = {}
        self._reach = {}
        self._dcache = {}
        self._icache = {}

    def direct_keys(self, o, d):
        if (o, d) in self._dcache:
            return self._dcache[(o, d)]
        res = []
        for ri in self._by_stop.get(o, []):
            r = self.routes[ri]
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
        out = self._sibs.get(sid)
        if out is None:
            out = {sid: 0.0}
            for s, dist in self._near.get(sid, []):
                if s not in out or dist < out[s]:
                    out[s] = dist
            self._sibs[sid] = out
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
            best = None
            best_ivt = None
            for ri in self._by_stop[o]:
                r = self.routes[ri]
                pd = r["pos"].get(d)
                if pd is None:
                    continue
                fo = r["pos"][o][0]
                for i in pd:
                    if i > fo:
                        ivt = r["cum"][i] - r["cum"][fo]
                        if best is None or ivt < best_ivt:
                            best = r["key"]
                            best_ivt = ivt
                        break
            if best is not None:
                res = [(o, d, frozenset([best]))]
            else:
                res = self._best_transfer(o, d)
        self._icache[(o, d)] = res
        return res
