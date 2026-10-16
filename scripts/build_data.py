import json
import math
import os
import random
import re
import sys

import openpyxl

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from sim import geo, network

RAW = os.path.join(ROOT, "data", "raw")
OUT = os.path.join(ROOT, "data")

SCOPE = (38.45, 38.95, 27.10, 27.70)
CENTER = (38.6140, 27.4290)
SNAP_LINE_M = 60.0
SNAP_MONTAJ_M = 40.0
SNAP_GUZERGAH_M = 40.0

COLORS = [
    "#e6194b", "#3cb44b", "#ffe119", "#4363d8", "#f58231",
    "#911eb4", "#46f0f0", "#f032e6", "#bcf60c", "#fabebe",
    "#008080", "#e6beff", "#9a6324", "#fffac8", "#800000",
    "#aaffc3", "#808000", "#ffd8b1", "#000075", "#808080",
]

TAG_RULES = {
    "hastane": (["HASTANE", "HAST.", "SAGLIK", "DIYALIZ"], 6),
    "universite": (["CBU", "C.B.U", "MCBU", "UNIVERSITE", "FAKULTE", "KAMPUS"], 6),
    "terminal": (["TERMINAL", "GAR", "ISTASYON", "OTOGAR"], 5),
    "sanayi": (["OSB", "ORGANIZE", "SANAYI", "VIESSMAN", "MONDI"], 7),
    "okul": (["OKUL", "LISE", "I.O.O", "IOO", "ILKOKUL", "ORTAOKUL"], 3),
    "alisveris": (["AVM", "ALISVERIS", "MIGROS", "CARSI", "PAZAR"], 4),
    "kamu": (["HUKUMET", "ADLIYE", "BELEDIYE", "VALILIK", "MUDURLUGU"], 4),
    "merkez": (["ULUPARK", "MEYDAN", "SULTAN", "CUMHURIYET"], 4),
}

SOURCES = [
    {"name": "Duraklar (duraklar.xlsx)", "url": "https://acikveri.manisa.bel.tr/dataset/duraklar"},
    {"name": "2025 Yılı Merkez İlçeler Durak Yerleri (merkez_2025.kml)", "url": "https://acikveri.manisa.bel.tr/dataset/2025-yili-merkez-ilceler-durak-yerleri"},
    {"name": "Şehzadeler Montajı Yapılan Durakların Listesi", "url": "https://acikveri.manisa.bel.tr/dataset/sehzadeler-montaji-yapilan-duraklarin-listesi"},
    {"name": "Yunusemre Montajı Yapılan Durakların Listesi", "url": "https://acikveri.manisa.bel.tr/dataset/yunusemre-montaji-yapilan-duraklarin-listesi"},
    {"name": "Şehzadeler Güzergah Bazında Duraklar", "url": "https://acikveri.manisa.bel.tr/dataset/sehzadeler-guzergah-bazinda-duraklar"},
    {"name": "Yunusemre Güzergah Bazında Duraklar", "url": "https://acikveri.manisa.bel.tr/dataset/yunusemre-guzergah-bazinda-duraklar"},
]


def norm_text(s):
    s = s.replace("İ", "I").replace("ı", "I")
    s = s.upper()
    s = s.replace("Ç", "C").replace("Ğ", "G").replace("Ö", "O").replace("Ş", "S").replace("Ü", "U")
    return s


def make_stop(sid, name, lat, lon, source):
    return {
        "id": sid,
        "name": name,
        "lat": lat,
        "lon": lon,
        "source": source,
        "shelter": False,
        "shelter_date": None,
        "shelter_type": None,
        "weight_gen": 1.0,
        "weight_att": 1.0,
        "tags": [],
    }


def kml_placemarks(path):
    src = open(path, encoding="utf-8").read()
    out = []
    for block in re.findall(r"<Placemark.*?</Placemark>", src, re.S):
        m = re.search(r"<name>(.*?)</name>", block, re.S)
        c = re.search(r"<coordinates>\s*([-\d.]+),([-\d.]+)", block)
        name = m.group(1).strip() if m else ""
        if c is not None:
            out.append((name, float(c.group(2)), float(c.group(1))))
    return out


def parse_line_name(name):
    m = re.search(r"h(\d+)([gd])-(\d+)", name, re.I)
    if m:
        return m.group(1), ("G" if m.group(2).lower() == "g" else "D"), int(m.group(3))
    m = re.search(r"h(\d+)-([gd])(\d+)", name, re.I)
    if m:
        return m.group(1), ("G" if m.group(2).lower() == "g" else "D"), int(m.group(3))
    m = re.search(r"NCN\(yh([gd])-(\d+)\)", name, re.I)
    if m:
        return "112", ("G" if m.group(1).lower() == "g" else "D"), int(m.group(2))
    return None


