"""Import the two OSM route relations for Manisa bus 21 into the base scenario.

Run after build_data.py. The seven source extracts live in data/raw/osm.
OSM node IDs and municipal stop codes are different identifiers.
"""

import json
import math
import os
import sys
import xml.etree.ElementTree as ET

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from sim import geo, network

DATA = os.path.join(ROOT, "data")
RAW = os.path.join(DATA, "raw", "osm")
RELATIONS = {"G": "15757217", "D": "18387030"}


def read_osm(paths):
    nodes, ways, relations = {}, {}, {}
    for path in paths:
        for _, elem in ET.iterparse(path, events=("end",)):
            if elem.tag == "node":
                key = elem.get("id")
                version = int(elem.get("version", "0"))
                if key not in nodes or version >= nodes[key]["version"]:
                    nodes[key] = {
                        "version": version,
                        "lat": float(elem.get("lat")),
                        "lon": float(elem.get("lon")),
                        "tags": {tag.get("k"): tag.get("v") for tag in elem.findall("tag")},
                    }
            elif elem.tag == "way":
                key = elem.get("id")
                version = int(elem.get("version", "0"))
                if key not in ways or version >= ways[key]["version"]:
                    ways[key] = {
                        "version": version,
                        "nodes": [node.get("ref") for node in elem.findall("nd")],
                    }
            elif elem.tag == "relation":
                tags = {tag.get("k"): tag.get("v") for tag in elem.findall("tag")}
                key = elem.get("id")
                if key in RELATIONS.values() and tags.get("route") == "bus" and tags.get("ref") == "21":
                    version = int(elem.get("version", "0"))
                    if key not in relations or version >= relations[key]["version"]:
                        relations[key] = {
                            "version": version,
                            "tags": tags,
                            "members": [
                                (member.get("type"), member.get("ref"), member.get("role"))
                                for member in elem.findall("member")
                            ],
                        }
            else:
                continue
            elem.clear()
    missing = set(RELATIONS.values()) - set(relations)
    if missing:
        raise ValueError("OSM 21 route relations missing: " + ", ".join(sorted(missing)))
    return nodes, ways, relations


def make_stop(node_id, node):
    tags = node["tags"]
    stop = {
        "id": "osm:n:" + node_id,
        "name": tags.get("name") or "OSM durağı " + node_id,
        "lat": node["lat"],
        "lon": node["lon"],
        "source": "osm",
        "osm_node_id": node_id,
        "shelter": tags.get("shelter") == "yes",
        "shelter_date": None,
        "shelter_type": None,
        "weight_gen": 1.0,
        "weight_att": 1.0,
        "tags": [],
    }
    if tags.get("ref"):
        stop["stop_code"] = tags["ref"]
    return stop


