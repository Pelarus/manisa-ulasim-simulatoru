import bisect
import math

from . import geo

HOURLY_PROFILE = {
    6: 0.04,
    7: 0.11,
    8: 0.10,
    9: 0.06,
    10: 0.05,
    11: 0.05,
    12: 0.055,
    13: 0.055,
    14: 0.05,
    15: 0.055,
    16: 0.07,
    17: 0.10,
    18: 0.085,
    19: 0.055,
    20: 0.035,
    21: 0.025,
    22: 0.015,
    23: 0.01,
}


def _regime(hour):
    if 6 <= hour < 10:
        return 0
    if 16 <= hour < 20:
        return 1
    return 2


def _att_mod(stop):
    tags = stop.get("tags") or []
    w = float(stop.get("weight_att", 1.0))
    if "sanayi" in tags:
        return w * 1.5
    if "universite" in tags:
        return w * 1.3
    return w


def generate(stops, served_stop_ids, params, rng, routable=None):
    daily = int(round(float(params.get("daily_trips", 40000)) * float(params.get("demand_scale", 1.0))))
    walk_radius = float(params.get("walk_radius_m", 400))
    stop_ids = list(stops.keys())
    n = len(stop_ids)
    total_p = float(sum(HOURLY_PROFILE.values()))
    hours = []
    acc = 0.0
    for h in range(6, 24):
        acc += HOURLY_PROFILE[h] / total_p
        hours.append((h, acc))

    grid = geo.SpatialGrid()
    for sid in stop_ids:
        s = stops[sid]
        grid.add(s["lat"], s["lon"], sid)

    served = set(served_stop_ids)

    latent = float(params.get("latent_factor", 0.15))
    cover = {}
    for sid in stop_ids:
        s = stops[sid]
        hit = sid in served or grid.nearest(s["lat"], s["lon"], walk_radius, served)[0] is not None
        cover[sid] = 1.0 if hit else latent
    atts = {sid: _att_mod(stops[sid]) * cover[sid] for sid in stop_ids}
    gens = {sid: float(stops[sid].get("weight_gen", 1.0)) * cover[sid] for sid in stop_ids}

    def origin_w(regime, sid):
        if regime == 0:
            return gens[sid]
        if regime == 1:
            return atts[sid]
        return (gens[sid] + atts[sid]) / 2.0

    def dest_w(regime, sid):
        if regime == 0:
            return atts[sid]
        if regime == 1:
            return gens[sid]
        return (gens[sid] + atts[sid]) / 2.0

    origin_cum = {}
    for regime in (0, 1, 2):
        cum = []
        s = 0.0
        for sid in stop_ids:
            s += origin_w(regime, sid)
            cum.append(s)
        origin_cum[regime] = (cum, s)

    dest_cum_cache = {}
    coord = {sid: (stops[sid]["lat"], stops[sid]["lon"]) for sid in stop_ids}

    def dest_cum(origin, regime):
        key = (origin, regime)
        cached = dest_cum_cache.get(key)
        if cached is not None:
            return cached
        lat0, lon0 = coord[origin]
        weights = []
        cum = []
        s = 0.0
        for sid in stop_ids:
            lat1, lon1 = coord[sid]
            d = geo.haversine(lat0, lon0, lat1, lon1)
            if d < 600.0:
                weights.append(0.0)
                cum.append(s)
                continue
            w = dest_w(regime, sid) * math.exp(-(d / 1000.0) / 3.5)
            weights.append(w)
            s += w
            cum.append(s)
        if s <= 0.0:
            s = 1.0
            for i, wid in enumerate(stop_ids):
                weights[i] = 1.0
                s += 1.0
                cum[i] = s
        result = (cum, s)
        dest_cum_cache[key] = result
        return result

    trips = []
    unserved = {}
    retries = int(params.get("dest_retries", 4))
    near_cache = {}

    def nearest_served(sid):
        if sid in near_cache:
            return near_cache[sid]
        st = stops[sid]
        v = grid.nearest(st["lat"], st["lon"], walk_radius, served)[0]
        near_cache[sid] = v
        return v

    for _ in range(daily):
        r = rng.random()
        hour = 6
        for h, a in hours:
            if r <= a:
                hour = h
                break
        if hour == 23:
            minute = int(rng.uniform(1380, 1410))
        else:
            minute = int(rng.uniform(hour * 60, (hour + 1) * 60))
        regime = _regime(hour)
        cum, tot = origin_cum[regime]
        o = stop_ids[bisect.bisect_left(cum, rng.random() * tot)]
        cum_d, tot_d = dest_cum(o, regime)
        mo = nearest_served(o)
        if mo is None:
            unserved[o] = unserved.get(o, 0) + 1
            continue
        md = None
        for attempt in range(retries + 1):
            d = stop_ids[bisect.bisect_left(cum_d, rng.random() * tot_d)]
            cand = nearest_served(d)
            if cand is None or cand == mo:
                md = cand
                if attempt < retries and cand is None and rng.random() > latent:
                    continue
                break
            if routable is None or routable(mo, cand):
                md = cand
                break
            md = cand
            if rng.random() <= latent:
                break
        if md is None:
            unserved[o] = unserved.get(o, 0) + 1
            continue
        if mo == md:
            continue
        trips.append((minute, mo, md))

    trips.sort(key=lambda x: x[0])
    return trips, unserved
