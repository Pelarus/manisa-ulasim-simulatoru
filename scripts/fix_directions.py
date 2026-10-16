"""Repair direction (G/D) data after the MANULAŞ import.

Run after scripts/import_manulas.js:   python scripts/fix_directions.py
Then check:                             python scripts/check_directions.py

MANULAŞ publishes one stop list per route and no return direction (checked: the detail
page has Harita/Duraklar/Saatler/Bilgi tabs only; ?direction= / ?yon= return the same
page; /api/search lists routes without direction). This script therefore:

1. Sequence cleanup on G (data_fixes, every change keeps the original list):
   - consecutive identical stop ids are collapsed;
   - "spike" stops are removed: both adjacent legs > JUMP_KM and the two neighbours lie
     within a third of the shorter leg of each other (the bus would go out and come straight
     back). A first/last stop is removed only when a stop of the same name also appears in
     the line next to the following stop. Rule-based, not source-verified -> assumption.
2. OSM (data/raw/osm/map_*.osm, route=bus relations). A line gets verified D when
   - a relation has ref == line id and lists >= 2 platform nodes, and every member
     (platform nodes, ways, way nodes) is present in the extracts;
   - that relation matches MANULAŞ G: first/last platform within OSM_G_END_M of G's first/last
     stop and >= OSM_G_COVER of its platforms within MATCH_M of a G stop;
   - a second relation with the same ref runs the other way: first platform within
     OSM_D_END_M of G's last stop and last platform within OSM_D_END_M of G's first stop.
   D stops = that relation's platforms, each mapped to the nearest existing stop within
   SNAP_M, otherwise added as a new stop (source "osm"). D geometry = its ways chained in
   order (dropped if a gap > GAP_M). Empty G geometry is filled from the matched G relation.
3. Reverse twins (two MANULAŞ lines whose stop lists look like each other's return leg):
   terminals crosswise within TWIN_END_M, >= TWIN_COVER of each line's stops within
   TWIN_MATCH_M of the other's, matched order reversed (Spearman <= TWIN_RHO), stop-path
   length ratio within TWIN_RATIO, each line in exactly one candidate pair, no verified D.
   Twins are different MANULAŞ route numbers, so the pairing is an inference: the partner's
   list goes to directions_inferred["D"] (not used by the simulation), never to directions.D.
4. Other linear lines (end-to-end / length >= ROUNDTRIP_RATIO) get reversed G in
   directions_inferred["D"] as "inferred_reverse". Loops (< LOOP_RATIO) get nothing.
   Lines in between may already list both legs and get nothing either.

directions_source[G|D]: "verified" (an independent directed source agrees),
"unverified" (MANULAŞ list only / no D known), "not_applicable" (loop: no D expected).
"""

import json
import math
import os
import sys
import xml.etree.ElementTree as ET
from datetime import date

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from sim.geo import haversine

DATA = os.path.join(ROOT, "data")
OSM_FILES = [os.path.join(DATA, "raw", "osm", "map_{}.osm".format(i)) for i in range(1, 8)]
KML = os.path.join(DATA, "raw", "merkez_2025.kml")

JUMP_KM = 8.0
OSM_G_END_M, OSM_G_COVER, MATCH_M = 300, 0.8, 60
OSM_D_END_M, SNAP_M, GAP_M = 1000, 40, 50
TWIN_END_M, TWIN_MATCH_M, TWIN_COVER, TWIN_RHO, TWIN_RATIO = 1000, 100, 0.6, -0.8, (0.67, 1.5)
LOOP_RATIO, ROUNDTRIP_RATIO = 0.2, 0.5

# User decisions (2026-10-16). Set APPLY_DECISIONS = False to keep only verified data in directions.D.
APPLY_DECISIONS = True
SCOPE_DISTRICTS = ("merkez", "turgutlu")   # merkez = Şehzadeler + Yunusemre in model_assumptions.json
SCOPE_SHARE = 0.5                          # share of a line's stops whose nearest district centre is in scope
EXCLUDED_LINES = {"216": "Kullanıcı kararı 2026-10-16: TEST HATTI, gerçek hat değil"}


def load(name):
    with open(os.path.join(DATA, name), encoding="utf-8") as fh:
        return json.load(fh)


