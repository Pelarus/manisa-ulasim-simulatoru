import json, os, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from sim import engine, optimizer
os.chdir(os.path.join(os.path.dirname(__file__), ".."))
stops = {s["id"]: s for s in json.load(open("data/stops.json", encoding="utf-8"))}
lines = json.load(open("data/lines.json", encoding="utf-8"))
t = time.time()
r = engine.simulate(stops, lines, {})
print("sure", round(time.time() - t, 1), "s")
print(r["kpi"])
print("max kuyruk duragi:", stops.get(r["kpi"]["max_queue_stop"], {}).get("name"))
print("queue uzunluklari", {len(v["queue"]) for v in r["stops"].values()}, len(r["times"]))
for l in r["lines"]:
    print(l["id"], l["fleet"], l["boardings"], l["peak_load"], l["departures_made"], "/", l["departures_planned"], l["avg_dispatch_delay_min"])
if "--opt" in sys.argv:
    for mode in ("global", "limited", "line"):
        t = time.time()
        o = optimizer.optimize(stops, lines, {}, mode, 2)
        print(mode, round(time.time() - t, 1), "s", "bekleme", o["before"]["avg_wait_min"], "->", o["after"]["avg_wait_min"], "toplam bekleme saat", o["before"]["total_wait_hours"], "->", o["after"]["total_wait_hours"], "filo", o["before"]["fleet_total"], "->", o["after"]["fleet_total"])
