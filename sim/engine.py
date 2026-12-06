import heapq
import math
import random
import time

from . import demand, geo, network, geometry, model


def simulate(stops, lines, params=None, progress=None):
    t0 = time.time()
    params = model.resolved(params)
    if isinstance(stops, list):
        stops = {s["id"]: s for s in stops}
    seed = int(params.get("seed", 42))
    rng = random.Random(seed)
    max_wait = float(params.get("max_wait_min", 60))
    sample_step = max(1, int(params.get("sample_min", 5)))
    def report(message):
        if progress:
            progress(message)
    report("Hat ve güzergâhlar hazırlanıyor")

    active = [
        l
        for l in lines
        if l.get("active", True)
        and len((l.get("directions") or {}).get("G") or []) >= 2
    ]
    routing = network.RoutingIndex(active, stops, float(params.get("transfer_radius_m", 400)), params)
    report("Bölgesel yolcu talebi üretiliyor")
    trips, unserved_walk = demand.generate(
        stops, routing.served, params, rng,
        lambda a, b: routing.itinerary(a, b) is not None,
    )

    arrivals = {}
    for sid in stops:
        arrivals[sid] = []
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
    passengers = []
    for pid, (minute, o, d) in enumerate(trips):
        legs = routing.itinerary(o, d)
        if legs is None:
            no_route[o] = no_route.get(o, 0) + 1
            continue
        p = {
            "id": pid,
            "legs": legs,
            "leg_idx": 0,
            "arr": minute,
            "state": "waiting",
            "wait_start": minute,
        }
        passengers.append(p)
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
    route_pos = {}
    buses = []
    dwell_base_min = float(params.get("dwell_base_min", .25))
    dwell_per_pax_min = float(params.get("dwell_per_passenger_sec", 2)) / 60.0
    served_sorted = sorted(routing.served)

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
            "geometry": {di: geometry.direction_metrics(line, di, stops, params) for di in ("G", "D")},
            "cycle_min": [round(network.cycle_time(line, stops, p, params), 2) for p in range(5)],
        }
        line_recs[lid] = rec
        for di in ("G", "D"):
            ids = directions.get(di) or []
            if len(ids) < 2:
                continue
            published = network.timetable_times(line, di, params)
            if published is not None:
                sch = [{"t": t, "made": False, "skipped": False} for t in published]
            else:
                sch = []
                t = s_start
                while t < s_end:
                    sch.append({"t": t, "made": False, "skipped": False})
                    t += max(1, float(headways[network.period_index(t)]) * float(params.get("headway_factor", 1)))
            rec["dep_planned"] += len(sch)
            scheds[(lid, di)] = sch
            pending[(lid, di)] = []
            pos = {}
            for idx_s, s_id in enumerate(ids):
                pos.setdefault(s_id, []).append(idx_s)
            route_pos[(lid, di)] = pos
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

    for sid, entries in arrivals.items():
        for minute, passenger in entries:
            passenger["state"] = "scheduled"
            push(minute, 4, (sid, passenger))

    stop_recs = {}

    def srec(sid):
        r = stop_recs.get(sid)
        if r is None:
            r = {
                "boardings": 0,
                "alightings": 0,
                "left_behind": 0,
                "denied_ids": set(),
                "arrivals": 0,
                "abandoned": 0,
                "wait_sum": 0.0,
                "wait_n": 0,
                "max_queue": 0,
                "max_queue_t": 0.0,
                "queue": [],
                "events": [],
            }
            stop_recs[sid] = r
        return r

    def refresh(sid, t):
        return len(waiting[sid])

    def log_event(sid, t, **values):
        srec(sid)["events"].append({"t": t, "queue": len(waiting[sid]), **values})

    def passenger_arrive(sid, p, t):
        p["state"] = "waiting"
        p["wait_start"] = t
        waiting[sid].append(p)
        srec(sid)["arrivals"] += 1
        note_queue(sid, t)
        log_event(sid, t, arrivals=1)
        push(t + max_wait, 5, (sid, p, t))

    def expire(sid, p, started, t):
        nonlocal abandoned_total
        if p["state"] == "waiting" and p["wait_start"] == started and p in waiting[sid]:
            waiting[sid].remove(p)
            p["state"] = "abandoned"
            srec(sid)["abandoned"] += 1
            abandoned_total += 1
            log_event(sid, t, abandoned=1)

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
    denied_ids = set()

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
                geo.haversine(a["lat"], a["lon"], b["lat"], b["lon"]), t, params
            )
            * (1.0 + rng.uniform(-0.1, 0.1))
        )
        avail = t + rec["layover"] + dead
        bus["idle"] = True
        bus["pool_tid"] = tid
        bus["available_at"] = avail
        assert bus["load"] == 0 and not bus["onboard"], "Terminalde yolcu kaybı"
        push(avail, 1, bus)

    def dispatch(bus, di, entry, t, delay):
        rec = line_recs[bus["line_id"]]
        ids = rec["line"]["directions"][di]
        entry["made"] = True
        rec["dep_made"] += 1
        rec["dep_delay"] += delay
        rec["dep_n"] += 1
        bus["idle"] = False
        bus["dir"] = di
        bus["rkey"] = (bus["line_id"], di)
        bus["ids"] = ids
        bus["pos"] = route_pos[(bus["line_id"], di)]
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
            if p["alight_idx"] == bus["idx"]:
                sr["alightings"] += 1
                rec["alightings"] += 1
                alights += 1
                if p["leg_idx"] + 1 < len(p["legs"]):
                    p["leg_idx"] += 1
                    p["wait_start"] = t
                    p["arr"] = t
                    nxt = p["legs"][p["leg_idx"]][0]
                    p["state"] = "transferring"
                    a, b = stops[sid], stops[nxt]
                    walk_min = geo.haversine(a["lat"], a["lon"], b["lat"], b["lon"]) / 80.0
                    push(t + walk_min, 4, (nxt, p))
                    transfers_total += 1
                    note_queue(nxt, t)
                else:
                    p["state"] = "done"
                    served_total += 1
            else:
                new_onboard.append(p)
        bus["onboard"] = new_onboard
        bus["load"] = len(new_onboard)
        board = 0
        boarding_wait = 0.0
        left = 0
        keep = []
        capacity = rec["capacity"]
        rkey = bus["rkey"]
        bidx = bus["idx"]
        bpos = bus["pos"]
        for p in waiting[sid]:
            if t - p["wait_start"] > max_wait:
                p["state"] = "abandoned"
                sr["abandoned"] += 1
                abandoned_total = abandoned_total + 1
                continue
            leg = p["legs"][p["leg_idx"]]
            if rkey in leg[2]:
                positions = bpos.get(leg[1])
                downstream = None
                if positions is not None:
                    for idx_pos in positions:
                        if idx_pos > bidx:
                            downstream = idx_pos
                            break
                if downstream is not None:
                    if bus["load"] < capacity:
                        bus["load"] += 1
                        board += 1
                        w = t - p["wait_start"]
                        boarding_wait += w
                        p["state"] = "onboard"
                        p["alight_idx"] = downstream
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
                        sr["denied_ids"].add(p["id"])
                        denied_ids.add(p["id"])
                        keep.append(p)
                else:
                    keep.append(p)
            else:
                keep.append(p)
        waiting[sid] = keep
        assert bus["load"] == len(bus["onboard"]) and 0 <= bus["load"] <= capacity
        log_event(sid, t, boardings=board, alightings=alights, denied_events=left,
                  wait_sum=boarding_wait)
        left_behind_total = left_behind_total + left
        note_queue(sid, t)
        dwell = dwell_base_min + (board + alights) * dwell_per_pax_min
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
            ed = rec["geometry"][bus["dir"]]["distances_m"][bus["prev_i"]]
            ed_t = network.travel_time_min(ed, depart_t, params, True) * (1.0 + rng.uniform(-0.1, 0.1))
            bus["depart_t"] = depart_t
            bus["arrive_t"] = depart_t + ed_t
            bus["segment_km"] = ed / 1000.0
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
            for e in pend:
                e["skipped"] = True
            pend.clear()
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
            span = b["arrive_t"] - b["depart_t"]
            frac = (t - b["depart_t"]) / span if span > 0 else 0.0
            frac = max(0.0, min(1.0, frac))
            snap.append(
                {
                    "line": b["line_id"],
                    "vehicle_id": str(b["line_id"]) + ":" + str(b["uniq"]),
                    "lat": round(b["prev_lat"] + (b["next_lat"] - b["prev_lat"]) * frac, 6),
                    "lon": round(b["prev_lon"] + (b["next_lon"] - b["prev_lon"]) * frac, 6),
                    "load": b["load"],
                }
            )
        buses_snapshot.append(snap)
        qsum = 0
        hour = int(math.floor(t / 60.0))
        for sid in served_sorted:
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

    last_progress_hour = -1
    while heap and heap[0][0] <= 1500.0:
        t, _, kind, obj = heapq.heappop(heap)
        if int(t // 60) != last_progress_hour:
            last_progress_hour = int(t // 60)
            report("%s — %s etkin hat işleniyor" % (network.hhmm_of(t), len(active)))
        if kind == 0:
            bus_arrive(obj, t)
        elif kind == 1:
            bus_free(obj, t)
        elif kind == 2:
            dep_event(t, obj[0], obj[1], obj[2])
        elif kind == 3:
            sample_event(t)
        elif kind == 4:
            passenger_arrive(obj[0], obj[1], t)
        elif kind == 5:
            expire(obj[0], obj[1], obj[2], t)

    onboard_total = sum(len(b["onboard"]) for b in buses)
    waiting_total = sum(len(q) for q in waiting.values())
    transferring_total = sum(p["state"] == "transferring" for p in passengers)
    for bus in buses:
        if not bus["idle"] and bus["arrive_t"] > 1500:
            fraction = max(0, min(1, (1500 - bus["depart_t"]) / (bus["arrive_t"] - bus["depart_t"])))
            line_recs[bus["line_id"]]["bus_km"] -= bus.get("segment_km", 0) * (1-fraction)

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
        "trips_unserved": sum(unserved.values()),
        "trips_onboard": onboard_total,
        "trips_waiting": waiting_total,
        "trips_transferring": transferring_total,
        "trips_abandoned": total_abandoned,
        "avg_wait_min": avg_wait,
        "p90_wait_min": p90_wait,
        "max_queue": best_q,
        "max_queue_stop": best_sid,
        "max_queue_time": network.hhmm_of(best_t),
        "left_behind": total_left,
        "denied_events": total_left,
        "denied_unique_passengers": len(denied_ids),
        "boardings": sum(r["boardings"] for r in line_recs.values()),
        "alightings": sum(r["alightings"] for r in line_recs.values()),
        "transfers": total_transfers,
        "bus_km": total_bus_km,
        "avg_load_factor": round(total_load_sum / max(1, total_link_trav), 4),
        "fleet_total": sum(rec["fleet"] for rec in line_recs.values()),
        "departures_planned": sum(rec["dep_planned"] for rec in line_recs.values()),
        "departures_made": sum(rec["dep_made"] for rec in line_recs.values()),
        "avg_dispatch_delay_min": round(
            sum(rec["dep_delay"] for rec in line_recs.values())
            / max(1, sum(rec["dep_n"] for rec in line_recs.values())),
            2,
        ),
        "total_wait_hours": round(
            (sum(all_waits) + total_abandoned * max_wait + sum(1500-p["wait_start"] for q in waiting.values() for p in q)) / 60.0, 2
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
                "alightings": rec["alightings"],
                "peak_load": rec["peak_load"],
                "avg_load_factor": round(rec["load_sum"] / max(1, rec["link_trav"]), 4),
                "departures_planned": rec["dep_planned"],
                "departures_made": rec["dep_made"],
                "avg_dispatch_delay_min": round(rec["dep_delay"] / max(1, rec["dep_n"]), 2),
                "cycle_min": rec["cycle_min"],
                "distance_methods": {di: {k: v for k, v in metric.items() if k not in ("distances_m", "positions_m")} for di, metric in rec["geometry"].items()},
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
                "denied_events": sr["left_behind"],
                "denied_unique_passengers": len(sr["denied_ids"]),
                "abandoned": sr["abandoned"],
                "arrivals": sr["arrivals"],
                "waiting_end": len(waiting[sid]),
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
        "stop_events": {sid: sr["events"] for sid, sr in stop_recs.items() if sr["events"]},
        "params": params,
        "kpi": kpi,
        "times": [network.hhmm_of(t) for t in sample_times],
        "hourly": hourly_out,
        "stops": stops_out,
        "lines": lines_out,
        "buses": buses_snapshot,
        "unserved": unserved_out,
        "elapsed_s": round(time.time() - t0, 3),
    }
    assert trips_total == served_total + total_abandoned + sum(unserved.values()) + onboard_total + waiting_total + transferring_total
    assert kpi["boardings"] - kpi["alightings"] == onboard_total
    assert len(buses) == kpi["fleet_total"]
    assert all(rec["dep_made"] <= rec["dep_planned"] for rec in line_recs.values())
    for sid, sr in stop_recs.items():
        assert sr["arrivals"] == sr["boardings"] + sr["abandoned"] + len(waiting[sid])
    result["consistency"] = {"passengers_conserved": True, "loads_valid": True, "queues_conserved": True}
    return result