def save(name, value):
    with open(os.path.join(DATA, name), "w", encoding="utf-8") as fh:
        json.dump(value, fh, ensure_ascii=False, indent=1)
        fh.write("\n")


def dist(a, b):
    return haversine(a[0], a[1], b[0], b[1])


def path_m(pts):
    return sum(dist(a, b) for a, b in zip(pts, pts[1:]))


def end_ratio(pts):
    length = path_m(pts)
    return dist(pts[0], pts[-1]) / length if length else 0


# ---------------------------------------------------------------- 1. sequence cleanup
def collapse(ids):
    out = []
    for sid in ids:
        if not out or out[-1] != sid:
            out.append(sid)
    return out


def find_spike(ids, stops):
    pts = [(stops[s]["lat"], stops[s]["lon"]) for s in ids]
    jump = JUMP_KM * 1000
    best = None
    for k in range(len(ids)):
        if 0 < k < len(ids) - 1:
            a, b = dist(pts[k - 1], pts[k]), dist(pts[k], pts[k + 1])
            if min(a, b) > jump and dist(pts[k - 1], pts[k + 1]) < min(a, b) / 3:
                score = a + b - dist(pts[k - 1], pts[k + 1])
                if best is None or score > best[1]:
                    best = (k, score, "neighbours {:.1f} km / {:.1f} km away, {:.1f} km apart".format(
                        a / 1000, b / 1000, dist(pts[k - 1], pts[k + 1]) / 1000))
        elif len(ids) >= 3:
            nxt = 1 if k == 0 else len(ids) - 2
            leg = dist(pts[k], pts[nxt])
            twin = [j for j, s in enumerate(ids) if j != k and stops[s]["name"] == stops[ids[k]]["name"]
                    and dist(pts[j], pts[nxt]) < 3000]
            if leg > jump and twin and (best is None or leg > best[1]):
                best = (k, leg, "terminal {:.1f} km from next stop; same-name stop {} lies by the route".format(
                    leg / 1000, ids[twin[0]]))
    return best


def clean_sequence(ids, stops):
    fixes, ids = [], list(ids)
    collapsed = collapse(ids)
    if len(collapsed) != len(ids):
        fixes.append({"kind": "consecutive_duplicate_collapsed", "removed": len(ids) - len(collapsed),
                      "status": "fix"})
        ids = collapsed
    while True:
        spike = find_spike(ids, stops)
        if not spike:
            break
        k, _, why = spike
        s = stops[ids[k]]
        fixes.append({"kind": "spike_stop_removed", "index": k, "stop_id": ids[k], "stop": s["name"],
                      "reason": why, "status": "assumption"})
        ids = collapse(ids[:k] + ids[k + 1:])
    return ids, fixes


# ---------------------------------------------------------------- 2. OSM
def read_osm():
    nodes, ways, rels = {}, {}, {}
    for path in OSM_FILES:
        for _, e in ET.iterparse(path):
            if e.tag == "node":
                nodes[e.get("id")] = {"lat": float(e.get("lat")), "lon": float(e.get("lon")),
                                      "tags": {t.get("k"): t.get("v") for t in e.findall("tag")}}
            elif e.tag == "way":
                ways[e.get("id")] = [n.get("ref") for n in e.findall("nd")]
            elif e.tag == "relation":
                tags = {t.get("k"): t.get("v") for t in e.findall("tag")}
                if tags.get("route") == "bus" and tags.get("ref"):
                    rels[e.get("id")] = {"tags": tags, "members": [
                        (m.get("type"), m.get("ref"), m.get("role") or "") for m in e.findall("member")]}
            if e.tag in ("node", "way", "relation"):
                e.clear()
    return nodes, ways, rels


def relation_view(rid, rel, nodes, ways):
    platforms = [r for t, r, role in rel["members"] if t == "node" and role.startswith("platform")]
    road = [r for t, r, role in rel["members"] if t == "way" and not role.startswith("platform")]
    missing = sum(r not in nodes for r in platforms) + sum(r not in ways for r in road)
    missing += sum(n not in nodes for r in road if r in ways for n in ways[r])
    return {"id": rid, "name": rel["tags"].get("name"), "platforms": platforms, "ways": road, "missing": missing,
            "pts": [(nodes[r]["lat"], nodes[r]["lon"]) for r in platforms if r in nodes]}


