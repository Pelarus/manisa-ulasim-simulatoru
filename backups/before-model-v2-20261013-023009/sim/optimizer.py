import math

from . import engine


def _largest_remainder(weights, total):
    n = len(weights)
    if n == 0 or total <= 0:
        return [0] * max(1, n)
    sw = float(sum(weights))
    if sw <= 0:
        sw = 1.0
    q = [w / sw * total for w in weights]
    out = [int(math.floor(x)) for x in q]
    rems = sorted(((q[i] - out[i], i) for i in range(n)), reverse=True)
    spare = total - sum(out)
    for k in range(spare):
        out[rems[k % n][1]] += 1
    return out


def _fix_sum(out, total):
    n = len(out)
    guard = 0
    while sum(out) > total and guard < n * 4:
        guard += 1
        j = max(range(n), key=lambda i: out[i] if out[i] > 1 else -1)
        if out[j] <= 1:
            break
        out[j] -= 1
    guard = 0
    while sum(out) < total and guard < n * 4:
        guard += 1
        j = min(range(n), key=lambda i: out[i])
        out[j] += 1
    return out


def _allocate(weights, total, mins):
    n = len(weights)
    if n == 0:
        return []
    sm = sum(mins)
    if sm >= total:
        scales = [float(m) / max(sm, 1e-9) * total for m in mins]
        out = [max(1, x) for x in _largest_remainder(scales, total)]
        return _fix_sum(out, total)
    out = _largest_remainder(weights, total)
    for i in range(n):
        if out[i] < mins[i]:
            deficit = mins[i] - out[i]
            out[i] = mins[i]
            for _ in range(deficit):
                j = max(
                    range(n),
                    key=lambda k: out[k] if out[k] > mins[k] else -(10 ** 12),
                )
                if out[j] <= mins[j]:
                    break
                out[j] -= 1
    return out


def _plan(lines, active, meta, n_alloc, mode, max_change):
    ids = [l["id"] for l in active]
    fleet0 = [int(l.get("fleet", 1)) for l in active]
    n = len(ids)
    if n == 0:
        return [], [], {}
    n_l = list(n_alloc)
    if mode == "line":
        n_l = list(fleet0)
    elif mode == "limited":
        lo = [max(1, f - max_change) for f in fleet0]
        hi = [f + max_change for f in fleet0]
        n_l = [max(lo[i], min(hi[i], n_l[i])) for i in range(n)]
        guard = 0
        while sum(n_l) < meta["N"] and guard < n * 4:
            guard += 1
            j = max(
                range(n),
                key=lambda k: meta["D"][k] / (n_l[k] ** 2) * meta["C"][k]
                if n_l[k] < hi[k]
                else -(10 ** 12),
            )
            if n_l[j] >= hi[j]:
                break
            n_l[j] += 1
        guard = 0
        while sum(n_l) > meta["N"] and guard < n * 4:
            guard += 1
            j = min(
                range(n),
                key=lambda k: meta["D"][k] / (n_l[k] ** 2) * meta["C"][k]
                if n_l[k] > lo[k]
                else 10 ** 12,
            )
            if n_l[j] <= lo[j]:
                break
            n_l[j] -= 1
    headways = {}
    for i, lid in enumerate(ids):
        cycle = meta["cycle"][lid]
        headways[lid] = [max(5, int(math.ceil(c / n_l[i]))) for c in cycle]
    return ids, n_l, headways


def _apply(lines, ids, n_l, headways):
    n_by_id = {lid: n for lid, n in zip(ids, n_l)}
    out = []
    for l in lines:
        if l["id"] in n_by_id:
            out.append(
                {
                    "id": l["id"],
                    "name": l.get("name", l["id"]),
                    "color": l.get("color", "#888888"),
                    "fleet": n_by_id[l["id"]],
                    "capacity": l.get("capacity", 90),
                    "layover_min": l.get("layover_min", 5),
                    "service_start": l.get("service_start", "06:00"),
                    "service_end": l.get("service_end", "23:30"),
                    "headways": headways[l["id"]],
                    "directions": dict(l.get("directions") or {}),
                    "active": True,
                    "custom": l.get("custom", False),
                }
            )
        else:
            out.append(dict(l))
    return out


