"""Build a scenario limited to the lines that pass through Şehzadeler, Yunusemre and Turgutlu.

Run:  python scripts/build_district_scenario.py            (uses data/raw/osm/district_boundaries.json)
      python scripts/build_district_scenario.py --refresh  (re-downloads the boundaries from Overpass)

District membership uses the OSM administrative boundaries (boundary=administrative,
admin_level=6, relations below), not the nearest-district-centre proxy of the demand model.
A line "passes through" when at least MIN_STOPS of its stops (G and D together) lie inside the
three districts; a line that only grazes a boundary cannot really serve it. Road-geometry hits
are recorded for reference only. Such a line is active in the scenario when it
was simulable before the study-area restriction (active / active_original); every other line is
inactive. Merged twins and excluded lines (e.g. 216 TEST HATTI) stay inactive.

Demand: scope_districts stays ["merkez", "turgutlu"] (merkez = Şehzadeler + Yunusemre). Stops
whose nearest-centre district disagrees with the boundary polygons get a stop_overrides
district: inside Şehzadeler/Yunusemre -> "merkez", inside Turgutlu -> "turgutlu", outside all
three -> the nearest out-of-scope centre, so demand starts and ends only inside the polygons.
"""

import argparse
import copy
import json
import os
import sys
import urllib.parse
import urllib.request
from datetime import date

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from sim import model
from sim.geo import haversine

DATA = os.path.join(ROOT, "data")
BOUNDARIES = os.path.join(DATA, "raw", "osm", "district_boundaries.json")
SCENARIO_NAME = "sehzadeler_yunusemre_turgutlu"
RELATIONS = {1822900: "sehzadeler", 3668268: "yunusemre", 1822902: "turgutlu"}
DEMAND_DISTRICT = {"sehzadeler": "merkez", "yunusemre": "merkez", "turgutlu": "turgutlu"}
OVERPASS = "https://overpass-api.de/api/interpreter"
MIN_STOPS = 3  # 2026-10-21 kullanıcı kararı: sınırı 1–2 durakla kesen hatlar (ör. 130) dahil edilmez


def load(name):
    with open(os.path.join(DATA, name), encoding="utf-8") as fh:
        return json.load(fh)


def refresh():
    query = "[out:json][timeout:90];rel(id:{});out geom;".format(",".join(map(str, RELATIONS)))
    req = urllib.request.Request(OVERPASS, data=urllib.parse.urlencode({"data": query}).encode(),
                                 headers={"User-Agent": "manisa-otobus-projesi/1.0"})
    with urllib.request.urlopen(req, timeout=150) as resp:
        payload = json.load(resp)
    if {e["id"] for e in payload.get("elements", [])} != set(RELATIONS):
        raise SystemExit("Overpass yanıtında üç ilçe sınırı yok; dosya değiştirilmedi")
    with open(BOUNDARIES, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False)


def rings(relation):
    """Chain the relation's way members into closed rings (outer and inner alike; even-odd test)."""
    parts = [[(p["lat"], p["lon"]) for p in m["geometry"]] for m in relation["members"]
             if m["type"] == "way" and m.get("role") in ("outer", "inner") and m.get("geometry")]
    out = []
    while parts:
        ring = parts.pop(0)
        while ring[0] != ring[-1]:
            for i, part in enumerate(parts):
                if part[0] == ring[-1]:
                    ring += part[1:]
                elif part[-1] == ring[-1]:
                    ring += part[::-1][1:]
                else:
                    continue
                parts.pop(i)
                break
            else:
                raise SystemExit("Açık sınır halkası: ilişki {}".format(relation["id"]))
        out.append(ring)
    return out


def inside(lat, lon, polygon):
    hit = False
    for ring in polygon:
        for (y1, x1), (y2, x2) in zip(ring, ring[1:]):
            if (y1 > lat) != (y2 > lat) and lon < x1 + (lat - y1) * (x2 - x1) / (y2 - y1):
                hit = not hit
    return hit