def chain(way_ids, ways, nodes):
    line, gaps = [], 0
    for i, wid in enumerate(way_ids):
        pts = [(nodes[n]["lat"], nodes[n]["lon"]) for n in ways[wid]]
        if not line:
            nxt = [(nodes[n]["lat"], nodes[n]["lon"]) for n in ways[way_ids[i + 1]]] if i + 1 < len(way_ids) else []
            if nxt and min(dist(pts[0], nxt[0]), dist(pts[0], nxt[-1])) < min(dist(pts[-1], nxt[0]), dist(pts[-1], nxt[-1])):
                pts.reverse()
            line = pts
            continue
        if dist(line[-1], pts[-1]) < dist(line[-1], pts[0]):
            pts.reverse()
        if dist(line[-1], pts[0]) > GAP_M:
            gaps += 1
        line.extend(pts[1:] if pts[0] == line[-1] else pts)
    return [[round(a, 6), round(b, 6)] for a, b in line], gaps


class StopGrid:
    def __init__(self, stops):
        self.cells = {}
        for s in stops.values():
            self.cells.setdefault((int(s["lat"] / .002), int(s["lon"] / .0025)), []).append(s)

    def nearest(self, lat, lon, radius):
        ci, cj = int(lat / .002), int(lon / .0025)
        best = None
        for i in (ci - 1, ci, ci + 1):
            for j in (cj - 1, cj, cj + 1):
                for s in self.cells.get((i, j), []):
                    d = haversine(lat, lon, s["lat"], s["lon"])
                    if d <= radius and (best is None or d < best[1]):
                        best = (s["id"], d)
        return best


def osm_directions(lines, stops, report):
    nodes, ways, rels = read_osm()
    by_ref = {}
    for rid, rel in rels.items():
        by_ref.setdefault(rel["tags"]["ref"], []).append(relation_view(rid, rel, nodes, ways))
    grid = StopGrid(stops)
    new_stops, results = {}, {}
    for line in lines:
        cands = by_ref.get(line["id"])
        if not cands or not line.get("active"):
            continue
        g = [(stops[s]["lat"], stops[s]["lon"]) for s in line["directions"]["G"]]
        res = {"relations": [{"id": c["id"], "name": c["name"], "platforms": len(c["platforms"]),
                              "missing_members": c["missing"]} for c in cands]}
        results[line["id"]] = res
        usable = [c for c in cands if c["missing"] == 0 and len(c["pts"]) >= 2]
        same = [c for c in usable if dist(c["pts"][0], g[0]) <= OSM_G_END_M and dist(c["pts"][-1], g[-1]) <= OSM_G_END_M
                and sum(min(dist(p, q) for q in g) <= MATCH_M for p in c["pts"]) / len(c["pts"]) >= OSM_G_COVER]
        back = [c for c in usable if c not in same and dist(c["pts"][0], g[-1]) <= OSM_D_END_M
                and dist(c["pts"][-1], g[0]) <= OSM_D_END_M]
        if not usable:
            res["result"] = "rejected: relation members missing from extracts or no platforms"
            continue
        if len(same) != 1:
            res["result"] = "rejected: no single relation matches MANULAŞ G ({} candidates)".format(len(same))
            continue
        res["G_relation"] = same[0]["id"]
        res["G_cover"] = round(sum(min(dist(p, q) for q in g) <= MATCH_M for p in same[0]["pts"]) / len(same[0]["pts"]), 3)
        if len(back) != 1:
            res["result"] = "G confirmed; no single opposite relation ({} candidates)".format(len(back))
            continue
        rel = back[0]
        ids, snapped = [], 0
        for ref in rel["platforms"]:
            node = nodes[ref]
            hit = grid.nearest(node["lat"], node["lon"], SNAP_M)
            if hit:
                ids.append(hit[0])
                snapped += 1
            else:
                sid = "osm:n:" + ref
                new_stops.setdefault(sid, {
                    "id": sid, "name": node["tags"].get("name") or "OSM durağı " + ref,
                    "lat": node["lat"], "lon": node["lon"], "source": "osm", "osm_node_id": ref,
                    "source_url": "https://www.openstreetmap.org/node/" + ref,
                    "shelter": node["tags"].get("shelter") == "yes", "shelter_date": None, "shelter_type": None,
                    "weight_gen": 1.0, "weight_att": 1.0, "tags": []})
                ids.append(sid)
        ids = collapse(ids)
        shape, gaps = chain(rel["ways"], ways, nodes)
        res.update(result="verified", D_relation=rel["id"], D_stops=len(ids), D_snapped_to_existing=snapped,
                   D_new_stops=len(rel["platforms"]) - snapped, D_geometry_points=len(shape) if not gaps else 0,
                   D_geometry_gaps=gaps,
                   D_endpoints_m=[round(dist(rel["pts"][0], g[-1])), round(dist(rel["pts"][-1], g[0]))])
        res["_apply"] = {"D": ids, "geometry_D": shape if not gaps else [],
                         "geometry_G": chain(same[0]["ways"], ways, nodes)}
    report["osm_new_stops"] = len(new_stops)
    return results, new_stops