def apply_osm_line21():
    paths = [os.path.join(RAW, "map_{}.osm".format(i)) for i in range(1, 8)]
    if not all(os.path.isfile(path) for path in paths):
        raise FileNotFoundError("Seven OSM extracts are required in data/raw/osm")

    with open(os.path.join(DATA, "stops.json"), encoding="utf-8") as fh:
        base_stops = json.load(fh)
    with open(os.path.join(DATA, "lines.json"), encoding="utf-8") as fh:
        base_lines = json.load(fh)
    with open(os.path.join(DATA, "data_report.json"), encoding="utf-8") as fh:
        report = json.load(fh)

    # Idempotent reruns: discard this import's previous stops and line.
    base_stops = [s for s in base_stops if s.get("source") != "osm"]
    base_lines = [line for line in base_lines if str(line["id"]) != "21"]
    stops_by_id = {s["id"]: s for s in base_stops}
    osm_stops = {}
    nodes, ways, relations = read_osm(paths)
    directions, geometry = {}, {}
    matched_codes = set()

    for direction, relation_id in RELATIONS.items():
        members = relations[relation_id]["members"]
        stop_ids = []
        segments = []
        for kind, ref, role in members:
            if kind == "node" and role and role.startswith("platform"):
                if ref not in nodes:
                    raise ValueError("OSM platform node missing: " + ref)
                node = nodes[ref]
                code = node["tags"].get("ref")
                sid = "osm:n:" + ref
                if code in stops_by_id:
                    candidate = stops_by_id[code]
                    distance = geo.haversine(
                        candidate["lat"], candidate["lon"], node["lat"], node["lon"]
                    )
                    if distance <= 100:
                        sid = code
                        matched_codes.add(code)
                if sid.startswith("osm:n:"):
                    osm_stops[sid] = make_stop(ref, node)
                stop_ids.append(sid)
            elif kind == "way":
                if ref not in ways:
                    raise ValueError("OSM route way missing: " + ref)
                coordinates = []
                for node_id in ways[ref]["nodes"]:
                    if node_id not in nodes:
                        raise ValueError("OSM route way node missing: " + node_id)
                    node = nodes[node_id]
                    coordinates.append([node["lat"], node["lon"]])
                if len(coordinates) >= 2:
                    segments.append(coordinates)
        if len(stop_ids) != 47:
            raise ValueError("Expected 47 OSM platforms for direction {}, found {}".format(
                direction, len(stop_ids)
            ))
        directions[direction] = stop_ids
        geometry[direction] = segments

    all_stops = base_stops + list(osm_stops.values())
    stop_index = {s["id"]: s for s in all_stops}
    line = {
        "id": "21",
        "name": "Terminal Manisa - CBÜ Muradiye Kampüsü",
        "color": relations[RELATIONS["G"]]["tags"].get("colour", "#06C73D"),
        "fleet": 1,
        "capacity": 90,
        "layover_min": 5,
        "service_start": "06:00",
        "service_end": "23:30",
        "headways": [20, 10, 15, 10, 20],
        "directions": directions,
        "geometry": geometry,
        "source": "osm",
        "osm_relation_ids": RELATIONS,
        "osm_opening_hours": {
            direction: relations[relation_id]["tags"].get("opening_hours")
            for direction, relation_id in RELATIONS.items()
        },
        "active": True,
        "custom": False,
    }
    line["fleet"] = max(1, math.ceil(network.cycle_time(line, stop_index, 1) / 10))
    all_lines = base_lines + [line]
    report["lines"]["count"] = len(all_lines)
    report["lines"]["route_points"] = sum(
        len(l["directions"].get("G", [])) + len(l["directions"].get("D", []))
        for l in all_lines
    )
    report["stops_total"] = len(all_stops)
    report["new_stops"] = [
        stop for stop in report.get("new_stops", []) if stop.get("source") != "osm"
    ] + [
        {"id": stop["id"], "name": stop["name"], "source": "osm"}
        for stop in osm_stops.values()
    ]
    report["sources"] = [
        source for source in report.get("sources", [])
        if source.get("name") != "OpenStreetMap 21 rota ilişkileri"
    ] + [{
        "name": "OpenStreetMap 21 rota ilişkileri",
        "url": "https://www.openstreetmap.org/copyright",
    }]
    report["osm_line_21"] = {
        "source_files": [os.path.relpath(path, ROOT).replace("\\", "/") for path in paths],
        "relation_ids": RELATIONS,
        "platforms_per_direction": {d: len(ids) for d, ids in directions.items()},
        "road_ways_per_direction": {d: len(parts) for d, parts in geometry.items()},
        "new_stops": len(osm_stops),
        "matched_stop_codes": len(matched_codes),
        "note": "OSM güzergâhı esas alındı; filo, sefer aralıkları ve uygulamadaki ortak hizmet saatleri simülasyon varsayımıdır.",
    }
    for name, value in (
        ("stops.json", all_stops),
        ("lines.json", all_lines),
        ("data_report.json", report),
    ):
        with open(os.path.join(DATA, name), "w", encoding="utf-8") as fh:
            json.dump(value, fh, ensure_ascii=False, indent=1)
            fh.write("\n")
    return report["osm_line_21"]


if __name__ == "__main__":
    print(json.dumps(apply_osm_line21(), ensure_ascii=False, indent=2))