def parse_dms(s):
    nums = [float(x.replace(",", ".")) for x in re.findall(r"\d+(?:[.,]\d+)?", s)]
    if len(nums) == 6:
        lat = nums[0] + nums[1] / 60.0 + nums[2] / 3600.0
        lon = nums[3] + nums[4] / 60.0 + nums[5] / 3600.0
    elif len(nums) == 4:
        lat = nums[0] + nums[1] / 60.0
        lon = nums[2] + nums[3] / 60.0
    elif len(nums) == 2:
        lat, lon = nums[0], nums[1]
    else:
        return None
    if "G" in s or "B" in s or "güney" in s.lower():
        pass
    return lat, lon


def main():
    rng = random.Random(42)
    report = {
        "master_total": 0,
        "master_in_scope": 0,
        "montaj": {
            "Şehzadeler": {"rows": 0, "parsed": 0, "matched_master": 0, "added_new": 0},
            "Yunusemre": {"rows": 0, "parsed": 0, "matched_master": 0, "added_new": 0},
        },
        "guzergah": {
            "Şehzadeler": {"points": 0, "matched": 0, "added_new": 0},
            "Yunusemre": {"points": 0, "matched": 0, "added_new": 0},
        },
        "lines": {"count": 0, "route_points": 0, "snapped": 0, "created": 0, "skipped": []},
        "stops_total": 0,
        "new_stops": [],
        "sources": SOURCES,
        "fabricated": [
            "Yolcu talebi (saatlik profil + çekim modeli)",
            "Filo büyüklükleri",
            "Sefer aralıkları",
            "Hat isimleri (uç durak adlarından)",
            "Seyahat hızları",
        ],
    }

    stops = {}
    master_all = []
    wb = openpyxl.load_workbook(os.path.join(RAW, "duraklar.xlsx"), read_only=True)
    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    master_total = 0
    master_in_scope = 0
    for row in rows[3:]:
        sid = row[0]
        name = row[1]
        lat = row[3]
        lon = row[4]
        if sid is None or name is None:
            continue
        try:
            lat = float(lat)
            lon = float(lon)
        except (TypeError, ValueError):
            continue
        master_total += 1
        master_all.append((sid, name, lat, lon))
        if SCOPE[0] <= lat <= SCOPE[1] and SCOPE[2] <= lon <= SCOPE[3]:
            stops[sid] = make_stop(sid, name, lat, lon, "master")
            master_in_scope += 1
    report["master_total"] = master_total
    report["master_in_scope"] = master_in_scope

    master_names = {}
    for sid, name, lat, lon in master_all:
        master_names[sid] = name
    master_by_id = master_names

    master_grid = geo.SpatialGrid()
    for sid, name, lat, lon in master_all:
        master_grid.add(lat, lon, sid)

    kml_points = kml_placemarks(os.path.join(RAW, "merkez_2025.kml"))
    line_points = {}
    file_order = 0
    for name, lat, lon in kml_points:
        parsed = parse_line_name(name)
        if parsed is None:
            report["lines"]["skipped"].append(name)
            continue
        lid, direction, seq = parsed
        line_points.setdefault((lid, direction), []).append((seq, file_order, name, lat, lon))
        file_order += 1

    route_stops = {}
    for (lid, direction), pts in line_points.items():
        pts.sort(key=lambda x: (x[0], x[1]))
        seqs = set()
        ordered = []
        for seq, order, name, lat, lon in pts:
            if seq in seqs:
                continue
            seqs.add(seq)
            ordered.append((seq, name, lat, lon))
        route_stops.setdefault(lid, {}).setdefault(direction, []).extend(ordered)

    line_meta = {}
    for lid, directions in route_stops.items():
        dmap = {}
        for direction, pts in directions.items():
            ids = []
            for seq, name, lat, lon in pts:
                snapped = master_grid.nearest(lat, lon, SNAP_LINE_M, set(stops.keys()))[0]
                if snapped is not None:
                    report["lines"]["snapped"] += 1
                    sid = snapped
                else:
                    report["lines"]["created"] += 1
                    sid = "H_{}{}_{}".format(lid, direction, seq)
                    nm = "Hat Noktası {}{}_{}".format(lid, direction, seq)
                    near, _ = master_grid.nearest(lat, lon, 60000.0)
                    if near is not None:
                        nm = master_by_id[near] + " (hat noktası)"
                    stops[sid] = make_stop(sid, nm, lat, lon, "hat")
                    report["new_stops"].append({"id": sid, "name": nm, "source": "hat"})
                if not ids or ids[-1] != sid:
                    ids.append(sid)
            dmap[direction] = ids
        line_meta[lid] = dmap

    montaj_files = [
        ("Şehzadeler", "S", os.path.join(RAW, "sehzadeler_montaj_liste.xlsx")),
        ("Yunusemre", "Y", os.path.join(RAW, "yunusemre_montaj_liste.xlsx")),
    ]
    montaj_stops = []
    for district, initial, path in montaj_files:
        rec = report["montaj"][district]
        wb = openpyxl.load_workbook(path, read_only=True)
        ws = wb["Sayfa1"]
        rows = list(ws.iter_rows(values_only=True))
        rec["rows"] = len(rows) - 1
        for row in rows[1:]:
            sira = row[0]
            tarih = row[1]
            mahalle = row[3]
            mevki = row[4]
            coord = row[5]
            shelter_type = row[6]
            if coord is None:
                continue
            parsed = parse_dms(str(coord))
            if parsed is None:
                continue
            rec["parsed"] += 1
            lat, lon = parsed
            date_str = tarih.strftime("%Y-%m-%d") if hasattr(tarih, "strftime") else None
            near = master_grid.nearest(lat, lon, SNAP_MONTAJ_M, set(stops.keys()))[0]
            if near is not None:
                st = stops[near]
                st["shelter"] = True
                st["shelter_date"] = date_str
                st["shelter_type"] = shelter_type if shelter_type else None
                rec["matched_master"] += 1
                continue
            dup = False
            for (slat, slon, sid) in montaj_stops:
                if geo.haversine(lat, lon, slat, slon) < 15.0:
                    dup = True
                    break
            if dup:
                continue
            name = str(mahalle) if mahalle else "Montaj Durağı"
            if mevki:
                name = "{} - {}".format(name, mevki)
            sid = "M_{}_{}".format(initial, sira)
            stops[sid] = make_stop(sid, name, lat, lon, "montaj")
            s = stops[sid]
            s["shelter"] = True
            s["shelter_date"] = date_str
            s["shelter_type"] = shelter_type if shelter_type else None
            montaj_stops.append((lat, lon, sid))
            rec["added_new"] += 1
            report["new_stops"].append({"id": sid, "name": name, "source": "montaj"})

    guzergah_files = [
        ("Şehzadeler", os.path.join(RAW, "sehzadeler_guzergah", "doc.kml")),
        ("Yunusemre", os.path.join(RAW, "yunusemre_guzergah", "doc.kml")),
    ]
    for district, path in guzergah_files:
        rec = report["guzergah"][district]
        all_grid = geo.SpatialGrid()
        for sid in stops:
            s = stops[sid]
            all_grid.add(s["lat"], s["lon"], sid)
        points = [p for p in kml_placemarks(path) if re.match(r"^d\d+$", p[0])]
        rec["points"] = len(points)
        for name, lat, lon in points:
            near = all_grid.nearest(lat, lon, SNAP_GUZERGAH_M, set(stops.keys()))[0]
            if near is not None:
                rec["matched"] += 1
            else:
                sid = "G_{}_{}".format("S" if district == "Şehzadeler" else "Y", name)
                nm = "Güzergah durağı {} ({})".format(name, district)
                stops[sid] = make_stop(sid, nm, lat, lon, "guzergah")
                rec["added_new"] += 1
                report["new_stops"].append({"id": sid, "name": nm, "source": "guzergah"})
                all_grid.add(lat, lon, sid)

    for s in stops.values():
        n = norm_text(s["name"])
        nn = n.replace(".", "")
        tags = []
        att = 1.0
        for tag, (kws, val) in TAG_RULES.items():
            hit = False
            for kw in kws:
                kwu = norm_text(kw)
                if kwu in n or kwu.replace(".", "") in nn:
                    hit = True
                    break
            if hit:
                tags.append(tag)
                att += val
        s["tags"] = tags
        s["weight_att"] = att
        d_km = geo.haversine(s["lat"], s["lon"], CENTER[0], CENTER[1]) / 1000.0
        if "sanayi" in tags:
            s["weight_gen"] = 0.3
        else:
            s["weight_gen"] = round(0.6 + 2.4 * math.exp(-d_km / 4.0) + rng.uniform(0, 0.8), 4)

    lines = []
    all_lids = sorted(line_meta.keys(), key=lambda x: int(x) if x.isdigit() else 0)
    importances = []
    for lid in all_lids:
        dmap = line_meta[lid]
        g = dmap.get("G", [])
        if len(g) < 2:
            continue
        uniq = set(g + dmap.get("D", []))
        imp = sum(stops[u]["weight_att"] + stops[u]["weight_gen"] for u in uniq)
        importances.append((lid, imp))
    importances.sort(key=lambda x: -x[1])
    n_lines = len(importances)
    peak_choice = {}
    for i, (lid, imp) in enumerate(importances):
        if n_lines == 0:
            shard = 2
        else:
            shard = 0 if i < n_lines / 3.0 else (1 if i < 2.0 * n_lines / 3.0 else 2)
        if shard == 0:
            peak_choice[lid] = rng.choice([8, 10])
        elif shard == 1:
            peak_choice[lid] = rng.choice([12, 15])
        else:
            peak_choice[lid] = 20

    for idx, lid in enumerate(all_lids):
        dmap = line_meta[lid]
        g = dmap.get("G", [])
        if len(g) < 2:
            continue
        name = "{} - {}".format(stops[g[0]]["name"], stops[g[-1]]["name"])
        cycle_peak = network.cycle_time(
            {"id": str(lid), "directions": {"G": g, "D": dmap.get("D", [])}, "layover_min": 5},
            stops,
            1,
        )
        peak = peak_choice.get(lid, 15)
        headways = [
            max(5, min(2 * peak, 30)),
            peak,
            max(5, int(round(1.5 * peak))),
            peak,
            max(5, min(2 * peak, 30)),
        ]
        fleet = max(1, int(math.ceil(cycle_peak / peak)) + rng.choice([-2, -1, 0, 0, 1, 2]))
        lines.append(
            {
                "id": str(lid),
                "name": name,
                "color": COLORS[idx % len(COLORS)],
                "fleet": fleet,
                "capacity": 90,
                "layover_min": 5,
                "service_start": "06:00",
                "service_end": "23:30",
                "headways": headways,
                "directions": {"G": g, "D": dmap.get("D", [])},
                "active": True,
                "custom": False,
            }
        )

    report["lines"]["count"] = len(lines)
    report["lines"]["route_points"] = sum(
        len(l["directions"]["G"]) + len(l["directions"]["D"]) for l in lines
    )
    report["stops_total"] = len(stops)

    os.makedirs(OUT, exist_ok=True)
    json.dump(list(stops.values()), open(os.path.join(OUT, "stops.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    json.dump(lines, open(os.path.join(OUT, "lines.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    json.dump(report, open(os.path.join(OUT, "data_report.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    osm_dir = os.path.join(RAW, "osm")
    osm_report = None
    if all(os.path.isfile(os.path.join(osm_dir, "map_{}.osm".format(i))) for i in range(1, 8)):
        from import_osm_line21 import apply_osm_line21
        osm_report = apply_osm_line21()
        print("OSM hat 21: G={} D={} durak, {} yeni durak".format(
            osm_report["platforms_per_direction"]["G"],
            osm_report["platforms_per_direction"]["D"],
            osm_report["new_stops"],
        ))

    print("master okunamayan/satır toplamı: {} (kapsamda: {})".format(master_total, master_in_scope))
    osm_count = osm_report["new_stops"] if osm_report else 0
    print("durak toplam: {} (kaynak: master={} montaj={} guzergah={} hat={} osm={})".format(
        len(stops) + osm_count,
        sum(1 for s in stops.values() if s["source"] == "master"),
        sum(1 for s in stops.values() if s["source"] == "montaj"),
        sum(1 for s in stops.values() if s["source"] == "guzergah"),
        sum(1 for s in stops.values() if s["source"] == "hat"),
        osm_count,
    ))
    print("hat sayısı: {} (skipped: {})".format(
        len(lines) + (1 if osm_report else 0), len(report["lines"]["skipped"])
    ))
    for l in lines:
        print("  hat {}: G={} D={} yön durakları, filo={}, headway={}".format(
            l["id"], len(l["directions"]["G"]), len(l["directions"]["D"]), l["fleet"], l["headways"]
        ))
    if osm_report:
        print("  hat 21: G={} D={} yön durakları (OSM)".format(
            osm_report["platforms_per_direction"]["G"],
            osm_report["platforms_per_direction"]["D"],
        ))
    print("montaj: Şehzadeler {} / Yunusemre {}".format(
        report["montaj"]["Şehzadeler"], report["montaj"]["Yunusemre"]
    ))
    print("güzergah: Şehzadeler {} / Yunusemre {}".format(
        report["guzergah"]["Şehzadeler"], report["guzergah"]["Yunusemre"]
    ))
    print("shelter'lı durak: {}".format(sum(1 for s in stops.values() if s["shelter"])))


if __name__ == "__main__":
    main()