# ---------------------------------------------------------------- 3. twins
def spearman(xs, ys):
    def rank(v):
        order = sorted(range(len(v)), key=v.__getitem__)
        r = [0] * len(v)
        for i, k in enumerate(order):
            r[k] = i
        return r
    n = len(xs)
    if n < 3:
        return 0
    rx, ry = rank(xs), rank(ys)
    return 1 - 6 * sum((a - b) ** 2 for a, b in zip(rx, ry)) / (n * (n * n - 1))


def twin_metrics(a, b):
    def cover(p, q):
        idx = [min(range(len(q)), key=lambda j: dist(x, q[j])) for x in p]
        ok = [(i, j) for i, j in enumerate(idx) if dist(p[i], q[j]) <= TWIN_MATCH_M]
        return len(ok) / len(p), spearman([i for i, _ in ok], [j for _, j in ok])
    ca, rho = cover(a, b)
    cb, _ = cover(b, a)
    return {"end_m": [round(dist(a[0], b[-1])), round(dist(a[-1], b[0]))], "cover": [round(ca, 2), round(cb, 2)],
            "rho": round(rho, 2), "length_ratio": round(path_m(b) / path_m(a), 2) if path_m(a) else 0}


def find_twins(lines, stops):
    pts = {l["id"]: [(stops[s]["lat"], stops[s]["lon"]) for s in l["directions"]["G"]] for l in lines}
    by_id = {l["id"]: l for l in lines}
    cand = [l["id"] for l in lines if len(pts[l["id"]]) >= 2 and end_ratio(pts[l["id"]]) >= LOOP_RATIO]
    pairs = []
    for i, x in enumerate(cand):
        for y in cand[i + 1:]:
            a, b = pts[x], pts[y]
            if dist(a[0], b[-1]) <= TWIN_END_M and dist(a[-1], b[0]) <= TWIN_END_M:
                m = twin_metrics(a, b)
                m["mergeable"] = (min(m["cover"]) >= TWIN_COVER and m["rho"] <= TWIN_RHO
                                  and TWIN_RATIO[0] <= m["length_ratio"] <= TWIN_RATIO[1])
                names = [[t.strip() for t in by_id[k]["name"].split("-")] for k in (x, y)]
                m["names"] = [by_id[x]["name"], by_id[y]["name"]]
                m["name_reversed"] = len(names[0]) > 1 and names[0] == names[1][::-1]
                pairs.append({"lines": [x, y], **m})
    count = {}
    for p in pairs:
        if p["mergeable"]:
            for lid in p["lines"]:
                count[lid] = count.get(lid, 0) + 1
    for p in pairs:
        if p["mergeable"] and any(count[lid] > 1 for lid in p["lines"]):
            p["mergeable"], p["reason"] = False, "hat birden fazla ikiz adayında"
        elif not p["mergeable"]:
            p["reason"] = "; ".join(r for ok, r in (
                (min(p["cover"]) >= TWIN_COVER, "durak örtüşmesi < {:.0%}".format(TWIN_COVER)),
                (p["rho"] <= TWIN_RHO, "sıra ters değil (rho {})".format(p["rho"])),
                (TWIN_RATIO[0] <= p["length_ratio"] <= TWIN_RATIO[1], "uzunluk oranı aralık dışı")) if not ok)
    return pairs


