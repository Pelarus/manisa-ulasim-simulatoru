import heapq
import math
import random
import time

from . import demand, geo, network


def simulate(stops, lines, params=None):
    t0 = time.time()
    params = params or {}
    if isinstance(stops, list):
        stops = {s["id"]: s for s in stops}
    seed = int(params.get("seed", 42))
    rng = random.Random(seed)
    max_wait = float(params.get("max_wait_min", 60))
    sample_step = max(1, int(params.get("sample_min", 5)))

    active = [
        l
        for l in lines
        if l.get("active", True)
        and len((l.get("directions") or {}).get("G") or []) >= 2
    ]
    routing = network.RoutingIndex(active, stops, float(params.get("transfer_radius_m", 400)))
    trips, unserved_walk = demand.generate(
        stops, routing.served, params, rng,
        lambda a, b: routing.itinerary(a, b) is not None,
    )

    arrivals = {}
    for sid in stops:
        arrivals[sid] = []
    arr_ptr = {sid: 0 for sid in stops}
    waiting = {sid: [] for sid in stops}

    hourly = {}
    for h in range(6, 24):
        hourly[h] = {
            "wait_sum": 0.0,
            "wait_n": 0,
            "queue_samples": 0.0,
            "queue_n": 0,
            "boardings": 0,
            "arrivals": 0,
        }

    no_route = {}
    trips_total = len(trips) + sum(unserved_walk.values())
    for minute, o, d in trips:
        legs = routing.itinerary(o, d)
        if legs is None:
            no_route[o] = no_route.get(o, 0) + 1
            continue
        p = {
            "legs": [(lb, la, set(keys)) for lb, la, keys in legs],
            "leg_idx": 0,
            "arr": minute,
            "state": "waiting",
            "wait_start": minute,
        }
        arrivals[o].append((minute, p))
        if minute // 60 <= 23:
            hourly[minute // 60]["arrivals"] += 1
    unserved = dict(unserved_walk)
    for k, v in no_route.items():
        unserved[k] = unserved.get(k, 0) + v

    line_recs = {}
    pools = {}
    scheds = {}
    pending = {}
    buses = []

    for line in active:
        lid = line["id"]
        directions = line["directions"]
        g = directions.get("G") or []
        d = directions.get("D") or []
        if len(d) < 2:
            d = []
        fleet = max(1, int(line.get("fleet", 1)))
        capacity = max(1, int(line.get("capacity", 90)))
        layover = float(line.get("layover_min", 5))
        s_start = network.minute_of(line.get("service_start", "06:00"))
        s_end = network.minute_of(line.get("service_end", "23:30"))
        headways = list(line.get("headways") or [15] * 5)
        rec = {
            "id": lid,
            "name": line.get("name", lid),
            "line": line,
            "boardings": 0,
            "alightings": 0,
            "peak_load": 0,
            "load_sum": 0.0,
            "link_trav": 0,
            "bus_km": 0.0,
            "period_boardings": [0] * 5,
            "period_peak_load": [0] * 5,
            "period_links": [{} for _ in range(5)],
            "dep_planned": 0,
            "dep_made": 0,
            "dep_delay": 0.0,
            "dep_n": 0,
            "capacity": capacity,
            "fleet": fleet,
            "layover": layover,
            "cycle_min": [round(network.cycle_time(line, stops, p), 2) for p in range(5)],
        }
        line_recs[lid] = rec
        for di in ("G", "D"):
            ids = directions.get(di) or []
            if len(ids) < 2:
                continue
            sch = []
            t = s_start
            while t < s_end:
                sch.append({"t": t, "made": False, "skipped": False})
                t += int(headways[network.period_index(t)])
            rec["dep_planned"] += len(sch)
            scheds[(lid, di)] = sch
            pending[(lid, di)] = []
        n_g = int(math.ceil(fleet / 2.0))
        for i in range(fleet):
            if not d or i < n_g:
                tid = "G"
            else:
                tid = "D"
            bus = {
                "line": line,
                "line_id": lid,
                "dir": None,
                "rkey": None,
                "ids": [],
                "idx": 0,
                "prev_i": 0,
                "prev_lat": 0.0,
                "prev_lon": 0.0,
                "next_lat": 0.0,
                "next_lon": 0.0,
                "depart_t": 0.0,
                "arrive_t": 0.0,
                "load": 0,
                "onboard": [],
                "idle": True,
                "pool_tid": tid,
                "available_at": float(s_start),
                "uniq": i,
            }
            buses.append(bus)
            pools.setdefault((lid, tid), []).append((float(s_start), i, bus))
    for key in pools:
        heapq.heapify(pools[key])

    seq = 0
    heap = []

    def push(t, kind, obj):
        nonlocal seq
        heapq.heappush(heap, (t, seq, kind, obj))
        seq += 1

    for (lid, di), sch in scheds.items():
        for e in sch:
            push(e["t"], 2, (lid, di, e))

    sample_times = list(range(360, 1411, sample_step))
    for st in sample_times:
        push(st, 3, st)

    stop_recs = {}

    def srec(sid):
        r = stop_recs.get(sid)
        if r is None:
            r = {
                "boardings": 0,
                "alightings": 0,
                "left_behind": 0,
                "abandoned": 0,
                "wait_sum": 0.0,
                "wait_n": 0,
                "max_queue": 0,
                "max_queue_t": 0.0,
                "queue": [],
            }
            stop_recs[sid] = r
        return r

    def refresh(sid, t):
        nonlocal abandoned_total
        arr = arrivals[sid]
        ptr = arr_ptr[sid]
        while ptr < len(arr) and arr[ptr][0] <= t:
            p = arr[ptr][1]
            p["wait_start"] = p["arr"]
            waiting[sid].append(p)
            ptr += 1
        arr_ptr[sid] = ptr
        wl = waiting[sid]
        if wl and t - wl[0]["wait_start"] > max_wait:
            keep = []
            for p in wl:
                if t - p["wait_start"] > max_wait:
                    p["state"] = "abandoned"
                    srec(sid)["abandoned"] += 1
                    abandoned_total += 1
                else:
                    keep.append(p)
            waiting[sid] = keep
        return len(waiting[sid])

    def note_queue(sid, t):
        q = refresh(sid, t)
        r = srec(sid)
        if q > r["max_queue"]:
            r["max_queue"] = q
            r["max_queue_t"] = t
        return q

    all_waits = []
    abandoned_total = 0
    served_total = 0
    transfers_total = 0
    left_behind_total = 0

    def record_wait(w, t):
        all_waits.append(w)
        hour = int(t // 60)
        if hour <= 23:
            h = hourly[hour]
            h["wait_sum"] += w
            h["wait_n"] += 1

    def finish_run(bus, t):
        rec = line_recs[bus["line_id"]]
        line = rec["line"]
        directions = line["directions"]
        g = directions.get("G") or []
        d = directions.get("D") or []
        if len(d) < 2:
            d = []
        if d and bus["dir"] == "G":
            a = stops[g[-1]]
            b = stops[d[0]]
            tid = "D"
        else:
            a = stops[d[-1]] if d else stops[g[-1]]
            b = stops[g[0]]
            tid = "G"
        dead = (
            network.travel_time_min(
                geo.haversine(a["lat"], a["lon"], b["lat"], b["lon"]), t
            )
            * (1.0 + rng.uniform(-0.1, 0.1))
        )
        avail = t + rec["layover"] + dead
        bus["idle"] = True
        bus["pool_tid"] = tid
        bus["available_at"] = avail
        bus["load"] = 0
        bus["onboard"] = []
        push(avail, 1, bus)

    def dispatch(bus, di, entry, t, delay):
        rec = line_recs[bus["line_id"]]
        ids = list(rec["line"]["directions"][di])
        entry["made"] = True
        rec["dep_made"] += 1
        rec["dep_delay"] += delay
        rec["dep_n"] += 1
        bus["idle"] = False
        bus["dir"] = di
        bus["rkey"] = (bus["line_id"], di)
        bus["ids"] = ids
        bus["idx"] = 0
        bus["prev_i"] = 0
        bus["load"] = 0
        bus["onboard"] = []
        first = stops[ids[0]]
        bus["depart_t"] = t
        bus["arrive_t"] = t
        bus["prev_lat"] = first["lat"]
        bus["prev_lon"] = first["lon"]
        bus["next_lat"] = first["lat"]
        bus["next_lon"] = first["lon"]
        push(t, 0, bus)

    def bus_arrive(bus, t):
        nonlocal abandoned_total, served_total, transfers_total, left_behind_total
        rec = line_recs[bus["line_id"]]
        sid = bus["ids"][bus["idx"]]
        sr = srec(sid)
        note_queue(sid, t)
        alights = 0
        new_onboard = []
        for p in bus["onboard"]:
            leg = p["legs"][p["leg_idx"]]
            if leg[1] == sid:
                sr["alightings"] += 1
                rec["alightings"] += 1
                alights += 1
                if p["leg_idx"] + 1 < len(p["legs"]):
                    p["leg_idx"] += 1
                    p["wait_start"] = t
                    p["arr"] = t
                    nxt = p["legs"][p["leg_idx"]][0]
                    waiting[nxt].append(p)
                    transfers_total += 1
                    note_queue(nxt, t)
                else:
                    p["state"] = "done"
                    served_total += 1
            else:
                new_onboard.append(p)
        bus["onboard"] = new_onboard
        board = 0
        left = 0
        keep = []
        capacity = rec["capacity"]
        rkey = bus["rkey"]
        for p in waiting[sid]:
            if t - p["wait_start"] > max_wait:
                p["state"] = "abandoned"
                sr["abandoned"] += 1
                abandoned_total = abandoned_total + 1
                continue
            leg = p["legs"][p["leg_idx"]]
            if rkey in leg[2]:
                if bus["load"] < capacity:
                    bus["load"] += 1
                    board += 1
                    w = t - p["wait_start"]
                    p["state"] = "onboard"
                    bus["onboard"].append(p)
                    sr["wait_sum"] += w
                    sr["wait_n"] += 1
                    record_wait(w, t)
                    hour = int(t // 60)
                    if hour <= 23:
                        hourly[hour]["boardings"] += 1
                else:
                    left += 1
                    sr["left_behind"] += 1
                    keep.append(p)
            else:
                keep.append(p)
        waiting[sid] = keep
        left_behind_total = left_behind_total + left
        note_queue(sid, t)
        dwell = 0.25 + (board + alights) * 2.0 / 60.0
        period = network.period_index(t)
        rec["period_boardings"][period] += board
        rec["boardings"] += board
        sr["boardings"] += board
        load = bus["load"]
        if load > rec["peak_load"]:
            rec["peak_load"] = load
        if load > rec["period_peak_load"][period]:
            rec["period_peak_load"][period] = load
        bus["prev_i"] = bus["idx"]
        bus["idx"] += 1
        if bus["idx"] < len(bus["ids"]):
            cur = stops[sid]
            nxt_id = bus["ids"][bus["idx"]]
            nxts = stops[nxt_id]
            depart_t = t + dwell
            ed = geo.haversine(cur["lat"], cur["lon"], nxts["lat"], nxts["lon"])
            ed_t = network.travel_time_min(ed, depart_t) * (1.0 + rng.uniform(-0.1, 0.1))
            bus["depart_t"] = depart_t
            bus["arrive_t"] = depart_t + ed_t
            bus["prev_lat"] = cur["lat"]
            bus["prev_lon"] = cur["lon"]
            bus["next_lat"] = nxts["lat"]
            bus["next_lon"] = nxts["lon"]
            rec["period_links"][period][(bus["dir"], bus["prev_i"])] = (
                rec["period_links"][period].get((bus["dir"], bus["prev_i"]), 0.0) + load
            )
            rec["load_sum"] += load / capacity
            rec["link_trav"] += 1
            rec["bus_km"] += ed / 1000.0
            push(bus["arrive_t"], 0, bus)
        else:
            finish_run(bus, t)

    def dep_event(t, lid, di, entry):
        if entry["made"] or entry["skipped"]:
            return
        pool = pools.get((lid, di))
        if pool is None:
            pool = []
            pools[(lid, di)] = pool
        bus = None
        if pool:
            pr = heapq.heappop(pool)
            if pr[0] <= t:
                bus = pr[2]
            else:
                heapq.heappush(pool, pr)
        if bus is not None:
            dispatch(bus, di, entry, t, 0.0)
        else:
            pending[(lid, di)].append(entry)

    def bus_free(bus, t):
        lid = bus["line_id"]
        tid = bus["pool_tid"]
        pend = pending.get((lid, tid))
        if pend:
            entry = pend.pop(0)
            for e in list(pend):
                e["skipped"] = True
            pending[(lid, tid)] = [e for e in pend if not e["skipped"]]
            for e in scheds[(lid, tid)]:
                if not e["made"] and not e["skipped"] and entry["t"] < e["t"] <= t:
                    e["skipped"] = True
            dispatch(bus, tid, entry, t, t - entry["t"])
            return
        pools.setdefault((lid, tid), [])
        heapq.heappush(pools[(lid, tid)], (t, bus["uniq"], bus))

    buses_snapshot = []

    def sample_event(t):
        snap = []
        for b in buses:
            if b["idle"]:
                continue
            if True:
                span = b["arrive_t"] - b["depart_t"]
                frac = (t - b["depart_t"]) / span if span > 0 else 0.0
                frac = max(0.0, min(1.0, frac))
                snap.append(
                    {
                        "line": b["line_id"],
                        "lat": round(b["prev_lat"] + (b["next_lat"] - b["prev_lat"]) * frac, 6),
                        "lon": round(b["prev_lon"] + (b["next_lon"] - b["prev_lon"]) * frac, 6),
                        "load": b["load"],
                    }
                )
        buses_snapshot.append(snap)
        qsum = 0
        hour = int(math.floor(t / 60.0))
        for sid in routing.served:
            q = refresh(sid, t)
            sr = srec(sid)
            sr["queue"].append(q)
            qsum += q
            if q > sr["max_queue"]:
                sr["max_queue"] = q
                sr["max_queue_t"] = t
        if hour <= 23:
            h = hourly[hour]
            h["queue_samples"] += qsum
            h["queue_n"] += 1

    while heap and heap[0][0] <= 1500.0:
        t, _, kind, obj = heapq.heappop(heap)
        if kind == 0:
            bus_arrive(obj, t)
        elif kind == 1:
            bus_free(obj, t)
        elif kind == 2:
            dep_event(t, obj[0], obj[1], obj[2])
        else:
            sample_event(t)

    for sid in stops:
        arr = arrivals[sid]
        while arr_ptr[sid] < len(arr):
            p = arr[arr_ptr[sid]][1]
            arr_ptr[sid] += 1
            waiting[sid].append(p)
        for p in waiting[sid]:
            if p["state"] == "waiting":
                p["state"] = "abandoned"
                sr = srec(sid)
                sr["abandoned"] += 1
                abandoned_total += 1

    for b in buses:
        served_total += len(b["onboard"])

    n_waits = len(all_waits)
    avg_wait = round(sum(all_waits) / n_waits, 2) if n_waits else 0.0
    if n_waits:
        sorted_waits = sorted(all_waits)
        p90_wait = round(sorted_waits[int(0.9 * (n_waits - 1))], 2)
    else:
        p90_wait = 0.0

    total_bus_km = round(sum(rec["bus_km"] for rec in line_recs.values()), 2)
    total_load_sum = sum(rec["load_sum"] for rec in line_recs.values())
    total_link_trav = sum(rec["link_trav"] for rec in line_recs.values())
    total_abandoned = abandoned_total
    total_transfers = transfers_total
    total_left = left_behind_total

    best_q = 0
    best_sid = None
    best_t = 0.0
    for sid, sr in stop_recs.items():
        if sr["max_queue"] > best_q:
            best_q = sr["max_queue"]
            best_sid = sid
            best_t = sr["max_queue_t"]

    kpi = {
        "trips_total": trips_total,
        "trips_served": served_total,
        "trips_unserved": trips_total - served_total - total_abandoned,
        "trips_abandoned": total_abandoned,
        "avg_wait_min": avg_wait,
        "p90_wait_min": p90_wait,
        "max_queue": best_q,
        "max_queue_stop": best_sid,
        "max_queue_time": network.hhmm_of(best_t),
        "left_behind": total_left,
        "transfers": total_transfers,
        "bus_km": total_bus_km,
        "avg_load_factor": round(total_load_sum / max(1, total_link_trav), 2),
        "fleet_total": sum(rec["fleet"] for rec in line_recs.values()),
        "departures_planned": sum(rec["dep_planned"] for rec in line_recs.values()),
        "departures_made": sum(rec["dep_made"] for rec in line_recs.values()),
        "avg_dispatch_delay_min": round(
            sum(rec["dep_delay"] for rec in line_recs.values())
            / max(1, sum(rec["dep_n"] for rec in line_recs.values())),
            2,
        ),
        "total_wait_hours": round(
            sum(all_waits) / 60.0 + total_abandoned * max_wait / 60.0, 2
        ),
    }

    lines_out = []
    for lid, rec in line_recs.items():
        pmf = []
        for p in range(5):
            flow = rec["period_links"][p]
            if flow:
                pmf.append(round(max(flow.values()) / network.PERIOD_HOURS[p], 2))
            else:
                pmf.append(0.0)
        lines_out.append(
            {
                "id": lid,
                "name": rec["name"],
                "boardings": rec["boardings"],
                "peak_load": rec["peak_load"],
                "avg_load_factor": round(rec["load_sum"] / max(1, rec["link_trav"]), 2),
                "departures_planned": rec["dep_planned"],
                "departures_made": rec["dep_made"],
                "avg_dispatch_delay_min": round(rec["dep_delay"] / max(1, rec["dep_n"]), 2),
                "cycle_min": rec["cycle_min"],
                "fleet": rec["fleet"],
                "min_feasible_headway": [
                    round(c / rec["fleet"], 2) for c in rec["cycle_min"]
                ],
                "period_boardings": rec["period_boardings"],
                "period_peak_load": rec["period_peak_load"],
                "period_max_link_flow": pmf,
            }
        )

    stops_out = {}
    for sid, sr in stop_recs.items():
        if (
            sr["boardings"] + sr["alightings"] + sr["left_behind"] + sr["abandoned"] > 0
            or sr["max_queue"] > 0
        ):
            stops_out[sid] = {
                "avg_wait_min": round(sr["wait_sum"] / max(1, sr["wait_n"]), 2),
                "max_queue": sr["max_queue"],
                "boardings": sr["boardings"],
                "alightings": sr["alightings"],
                "left_behind": sr["left_behind"],
                "queue": sr["queue"],
            }

    unserved_out = [
        {"stop_id": k, "count": v}
        for k, v in sorted(unserved.items(), key=lambda kv: (-kv[1], kv[0]))
    ]

    hourly_out = []
    for h in range(6, 24):
        rec = hourly[h]
        hourly_out.append(
            {
                "hour": h,
                "avg_wait_min": round(rec["wait_sum"] / max(1, rec["wait_n"]), 2),
                "waiting_avg": round(rec["queue_samples"] / max(1, rec["queue_n"]), 2),
                "boardings": rec["boardings"],
                "arrivals": rec["arrivals"],
            }
        )

    result = {
        "kpi": kpi,
        "times": [network.hhmm_of(t) for t in sample_times],
        "hourly": hourly_out,
        "stops": stops_out,
        "lines": lines_out,
        "buses": buses_snapshot,
        "unserved": unserved_out,
        "elapsed_s": round(time.time() - t0, 3),
    }
    return result