def district_of(lat, lon, polygons):
    for name, (bbox, polygon) in polygons.items():
        if bbox[0] <= lat <= bbox[1] and bbox[2] <= lon <= bbox[3] and inside(lat, lon, polygon):
            return name
    return None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--refresh", action="store_true", help="sınırları Overpass'tan yeniden indir")
    args = parser.parse_args()
    if args.refresh or not os.path.exists(BOUNDARIES):
        refresh()
    with open(BOUNDARIES, encoding="utf-8") as fh:
        osm = json.load(fh)
    polygons = {}
    for rel in osm["elements"]:
        polygon = rings(rel)
        pts = [p for ring in polygon for p in ring]
        bbox = (min(p[0] for p in pts), max(p[0] for p in pts), min(p[1] for p in pts), max(p[1] for p in pts))
        polygons[RELATIONS[rel["id"]]] = (bbox, polygon)

    stops = {s["id"]: s for s in load("stops.json")}
    lines = load("lines.json")
    settings = model.config()
    dm = settings["demand_model"]
    centers, scope = dm["district_centers"], dm["scope_districts"]

    stop_district = {sid: district_of(s["lat"], s["lon"], polygons) for sid, s in stops.items()}

    report = {"active": [], "newly_active": [], "deactivated": [], "inactive_passing": []}
    scenario_lines = []
    for line in lines:
        line = copy.deepcopy(line)
        line_stops = [sid for d in ("G", "D") for sid in (line["directions"].get(d) or [])]
        counts = {}
        for sid in line_stops:
            name = stop_district.get(sid)
            counts[name] = counts.get(name, 0) + 1
        geometry_hit = sorted({district_of(lat, lon, polygons) for d in ("G", "D")
                               for lat, lon in (line.get("geometry", {}).get(d) or [])} - {None})
        passes = sum(v for k, v in counts.items() if k) >= MIN_STOPS
        eligible = line.get("active_original", line["active"]) and "merged_into" not in line \
            and not (line.get("scope") or {}).get("excluded")
        was_active = line["active"]
        line["district_filter"] = {"source": "osm_admin_boundary", "passes": passes,
                                   "stops_by_district": {k: v for k, v in counts.items() if k},
                                   "stops_outside": counts.get(None, 0), "geometry_districts": geometry_hit}
        line["active"] = bool(passes and eligible)
        entry = "{} {}".format(line["id"], line["name"])
        if line["active"]:
            report["active"].append(entry)
            if not was_active:
                report["newly_active"].append(entry)
        else:
            if was_active:
                report["deactivated"].append(entry)
            if passes:
                report["inactive_passing"].append(entry)
        scenario_lines.append(line)

    overrides, override_counts = {}, {}
    for sid, s in stops.items():
        nearest = min(centers, key=lambda k: haversine(s["lat"], s["lon"], *centers[k]))
        polygon = stop_district[sid]
        if polygon:
            target = DEMAND_DISTRICT[polygon]
        elif nearest in scope:
            target = min((k for k in centers if k not in scope), key=lambda k: haversine(s["lat"], s["lon"], *centers[k]))
        else:
            continue
        if target != nearest:
            overrides[sid] = {"district": target}
            key = "{} -> {}".format(nearest, target)
            override_counts[key] = override_counts.get(key, 0) + 1

    params = copy.deepcopy(settings["defaults"])
    params["demand_model"] = {"stop_overrides": overrides,
                              "scope_note": "Senaryo {}: talep yalnızca OSM idari sınırlarına göre Şehzadeler, Yunusemre "
                                            "ve Turgutlu içindeki duraklarda başlar/biter (stop_overrides).".format(SCENARIO_NAME)}
    payload = {"name": SCENARIO_NAME, "lines": scenario_lines, "params": params, "schema_version": 2,
               "description": "Şehzadeler, Yunusemre ve Turgutlu ilçelerinden geçen hatlar (en az {} durağı OSM ilçe sınırı "
                              "içinde olanlar). scripts/build_district_scenario.py ile üretildi.".format(MIN_STOPS),
               "built_on": date.today().isoformat(),
               "boundary_source": {"file": "data/raw/osm/district_boundaries.json",
                                   "osm_relations": {str(k): v for k, v in RELATIONS.items()},
                                   "osm_base": osm.get("osm3s", {}).get("timestamp_osm_base")},
               "summary": {"active_lines": len(report["active"]), "newly_active": report["newly_active"],
                           "deactivated": report["deactivated"], "passing_but_not_simulable": report["inactive_passing"],
                           "stops_by_district": {k: sum(1 for v in stop_district.values() if v == k) for k in RELATIONS.values()},
                           "demand_overrides": override_counts}}

    from sim import validation
    validation.validate(scenario_lines, stops, params)
    os.makedirs(os.path.join(DATA, "scenarios"), exist_ok=True)
    with open(os.path.join(DATA, "scenarios", SCENARIO_NAME + ".json"), "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=1)
    print(json.dumps(payload["summary"], ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