def _build_plan(active, result):
    res_by_id = {r["id"]: r for r in result["lines"]}
    ids = [l["id"] for l in active]
    cycle = {}
    fleet0 = {}
    D = []
    C = []
    mins = []
    weights = []
    for l in active:
        lid = l["id"]
        r = res_by_id.get(lid, {})
        cyc = r.get("cycle_min", [60.0] * 5)
        cycle[lid] = cyc
        fleet0[lid] = int(l.get("fleet", 1))
        c_l = max(cyc[1], cyc[3], 1.0)
        d_l = max(0, r.get("boardings", 0))
        cap_min = int(
            math.ceil(
                max(r.get("period_max_link_flow", [0] * 5))
                * c_l
                / (0.9 * float(l.get("capacity", 90)) * 60.0)
            )
        )
        D.append(d_l)
        C.append(c_l)
        mins.append(max(1, cap_min))
        weights.append(max(1e-6, math.sqrt(max(1e-6, d_l) * c_l)))
    N = sum(fleet0[lid] for lid in ids) if ids else 1
    if N <= 0:
        N = 1
    return {
        "N": N,
        "D": D,
        "C": C,
        "cycle": cycle,
        "mins": mins,
        "weights": weights,
    }


def optimize(stops, lines, params=None, mode="global", max_change=2):
    params = params or {}
    if isinstance(stops, list):
        stops = {s["id"]: s for s in stops}
    max_change = int(max_change)
    if mode not in ("global", "limited", "line"):
        mode = "global"
    active = [
        l
        for l in lines
        if l.get("active", True)
        and len((l.get("directions") or {}).get("G") or []) >= 2
    ]
    base = engine.simulate(stops, lines, params)

    def run_plan(meta):
        n_alloc = _allocate(meta["weights"], meta["N"], meta["mins"]) if active else []
        ids_a, n_a, head_a = _plan(lines, active, meta, n_alloc, mode, max_change)
        lines_a = _apply(lines, ids_a, n_a, head_a)
        res_a = engine.simulate(stops, lines_a, params)
        return ids_a, n_a, head_a, lines_a, res_a

    meta1 = _build_plan(active, base)
    ids2, n2, h2, lines2, res2 = run_plan(meta1)
    meta2 = _build_plan(active, res2)
    ids3, n3, h3, lines3, res3 = None, None, None, None, None
    if meta2["weights"] != meta1["weights"] or mode != "line":
        ids3, n3, h3, lines3, res3 = run_plan(meta2)

    base_ids = [l["id"] for l in active]
    base_n = [int(l.get("fleet", 1)) for l in active]
    base_h = {l["id"]: list(l.get("headways") or [15] * 5) for l in active}
    candidates = [
        (base["kpi"]["total_wait_hours"], lines, base, base_ids, base_n, base_h),
        (res2["kpi"]["total_wait_hours"], lines2, res2, ids2, n2, h2),
    ]
    if res3 is not None:
        candidates.append((res3["kpi"]["total_wait_hours"], lines3, res3, ids3, n3, h3))
    candidates.sort(key=lambda c: c[0])
    best = candidates[0]
    final_lines, final_result, final_ids, final_n, final_head = best[1], best[2], best[3], best[4], best[5]

    proposal = []
    for l in active:
        lid = l["id"]
        before_hw = list(l.get("headways") or [15] * 5)
        if final_ids is None or lid not in final_ids:
            continue
        proposal.append(
            {
                "id": lid,
                "name": l.get("name", lid),
                "fleet_before": int(l.get("fleet", 1)),
                "fleet_after": final_n[final_ids.index(lid)],
                "headways_before": before_hw,
                "headways_after": final_head.get(lid, before_hw),
            }
        )

    return {
        "mode": mode,
        "before": base["kpi"],
        "after": final_result["kpi"],
        "proposal": proposal,
        "lines_after": final_lines,
        "result_after": final_result,
    }
