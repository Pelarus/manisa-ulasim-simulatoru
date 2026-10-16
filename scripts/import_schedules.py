"""Import MANULAŞ published departure times and derive per-line service hours, headways and fleet.

Run after scripts/fix_directions.py:   python scripts/import_schedules.py [--offline]

Source: the "Saatler" tab of https://www.manulas.com.tr/RouteList/Detail/<id>, one list per day
type (Hafta İçi / Cumartesi / Pazar). Raw times are stored in data/manulas_schedules.json;
--offline reuses that file instead of fetching.

What the source gives and what is derived (both recorded on each line under "schedule"):
- service_start / service_end: first / last weekday departure, clipped to the model day
  06:00-23:30 (sim/validation.py). Departures outside that window are counted, not used.
- headways (5 model periods, per direction): the published list has no direction. It is taken
  to hold the departures of both directions together (the share of departures with another one
  within 2 minutes is recorded as a hint), so
  headway = period length / (departures in the period / number of directions).
  The engine steps by headway, so sparse lines are approximated; the model's departure count
  per direction is recorded next to the published one.
- fleet: MANULAŞ does not publish fleet sizes. fleet = ceil(max over periods of model cycle time
  / headway), i.e. the buses needed to run that headway on the model's own cycle time.
  This is a derived value, still listed in "assumptions".
- timetable: the published lists themselves (weekday; weekend = Saturday), split alternately
  between G and D. sim/network.timetable_times() lets the engine run these exact departures
  while the line's headways equal timetable.basis_headways and no headway scenario is applied.
- Lines without published times get estimated headways: median departure count and service hours
  of scheduled lines in the same G-length tercile, evenly spaced (schedule.source =
  "estimated_from_similar_lines"); no timetable.
"""

import argparse
import html
import json
import math
import os
import re
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from sim import network
from sim.geo import haversine

DATA = os.path.join(ROOT, "data")
RAW = os.path.join(DATA, "manulas_schedules.json")
DAY_TITLES = {"weekday": "Hafta", "saturday": "Cumartesi", "sunday": "Pazar"}
MODEL_START, MODEL_END = 360, 1410
PAIR_MIN = 2


def fetch(url):
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "ManulasSimulator/1.0 (public schedule import)"})
            with urllib.request.urlopen(req, timeout=30) as res:
                return res.read().decode("utf-8")
        except Exception:
            if attempt == 2:
                raise
            time.sleep(1 + attempt)


def parse(page):
    i, j = page.find('id="tab-schedule"'), page.find('id="tab-info"')
    if i < 0:
        raise ValueError("Saatler sekmesi bulunamadı")
    out = {}
    for title, body in re.findall(r'<h3 class="schedule-title">(.*?)</h3>(.*?)(?=<h3 class="schedule-title"|\Z)',
                                  page[i:j], re.S):
        title = html.unescape(title)
        key = next((k for k, t in DAY_TITLES.items() if t in title), None)
        if key:
            out[key] = re.findall(r'schedule-time">\s*([0-9]{1,2}:[0-9]{2})\s*<', body)
    return out


def minutes(times):
    # Times before 04:00 belong to the previous service day (e.g. 00:30 after 23:45).
    vals = [int(h) * 60 + int(m) for h, m in (t.split(":") for t in times)]
    return sorted(v + 1440 if v < 240 else v for v in vals)


def derive(line, deps, stops):
    used = [t for t in deps if MODEL_START <= t <= MODEL_END - 1]
    if len(used) < 2:
        return None
    first, last = used[0], used[-1]
    n_dirs = sum(len(line["directions"].get(d) or []) >= 2 for d in ("G", "D")) or 1
    bounds = [MODEL_START] + network.PERIOD_START_MIN[1:] + [MODEL_END]
    headways = []
    for p in range(5):
        # Full period length: clipping to first/last departure collapses sparse periods to minutes.
        count = sum(bounds[p] <= t < bounds[p + 1] for t in used)
        headways.append(240 if count == 0 else round(min(240, max(1, (bounds[p + 1] - bounds[p]) / (count / n_dirs))), 1))
    line["service_start"], line["service_end"] = network.hhmm_of(first), network.hhmm_of(min(MODEL_END, last + 1))
    line["headways"] = headways
    probe = dict(line, fleet=1)
    line["fleet"] = max(1, max(math.ceil(network.cycle_time(probe, stops, p) / headways[p]) for p in range(5)
                               if headways[p] < 240) if any(h < 240 for h in headways) else 1)
    model_deps, t = 0, first
    while t < min(MODEL_END, last + 1):
        model_deps += 1
        t += headways[network.period_index(t)]
    paired = sum(any(0 < abs(a - b) <= PAIR_MIN for b in used) for a in used) / len(used)
    return {"source": "manulas_saatler_hafta_ici", "source_url": line["source_url"],
            "weekday_departures": len(deps), "used_departures": len(used),
            "outside_model_day": len(deps) - len(used),
            "first_departure": network.hhmm_of(deps[0] % 1440), "last_departure": network.hhmm_of(deps[-1] % 1440),
            "directions_in_list": n_dirs, "model_departures_per_direction": model_deps,
            "published_departures_per_direction": round(len(used) / n_dirs, 1), "paired_within_2min_share": round(paired, 2),
            "assumption": "Yayımlanan liste iki yönün kalkışlarını birlikte içeriyor sayıldı; "
                          "yön başına aralık = dönem süresi / (kalkış sayısı / {})".format(n_dirs),
            "fleet_method": "ceil(max(model çevrim süresi / aralık)); MANULAŞ filo yayımlamıyor"}


