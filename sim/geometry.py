"""Ordered projections onto source polylines; repeated stop visits remain distinct."""
import math
from functools import lru_cache
from .geo import haversine


@lru_cache(maxsize=1024)
def _match(coords, shape, tolerance, detour):
    fallback = tuple(haversine(*a, *b) * detour for a, b in zip(coords, coords[1:]))
    if len(shape) < 2:
        return {"distances_m": fallback, "method": "fallback", "reason": "Yol geometrisi yok", "max_offset_m": None}
    scale = math.cos(math.radians(coords[0][0]))
    xy = [(p[1] * 111195 * scale, p[0] * 111195) for p in shape]
    cumulative = [0.0]
    for a, b in zip(shape, shape[1:]):
        cumulative.append(cumulative[-1] + haversine(*a, *b))
    layers = []
    for lat, lon in coords:
        px, py = lon * 111195 * scale, lat * 111195
        candidates = []
        for j, ((ax, ay), (bx, by)) in enumerate(zip(xy, xy[1:])):
            dx, dy = bx-ax, by-ay
            length2 = dx*dx + dy*dy
            if length2 == 0:
                continue
            u = max(0, min(1, ((px-ax)*dx + (py-ay)*dy) / length2))
            offset = math.hypot(px-ax-u*dx, py-ay-u*dy)
            if offset <= tolerance:
                candidates.append((cumulative[j] + u*(cumulative[j+1]-cumulative[j]), offset))
        candidates = sorted(set(candidates))
        if not candidates:
            return {"distances_m": fallback, "method": "fallback", "reason": "Durak çizgiden eşleme toleransı dışında", "max_offset_m": None}
        layers.append(candidates)
    costs = [offset*offset for _, offset in layers[0]]
    parents = []
    for i in range(1, len(layers)):
        previous, current = layers[i-1], layers[i]
        # Require progress, including nonadjacent repeated visits to the same stop.
        direct = haversine(*coords[i-1], *coords[i])
        minimum = min(20, direct * .25)
        if coords[i] in coords[:i]:
            minimum = max(minimum, 1)
        cursor, best, best_idx = 0, math.inf, -1
        new_costs, parent = [], []
        for pos, offset in current:
            while cursor < len(previous) and previous[cursor][0] <= pos - minimum + 1e-7:
                cost = costs[cursor] - previous[cursor][0] * .001
                if cost < best:
                    best, best_idx = cost, cursor
                cursor += 1
            new_costs.append(best + offset*offset + pos*.001)
            parent.append(best_idx)
        parents.append(parent)
        costs = new_costs
    k = min(range(len(costs)), key=costs.__getitem__)
    if not math.isfinite(costs[k]):
        return {"distances_m": fallback, "method": "fallback", "reason": "Durak sırası çizgi üzerinde ilerlemiyor", "max_offset_m": None}
    matched = [layers[-1][k]]
    for i in range(len(layers)-2, -1, -1):
        k = parents[i][k]
        matched.append(layers[i][k])
    matched.reverse()
    distances = tuple(b[0]-a[0] for a, b in zip(matched, matched[1:]))
    return {"distances_m": distances, "positions_m": [p for p, _ in matched], "method": "source_geometry",
            "reason": "Sıralı durakların yol çizgisine izdüşümü", "max_offset_m": round(max(o for _, o in matched), 1)}


def direction_metrics(line, direction, stops, params=None):
    params = params or {}
    coords = tuple((stops[s]["lat"], stops[s]["lon"]) for s in line.get("directions", {}).get(direction, []))
    if len(coords) < 2:
        return {"distances_m": (), "method": "unavailable", "reason": "İki duraktan az", "max_offset_m": None}
    shape = tuple(tuple(p[:2]) for p in (line.get("geometry") or {}).get(direction, []))
    return _match(coords, shape, float(params.get("geometry_tolerance_m", 150)), float(params.get("fallback_detour", 1.35)))
