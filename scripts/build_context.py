"""Rebuild separate demand context from existing OSM snapshots; never edits stop IDs."""
import collections
import json
from pathlib import Path
import sys
import xml.etree.ElementTree as ET
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sim.geo import SpatialGrid

ROOT = Path(__file__).resolve().parents[1]


def build():
    nodes, objects, bounds, timestamps = {}, {}, [], []
    files = sorted((ROOT / "data/raw/osm").glob("*.osm"))
    for path in files:
        tree = ET.parse(path).getroot()
        box = tree.find("bounds")
        if box is not None:
            bounds.append({k: float(v) for k, v in box.attrib.items()})
        for obj in tree:
            if obj.tag == "node":
                nodes[obj.attrib["id"]] = (float(obj.attrib["lat"]), float(obj.attrib["lon"]))
            if obj.tag in ("node", "way"):
                objects[(obj.tag, obj.attrib["id"])] = obj
                if "timestamp" in obj.attrib:
                    timestamps.append(obj.attrib["timestamp"])
    grid, counts = SpatialGrid(), collections.Counter()
    for (kind, oid), obj in objects.items():
        tags = {t.attrib["k"]: t.attrib["v"] for t in obj.findall("tag")}
        category = None
        if tags.get("amenity") in ("school", "kindergarten", "college"):
            category = "school"
        elif tags.get("amenity") == "university":
            category = "university"
        elif tags.get("amenity") in ("hospital", "clinic"):
            category = "hospital"
        elif tags.get("landuse") == "industrial" or tags.get("building") == "industrial":
            category = "industry"
        elif tags.get("shop") or tags.get("landuse") in ("retail", "commercial"):
            category = "commerce"
        elif tags.get("landuse") == "residential" or tags.get("building") in ("apartments", "house", "residential", "detached"):
            category = "housing"
        if not category:
            continue
        coords = [nodes[oid]] if kind == "node" else [nodes[n.attrib["ref"]] for n in obj.findall("nd") if n.attrib["ref"] in nodes]
        if not coords:
            continue
        lat = sum(c[0] for c in coords)/len(coords)
        lon = sum(c[1] for c in coords)/len(coords)
        grid.add(lat, lon, (kind, oid, category))
        counts[category] += 1
    stops = json.loads((ROOT / "data/stops.json").read_text(encoding="utf-8"))
    context = {}
    for stop in stops:
        lat, lon = stop["lat"], stop["lon"]
        inside = any(b["minlat"] <= lat <= b["maxlat"] and b["minlon"] <= lon <= b["maxlon"] for b in bounds)
        features = collections.Counter(v[2] for v, _ in grid.within_radius(lat, lon, 600))
        context[stop["id"]] = {"features": dict(features), "osm_extract_covered": inside,
                              "population": None, "population_source": None,
                              "status": "derived_osm" if features else "assumption_only"}
    output = {"schema_version": 2, "built_on": "2026-10-13", "radius_m": 600,
              "source_files": [str(p.relative_to(ROOT)).replace('\\', '/') for p in files],
              "source_download_date": "unknown (existing local snapshots)",
              "feature_timestamp_range": [min(timestamps), max(timestamps)] if timestamps else [],
              "bounds": bounds, "feature_counts": dict(counts),
              "stops_with_features": sum(bool(c["features"]) for c in context.values()),
              "note": "OSM nesne merkezlerinin 600 m çevresi; bina ve alan sayıları nüfus değildir. Eksik etiketler sıfır gerçek talep anlamına gelmez. Kapsam çoğunlukla merkez/Muradiye; poligon alanı ve bina kapasitesi kullanılmaz.",
              "stops": context}
    (ROOT / "data/demand_context.json").write_text(json.dumps(output, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in output.items() if k not in ("stops", "bounds")}, ensure_ascii=True))


if __name__ == "__main__":
    build()
