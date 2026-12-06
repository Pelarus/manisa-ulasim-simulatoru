"""Scenario demand; geographic/land-use proxies are not observed ridership."""
import bisect
import math
from . import geo, model


def choose(items, weights, rng):
    total = sum(weights)
    if total <= 0:
        return None
    value = rng.random() * total
    cumulative = 0
    for item, weight in zip(items, weights):
        cumulative += weight
        if value < cumulative:
            return item
    return items[-1]


def generate(stops, served_stop_ids, params, rng, routable=None):
    settings = params.get("demand_model") or model.config()["demand_model"]
    contexts = model.context()["stops"]
    daily = int(round(float(params.get("daily_trips", 40000)) * float(params.get("effective_demand_scale", params.get("demand_scale", 1)))))
    stop_ids = sorted(stops)
    if not stop_ids:
        return [], {}
    centers = settings["district_centers"]
    districts, gens, atts = {}, {}, {}
    population_count = 0
    calendar = params.get("day_type", "weekday") + "_" + params.get("season", "school")
    education_factor = (settings["school_holiday_factor"] if params.get("season") == "holiday" else 1) * (settings["school_weekend_factor"] if params.get("day_type") == "weekend" else 1)
    for sid in stop_ids:
        stop = stops[sid]
        override = settings.get("stop_overrides", {}).get(sid, {})
        ctx = {**contexts.get(sid, {}), **override}
        districts[sid] = ctx.get("district") or min(centers, key=lambda k: geo.haversine(stop["lat"], stop["lon"], *centers[k]))
        features = ctx.get("features", {})
        population = ctx.get("population")
        population_count += population is not None
        population_weight = population / settings["population_per_weight"] if population is not None else settings["missing_population_weight"]
        housing = features.get("housing", 0) * settings["feature_weights"]["housing"]
        attraction = 0
        for category, weight in settings["feature_weights"].items():
            if category == "housing":
                continue
            attraction += features.get(category, 0) * weight * (education_factor if category in ("school", "university") else 1)
        gens[sid] = max(.001, population_weight + housing)
        atts[sid] = max(.001, settings["missing_feature_weight"] + attraction + housing*.2)
    scope = settings.get("scope_districts")
    if scope:
        # Study area: trips start and end only at stops whose district is in scope.
        stop_ids = [sid for sid in stop_ids if districts[sid] in scope]
    groups = {"center": [s for s in stop_ids if districts[s] == "merkez"],
              "district": [s for s in stop_ids if districts[s] != "merkez"], "interdistrict": stop_ids}
    markets = list(settings["market_shares"])
    shares = [settings["market_shares"][m] if groups[m] else 0 for m in markets]
    origin_cdf, dest_cdf, distance_cache = {}, {}, {}
    def cdf(ids, weights):
        cumulative, total = [], 0
        for w in weights:
            total += w
            cumulative.append(total)
        return ids, cumulative, total
    def sample(distribution):
        ids, cumulative, total = distribution
        if not ids or total <= 0:
            return None
        return ids[min(len(ids)-1, bisect.bisect_right(cumulative, rng.random()*total))]
    def weight(sid, regime, origin):
        if regime == 2:
            return (gens[sid] + atts[sid])/2
        return gens[sid] if ((regime == 0) == origin) else atts[sid]
    served = set(served_stop_ids)
    grid = geo.SpatialGrid()
    for sid in sorted(served):
        grid.add(stops[sid]["lat"], stops[sid]["lon"], sid)
    nearest = {}
    def mapped(sid):
        if sid in served:
            return sid
        if sid not in nearest:
            s = stops[sid]
            nearest[sid] = grid.nearest(s["lat"], s["lon"], params.get("walk_radius_m", 400))[0]
        return nearest[sid]
    trips, unserved = [], {}
    market_counts = {m: 0 for m in markets}
    market_dist = cdf(markets, shares)
    hours = tuple(range(6, 24))
    hour_dists = {m: cdf(hours, settings["hourly_profiles"][m][calendar]) for m in markets}
    stop_coords = [(sid, stops[sid]["lat"], stops[sid]["lon"]) for sid in stop_ids]
    stop_coord_map = {sid: (lat, lon) for sid, lat, lon in stop_coords}
    for _ in range(daily):
        market = sample(market_dist)
        if market is None:
            break
        market_counts[market] += 1
        hour = sample(hour_dists[market])
        minute = rng.randrange(hour*60, min((hour+1)*60, 1410))
        regime = 0 if hour < 10 else 1 if 16 <= hour < 20 else 2
        key = (market, regime)
        if key not in origin_cdf:
            ids = groups[market]
            origin_cdf[key] = cdf(ids, [weight(s, regime, True) for s in ids])
        origin = sample(origin_cdf[key])
        mo = mapped(origin)
        if mo is None:
            unserved[origin] = unserved.get(origin, 0)+1
            continue
        if origin not in distance_cache:
            olat, olon = stop_coord_map[origin]
            distance_cache[origin] = [(sid, geo.haversine(olat, olon, slat, slon)/1000) for sid, slat, slon in stop_coords if sid != origin]
        key = (market, regime, origin)
        if key not in dest_cdf:
            decay = settings["distance_decay_km"][market]
            candidates = [(sid, distance) for sid, distance in distance_cache[origin]
                          if distance >= .3 and ((districts[sid] != districts[origin]) if market == "interdistrict" else (districts[sid] == districts[origin]))]
            dest_cdf[key] = cdf([sid for sid, _ in candidates], [weight(sid, regime, False)*math.exp(-distance/decay) for sid, distance in candidates])
        destination = sample(dest_cdf[key])
        md = mapped(destination) if destination else None
        if md is None or mo == md:
            unserved[origin] = unserved.get(origin, 0)+1
        else:
            # Do not redraw impossible trips: that would conceal unmet demand.
            trips.append((minute, mo, md))
    trips.sort(key=lambda trip: trip[0])
    params["demand_summary"] = {"generated_by_market": market_counts, "calendar": calendar,
        "population_available_stops": population_count, "population_missing_stops": len(stops)-population_count,
        "district_method": settings["district_method"], "scope_districts": scope or "all",
        "scope_stops": len(stop_ids), "status": "scenario_assumption"}
    return trips, unserved