# ---------------------------------------------------------------- KML cross-check
def kml_points():
    import re
    out = {}
    if not os.path.isfile(KML):
        return out
    src = open(KML, encoding="utf-8").read()
    for block in re.findall(r"<Placemark.*?</Placemark>", src, re.S):
        name = re.search(r"<name>(.*?)</name>", block, re.S)
        c = re.search(r"<coordinates>\s*([-\d.]+),([-\d.]+)", block)
        m = re.search(r"h(\d+)-?([gd])-?(\d+)", name.group(1) if name else "", re.I)
        if m and c:
            out.setdefault((m.group(1), m.group(2).upper()), []).append((float(c.group(2)), float(c.group(1))))
    return out


# ---------------------------------------------------------------- user decisions
def candidate_counts(active):
    inf = [l["directions_inferred"]["D"]["source"] for l in active if "directions_inferred" in l]
    return {"candidates_before_decisions": {"active_lines": len(active), "inferred_twin": inf.count("inferred_twin"),
                                            "inferred_reverse": inf.count("inferred_reverse")}}


def keep(line):
    if "directions_original" not in line:
        line["directions_original"] = json.loads(json.dumps(line["directions"]))
        line["geometry_original"] = json.loads(json.dumps(line["geometry"]))


def apply_decisions(lines, active, stops):
    """1) inferred_reverse candidates go into directions.D; 2) twin pairs become one line (lower
    number keeps G, partner's G becomes D, partner is deactivated); 3) every line without verified D
    gets D = G reversed (return leg starts at G's last stop), loops and round-trip lists included;
    4) only lines mostly inside SCOPE_DISTRICTS stay active. D sources stay labelled as inferred."""
    by_id = {l["id"]: l for l in active}
    out = {"merged": [], "reverse_added": [], "out_of_scope": []}
    for line in active:
        if line["directions_source"]["D"] == "verified" or "merged_into" in line:
            continue
        inferred = (line.get("directions_inferred") or {}).get("D") or {}
        keep(line)
        if inferred.get("source") == "inferred_twin" and inferred["from_line"] in by_id:
            partner = by_id[inferred["from_line"]]
            if sorted([line["id"], partner["id"]], key=lambda x: (len(x), x))[0] == line["id"]:
                line["directions"]["D"] = list(partner["directions"]["G"])
                line["geometry"]["D"] = list(partner["geometry"].get("G") or [])
                line["directions_source"]["D"] = "inferred_twin"
                line["merged_from"] = partner["id"]
                partner["active_original"] = partner["active"]
                partner["active"] = False
                partner["merged_into"] = line["id"]
                out["merged"].append([line["id"], partner["id"]])
                continue
        line["directions"]["D"] = list(reversed(line["directions"]["G"]))
        line["geometry"]["D"] = list(reversed(line["geometry"].get("G") or []))
        line["directions_source"]["D"] = "inferred_reverse"
        line["directions_evidence"] = {**line.get("directions_evidence", {}),
                                       "D_decision": "Kullanıcı kararı 2026-10-16: dönüş = G'nin ters sırası (son durak başa)"}
        out["reverse_added"].append(line["id"])
    with open(os.path.join(DATA, "model_assumptions.json"), encoding="utf-8") as fh:
        centers = json.load(fh)["demand_model"]["district_centers"]
    for line in [l for l in lines if l.get("active")]:
        ids = line["directions"]["G"] + line["directions"].get("D", [])
        near = [min(centers, key=lambda k: haversine(stops[s]["lat"], stops[s]["lon"], *centers[k])) for s in ids]
        share = sum(n in SCOPE_DISTRICTS for n in near) / len(near)
        line["scope"] = {"districts": list(SCOPE_DISTRICTS), "stop_share": round(share, 2),
                         "in_scope": share >= SCOPE_SHARE and line["id"] not in EXCLUDED_LINES}
        if line["id"] in EXCLUDED_LINES:
            line["scope"]["excluded"] = EXCLUDED_LINES[line["id"]]
        if not line["scope"]["in_scope"]:
            line["active_original"] = line["active"]
            line["active"] = False
            out["out_of_scope"].append(line["id"])
    out["in_scope"] = [l["id"] for l in lines if l.get("active")]
    return out