def split(times, line):
    """Alternate the combined list between directions (assumption: both termini interleaved)."""
    used = [t for t in times if MODEL_START <= t <= MODEL_END - 1]
    if len(line["directions"].get("D") or []) < 2:
        return {"G": used}
    return {"G": used[0::2], "D": used[1::2]}


def g_length_km(line, stops):
    pts = [(stops[s]["lat"], stops[s]["lon"]) for s in line["directions"]["G"]]
    return sum(haversine(*a, *b) for a, b in zip(pts, pts[1:])) / 1000


def median(values):
    v = sorted(values)
    return v[len(v) // 2] if len(v) % 2 else (v[len(v) // 2 - 1] + v[len(v) // 2]) / 2


def estimate(line, scheduled, stops):
    """Lines without published times: departures and service hours = medians of scheduled lines of
    similar G length (same tercile), spread evenly. A derived estimate, labelled as such."""
    lengths = sorted(g_length_km(l, stops) for l in scheduled)
    cuts = [lengths[len(lengths) // 3], lengths[2 * len(lengths) // 3]]
    group = lambda km: 0 if km < cuts[0] else 1 if km < cuts[1] else 2
    mine = group(g_length_km(line, stops))
    peers = [l for l in scheduled if group(g_length_km(l, stops)) == mine]
    count = max(2, round(median([l["schedule"]["used_departures"] for l in peers])))
    first = network.minute_of(median_hhmm([l["service_start"] for l in peers]))
    last = network.minute_of(median_hhmm([l["service_end"] for l in peers])) - 1
    step = (last - first) / (count - 1)
    info = derive(line, [round(first + i * step) for i in range(count)], stops)
    info.update(source="estimated_from_similar_lines", source_url=None,
                peers=[l["id"] for l in peers], length_group_km=[round(c, 1) for c in cuts],
                assumption="MANULAŞ'ta saat yok; benzer uzunluktaki saatli hatların medyan kalkış sayısı "
                           "({}) ve medyan hizmet saatleri, eşit aralıklı".format(count))
    for key in ("first_departure", "last_departure", "paired_within_2min_share"):
        info.pop(key)
    return info


def median_hhmm(values):
    return network.hhmm_of(round(median([network.minute_of(v) for v in values])))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--offline", action="store_true", help="reuse data/manulas_schedules.json")
    args = ap.parse_args()
    with open(os.path.join(DATA, "lines.json"), encoding="utf-8") as fh:
        lines = json.load(fh)
    with open(os.path.join(DATA, "stops.json"), encoding="utf-8") as fh:
        stops = {s["id"]: s for s in json.load(fh)}

    if args.offline:
        with open(RAW, encoding="utf-8") as fh:
            raw = json.load(fh)
    else:
        def work(line):
            try:
                return line["id"], {"source_url": line["source_url"], **parse(fetch(line["source_url"]))}
            except Exception as e:
                return line["id"], {"source_url": line["source_url"], "error": str(e)}
        with ThreadPoolExecutor(4) as pool:
            raw = {"fetched": date.today().isoformat(), "lines": dict(pool.map(work, lines))}
        with open(RAW, "w", encoding="utf-8") as fh:
            json.dump(raw, fh, ensure_ascii=False, indent=1)
            fh.write("\n")

    report = {"applied": [], "estimated": [], "fetch_errors": []}
    missing = []
    for line in lines:
        entry = raw["lines"].get(line["id"], {})
        if entry.get("error"):
            report["fetch_errors"].append(line["id"])
        # Restore pre-import values so reruns start from the same state.
        if "schedule" in line:
            line.update(line["schedule"].pop("replaced"))
            line.pop("schedule")
            line.pop("timetable", None)
            line["assumptions"] = line.pop("assumptions_before_schedule")
        if not line.get("active"):
            continue
        before = {k: line[k] for k in ("service_start", "service_end", "headways", "fleet")}
        info = derive(line, minutes(entry.get("weekday") or []), stops)
        if not info:
            missing.append((line, before))
            continue
        line["timetable"] = {"basis_headways": list(line["headways"]),
                             "weekday": split(minutes(entry["weekday"]), line),
                             "weekend": split(minutes(entry.get("saturday") or []), line),
                             "source": line["source_url"],
                             "assumption": "Yön ayrımsız liste sırayla G ve D'ye dağıtıldı; hafta sonu = cumartesi listesi"}
        info["replaced"] = before
        line["schedule"] = info
        line["assumptions_before_schedule"] = line["assumptions"]
        line["assumptions"] = [a for a in line["assumptions"] if a not in ("service_start", "service_end", "headways")]
        line["assumptions"] += ["headways_direction_split", "fleet_derived"]
        report["applied"].append(line["id"])

    scheduled = [l for l in lines if l.get("timetable")]
    for line, before in missing:
        info = estimate(line, scheduled, stops)
        info["replaced"] = before
        line["schedule"] = info
        line["assumptions_before_schedule"] = line["assumptions"]
        line["assumptions"] = line["assumptions"] + ["headways_estimated", "fleet_derived"]
        report["estimated"].append(line["id"])

    with open(os.path.join(DATA, "lines.json"), "w", encoding="utf-8") as fh:
        json.dump(lines, fh, ensure_ascii=False, indent=1)
        fh.write("\n")
    print(json.dumps({k: (len(v), v) for k, v in report.items()}, ensure_ascii=False))


if __name__ == "__main__":
    main()
