"""Check direction (G/D) quality for every active line in data/lines.json.

Run: python scripts/check_directions.py [--lines data/lines.json] [--stops data/stops.json]
                                       [--out data/direction_check.json]

Checks per active line (thresholds below):
  a) D present: G end ~ D start and D end ~ G start
  b) D/G stop-path length ratio
  c) consecutive-stop jumps above JUMP_KM
  d) empty road geometry per direction
  e) fewer than two stops
  f) the same stop repeated back to back (same id, or same name within DUP_NAME_M)
Nothing is modified; the result is a per-line status table (JSON) plus a short summary.
"""

import argparse
import json
import os
import sys
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from sim.geo import haversine

CENTER = (38.6140, 27.4290)    # same reference point as app.py / build_data.py
ENDPOINT_M = 1000              # (a) G/D terminal match tolerance
RATIO_RANGE = (0.67, 1.5)      # (b) acceptable D/G length ratio
JUMP_KM = 8.0                  # (c)
DUP_NAME_M = 30                # (f) same-name neighbours closer than this count as duplicates
LOOP_RATIO = 0.2               # end-to-end / path length below this: ring / loop line
ROUNDTRIP_RATIO = 0.5          # below this: list may already contain the return leg
SOURCES = ("verified", "unverified", "not_applicable", "inferred_twin", "inferred_reverse")   # directions_source values (fix_directions.py)


def spike(pts, ids, i):
    """Return the stop id on either side of jump i that sits far from both of its
    neighbours while those neighbours are close together (likely a bad coordinate)."""
    for k in (i + 1, i):
        if 0 < k < len(pts) - 1:
            around = haversine(*pts[k - 1], *pts[k]) + haversine(*pts[k], *pts[k + 1])
            if around > 3 * haversine(*pts[k - 1], *pts[k + 1]) + 2000:
                return ids[k]
    return None


def path_km(coords):
    return sum(haversine(*a, *b) for a, b in zip(coords, coords[1:])) / 1000


def check_line(line, stops):
    dirs = line.get("directions") or {}
    geom = line.get("geometry") or {}
    src = line.get("directions_source") or {}
    errors, warnings = [], []
    out = {"id": line["id"], "name": line.get("name"), "directions_source": src}
    coords = {}
    for di in ("G", "D"):
        ids = dirs.get(di) or []
        missing = [s for s in ids if s not in stops]
        if missing:
            errors.append(f"{di}: bilinmeyen durak kimliği ({len(missing)})")
        coords[di] = [(stops[s]["lat"], stops[s]["lon"]) for s in ids if s in stops]
        out[f"stops_{di}"] = len(ids)
        if ids and src.get(di) not in SOURCES:
            warnings.append(f"{di}: directions_source eksik/geçersiz")
    g, d = coords["G"], coords["D"]

    # (e)
    if len(g) < 2:
        errors.append("e: G yönünde 2'den az durak")
    if g:
        out["center_km"] = round(min(haversine(*CENTER, *p) for p in g) / 1000, 1)
    if len(g) >= 2:
        length = path_km(g)
        straight = haversine(*g[0], *g[-1]) / 1000
        ratio = straight / length if length else 0
        out.update(length_G_km=round(length, 2), end_to_end_G_km=round(straight, 2),
                   end_ratio_G=round(ratio, 3),
                   shape=("loop" if ratio < LOOP_RATIO else "roundtrip_suspect" if ratio < ROUNDTRIP_RATIO else "linear"))

    # (a), (b)
    if len(d) >= 2 and len(g) >= 2:
        gd = haversine(*g[-1], *d[0])
        dg = haversine(*d[-1], *g[0])
        out["endpoint_m"] = {"G_end__D_start": round(gd), "D_end__G_start": round(dg)}
        if gd > ENDPOINT_M or dg > ENDPOINT_M:
            errors.append(f"a: G/D uçları eşleşmiyor ({round(gd)} m / {round(dg)} m)")
        ratio = path_km(d) / path_km(g) if path_km(g) else 0
        out["length_ratio_D_G"] = round(ratio, 3)
        if not RATIO_RANGE[0] <= ratio <= RATIO_RANGE[1]:
            errors.append(f"b: D/G uzunluk oranı aralık dışı ({ratio:.2f})")
    elif len(g) >= 2:
        if out.get("shape") == "loop":
            out["no_D_reason"] = "halka hat: D beklenmez"
        else:
            warnings.append("D yönü yok")

    # (c), (d), (f)
    out["jumps"], out["consecutive_duplicates"] = [], []
    for di in ("G", "D"):
        ids = [s for s in (dirs.get(di) or []) if s in stops]
        if len(ids) < 2:
            continue
        pts = [(stops[s]["lat"], stops[s]["lon"]) for s in ids]
        for i, (a, b) in enumerate(zip(ids, ids[1:])):
            sa, sb = stops[a], stops[b]
            km = haversine(sa["lat"], sa["lon"], sb["lat"], sb["lon"]) / 1000
            if km > JUMP_KM:
                out["jumps"].append({"dir": di, "index": i, "from": sa["name"], "to": sb["name"],
                                     "from_id": a, "to_id": b, "km": round(km, 1),
                                     "spike_stop": spike(pts, ids, i)})
            if a == b:
                out["consecutive_duplicates"].append({"dir": di, "index": i, "kind": "same_id", "stop": sa["name"]})
            elif sa["name"] == sb["name"] and km * 1000 < DUP_NAME_M:
                out["consecutive_duplicates"].append({"dir": di, "index": i, "kind": "same_name_near", "stop": sa["name"]})
        if not (geom.get(di) or []):
            warnings.append(f"d: {di} yol geometrisi boş")
    spikes = [j for j in out["jumps"] if j["spike_stop"]]
    if spikes:
        errors.append(f"c: {len(spikes)} atlama uç değer duraktan (spike) kaynaklanıyor")
    if len(out["jumps"]) > len(spikes):
        warnings.append(f"c-long: {len(out['jumps']) - len(spikes)} ardışık durak arası > {JUMP_KM:g} km (uzun segment)")
    if any(x["kind"] == "same_id" for x in out["consecutive_duplicates"]):
        errors.append("f: aynı durak ardışık tekrar ediyor")
    elif out["consecutive_duplicates"]:
        warnings.append("f: aynı adlı yakın durak ardışık")

    if line.get("directions_inferred"):
        out["inferred_available"] = {k: (v.get("source") if isinstance(v, dict) else None)
                                     for k, v in line["directions_inferred"].items()}
    out["errors"], out["warnings"] = errors, warnings
    out["status"] = "error" if errors else "warn" if warnings else "ok"
    return out