# ---------------------------------------------------------------- main
def main():
    lines, stops_list, report = load("lines.json"), load("stops.json"), load("data_report.json")
    # Idempotent: undo a previous run of this script before applying it again.
    stops_list = [s for s in stops_list if not (s.get("source") == "osm" and s.get("added_by") == "fix_directions")]
    for s in stops_list:
        s.pop("quality_flags", None)
    stops = {s["id"]: s for s in stops_list}
    for line in lines:
        if "active_original" in line:
            line["active"] = line.pop("active_original")
        for key in ("merged_into", "merged_from", "scope"):
            line.pop(key, None)
        if "directions_original" in line:
            line["directions"] = line.pop("directions_original")
            line["geometry"] = line.pop("geometry_original")
        for key in ("directions_source", "directions_evidence", "directions_inferred", "data_fixes", "twin_candidate"):
            line.pop(key, None)

    summary = {"date": date.today().isoformat(), "sequence_fixes": {}, "osm": {}, "twins": [], "counts": {}}
    active = [l for l in lines if l.get("active")]

    # 1
    for line in active:
        ids, fixes = clean_sequence(line["directions"]["G"], stops)
        if fixes:
            line["directions_original"] = json.loads(json.dumps(line["directions"]))
            line["geometry_original"] = json.loads(json.dumps(line["geometry"]))
            line["directions"]["G"] = ids
            line["data_fixes"] = fixes
            summary["sequence_fixes"][line["id"]] = fixes
    flagged = {}
    for line in active:
        for f in line.get("data_fixes", []):
            if f["kind"] == "spike_stop_removed":
                flagged.setdefault(f["stop_id"], []).append(line["id"])
    for sid, lids in flagged.items():
        if not any(sid in l["directions"]["G"] for l in active):
            stops[sid]["quality_flags"] = ["coordinate_suspect: listelendiği hatlarda ({}) güzergâhtan "
                                           "8 km+ uzakta; hiçbir aktif hatta kalmadı".format(", ".join(lids))]

    # 2
    osm, new_stops = osm_directions(active, stops, summary["counts"])
    for s in new_stops.values():
        s["added_by"] = "fix_directions"
    stops.update(new_stops)
    stops_list.extend(new_stops.values())
    kml = kml_points()
    for lid, res in osm.items():
        apply = res.pop("_apply", None)
        summary["osm"][lid] = res
        if not apply:
            continue
        line = next(l for l in active if l["id"] == lid)
        if "directions_original" not in line:
            line["directions_original"] = json.loads(json.dumps(line["directions"]))
            line["geometry_original"] = json.loads(json.dumps(line["geometry"]))
        line["directions"]["D"] = apply["D"]
        line["geometry"]["D"] = apply["geometry_D"]
        if not line["geometry"].get("G") and not apply["geometry_G"][1]:
            line["geometry"]["G"] = apply["geometry_G"][0]
            res["G_geometry_from_osm"] = True
        line["directions_source"] = {"G": "verified", "D": "verified"}
        ev = {"G": "MANULAŞ durak listesi; OSM ilişkisi {} ile uçlar ve %{:.0f} durak örtüşmesi".format(
                  res["G_relation"], res["G_cover"] * 100),
              "D": "OSM route=bus ilişkisi {} (ref={})".format(res["D_relation"], lid)}
        # Cross-check only: merkez_2025.kml labels points h<line><g|d>-<seq>; its g/d convention
        # is not documented, so both labels are compared with our D.
        dpts = [(stops[s]["lat"], stops[s]["lon"]) for s in apply["D"]]
        shares = {lab: round(sum(min(dist(p, q) for q in dpts) <= MATCH_M for p in kml[(lid, lab)]) / len(kml[(lid, lab)]), 2)
                  for lab in "GD" if (lid, lab) in kml}
        if shares:
            res["kml_points_within_60m_of_D"] = {"kml_" + k.lower(): v for k, v in shares.items()}
            ev["D_kml"] = "merkez_2025.kml çapraz kontrol (D duraklarına 60 m içindeki nokta oranı): " + ", ".join(
                "h{}{}: %{:.0f} ({} nokta)".format(lid, k.lower(), v * 100, len(kml[(lid, k)])) for k, v in shares.items())
        line["directions_evidence"] = ev

    # 3
    pairs = find_twins(active, stops)
    summary["twins"] = pairs
    by_id = {l["id"]: l for l in active}
    for p in pairs:
        if not p["mergeable"]:
            continue
        x, y = (by_id[i] for i in p["lines"])
        if x["directions"].get("D") or y["directions"].get("D"):
            p["mergeable"], p["reason"] = False, "hatlardan birinde doğrulanmış D var"
            continue
        for a, b in ((x, y), (y, x)):
            a["twin_candidate"] = b["id"]
            a["directions_inferred"] = {"D": {"source": "inferred_twin", "from_line": b["id"],
                                              "stops": list(b["directions"]["G"]),
                                              "geometry": list(b["geometry"].get("G") or []),
                                              "evidence": "uçlar {} m; örtüşme {}; sıra rho {}; uzunluk oranı {}; ad ters: {}".format(
                                                  p["end_m"], p["cover"], p["rho"], p["length_ratio"], p["name_reversed"])}}

    # 4
    for line in active:
        g = line["directions"]["G"]
        pts = [(stops[s]["lat"], stops[s]["lon"]) for s in g]
        ratio = end_ratio(pts) if len(pts) >= 2 else 0
        if "directions_source" in line:
            continue
        if ratio < LOOP_RATIO:
            line["directions_source"] = {"G": "unverified", "D": "not_applicable"}
            line["directions_evidence"] = {"D": "halka/gidiş-dönüş tek liste (uç-uç/uzunluk {:.2f}); ters sıra varsayılmadı".format(ratio)}
            continue
        line["directions_source"] = {"G": "unverified", "D": "unverified"}
        if "directions_inferred" in line:
            continue
        if ratio >= ROUNDTRIP_RATIO:
            line["directions_inferred"] = {"D": {"source": "inferred_reverse", "stops": list(reversed(g)),
                                                 "evidence": "G'nin ters sırası; kaynakta dönüş yönü yok"}}
        else:
            line["directions_evidence"] = {"D": "uç-uç/uzunluk {:.2f}: liste dönüşü de içeriyor olabilir; "
                                                "ters sıra üretilmedi".format(ratio)}

    summary["counts"].update(candidate_counts(active))
    if APPLY_DECISIONS:
        summary["decisions"] = apply_decisions(lines, active, stops)
        active = [l for l in lines if l.get("active")]
    srcD = [l["directions_source"]["D"] for l in active]
    inf = [l["directions_inferred"]["D"]["source"] for l in active if "directions_inferred" in l]
    summary["counts"].update({
        "active_lines_after_scope": len(active),
        "D_verified": srcD.count("verified"),
        "D_not_applicable_loop": srcD.count("not_applicable"),
        "D_unverified": srcD.count("unverified"),
        "D_inferred_twin": srcD.count("inferred_twin"),
        "D_inferred_reverse": srcD.count("inferred_reverse"),
        "lines_with_sequence_fixes": len(summary["sequence_fixes"]),
        "spike_stops_removed": sum(f["kind"] == "spike_stop_removed" for fs in summary["sequence_fixes"].values() for f in fs),
        "twin_pairs_mergeable": sum(p["mergeable"] for p in pairs),
        "twin_pairs_rejected": sum(not p["mergeable"] for p in pairs),
    })
    summary["thresholds"] = {"jump_km": JUMP_KM, "osm_g_end_m": OSM_G_END_M, "osm_g_cover": OSM_G_COVER,
                             "match_m": MATCH_M, "osm_d_end_m": OSM_D_END_M, "snap_m": SNAP_M, "gap_m": GAP_M,
                             "twin_end_m": TWIN_END_M, "twin_match_m": TWIN_MATCH_M, "twin_cover": TWIN_COVER,
                             "twin_rho": TWIN_RHO, "twin_ratio": TWIN_RATIO, "loop_ratio": LOOP_RATIO,
                             "roundtrip_ratio": ROUNDTRIP_RATIO}
    summary["note"] = ("directions_inferred simülasyonda kullanılmaz; yalnızca directions.D motor tarafından okunur. "
                       "Hangi çıkarımların etkinleştirileceği kullanıcı kararıdır.")
    report["directions_fix"] = {"counts": summary["counts"], "details": "data/direction_fixes.json"}
    save("lines.json", lines)
    save("stops.json", stops_list)
    save("direction_fixes.json", summary)
    save("data_report.json", report)
    print(json.dumps(summary["counts"], ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