def summarize(rows):
    def has(prefix):
        return sum(1 for r in rows if any(e.startswith(prefix) for e in r["errors"] + r["warnings"]))
    with_d = [r for r in rows if r.get("stops_D", 0) >= 2]
    return {
        "active_lines": len(rows),
        "status": dict(Counter(r["status"] for r in rows)),
        "with_D": len(with_d),
        "D_source": dict(Counter((r["directions_source"] or {}).get("D", "none") for r in rows)),
        "shape": dict(Counter(r.get("shape", "n/a") for r in rows)),
        "a_endpoint_mismatch": has("a:"),
        "b_length_ratio_out_of_range": has("b:"),
        "c_jump_lines": sum(1 for r in rows if r["jumps"]),
        "c_jump_lines_within_80km": sum(1 for r in rows if r["jumps"] and r.get("center_km", 999) <= 80),
        "c_spike_lines": has("c:"),
        "d_empty_geometry_G": sum(1 for r in rows if "d: G yol geometrisi boş" in r["warnings"]),
        "d_empty_geometry_D": sum(1 for r in rows if "d: D yol geometrisi boş" in r["warnings"]),
        "e_under_two_stops": has("e:"),
        "f_consecutive_duplicate_id": sum(1 for r in rows if any(x["kind"] == "same_id" for x in r["consecutive_duplicates"])),
        "f_consecutive_same_name": sum(1 for r in rows if any(x["kind"] == "same_name_near" for x in r["consecutive_duplicates"])),
        "no_D_non_loop": sum(1 for r in rows if "D yönü yok" in r["warnings"]),
        "inferred_D_available": sum(1 for r in rows if "D" in (r.get("inferred_available") or {})),
        "thresholds": {"endpoint_m": ENDPOINT_M, "ratio_range": RATIO_RANGE, "jump_km": JUMP_KM,
                       "dup_name_m": DUP_NAME_M, "loop_ratio": LOOP_RATIO, "roundtrip_ratio": ROUNDTRIP_RATIO},
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--lines", default=os.path.join(ROOT, "data", "lines.json"))
    ap.add_argument("--stops", default=os.path.join(ROOT, "data", "stops.json"))
    ap.add_argument("--out", default=os.path.join(ROOT, "data", "direction_check.json"))
    args = ap.parse_args()
    with open(args.lines, encoding="utf-8") as fh:
        lines = json.load(fh)
    with open(args.stops, encoding="utf-8") as fh:
        stops = {s["id"]: s for s in json.load(fh)}
    rows = [check_line(l, stops) for l in lines if l.get("active", True)]
    summary = summarize(rows)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump({"summary": summary, "lines": rows}, fh, ensure_ascii=False, indent=1)
        fh.write("\n")
    print(json.dumps({k: v for k, v in summary.items() if k != "thresholds"}, ensure_ascii=False, indent=1))
    print("Hata veren hatlar:", ", ".join(r["id"] for r in rows if r["status"] == "error") or "-")
    print("Yazıldı:", os.path.relpath(args.out, ROOT))


if __name__ == "__main__":
    main()
