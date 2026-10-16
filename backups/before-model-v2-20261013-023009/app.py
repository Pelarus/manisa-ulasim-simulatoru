import json
import math
import os
import re

from flask import Flask, jsonify, request, send_from_directory

from sim import engine, network, optimizer

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, "data")
SCEN_DIR = os.path.join(DATA, "scenarios")
LINES_PATH = os.path.join(DATA, "lines.json")
STOPS_PATH = os.path.join(DATA, "stops.json")
REPORT_PATH = os.path.join(DATA, "data_report.json")

app = Flask(__name__, static_folder="static", static_url_path="/static")
app.json.ensure_ascii = False

DEFAULT_PARAMS = {
    "demand_scale": 1.0,
    "daily_trips": 40000,
    "transfer_radius_m": 400,
    "walk_radius_m": 400,
    "max_wait_min": 60,
    "seed": 42,
    "sample_min": 5,
}

SAFE_RE = re.compile(r"^[A-Za-z0-9_\-ğüşıöçĞÜŞİÖÇ]+$")

_stops_cache = None
_stops_mtime = None


def get_stops():
    global _stops_cache, _stops_mtime
    mtime = os.stat(STOPS_PATH).st_mtime_ns
    if _stops_cache is None or _stops_mtime != mtime:
        lst = network.load_stops(STOPS_PATH)
        _stops_cache = {s["id"]: s for s in lst}
        _stops_mtime = mtime
    return _stops_cache


def get_lines():
    return network.load_lines(LINES_PATH)


def merge_params(data):
    p = dict(DEFAULT_PARAMS)
    if data:
        for k in DEFAULT_PARAMS:
            v = data.get(k)
            if v is not None:
                p[k] = v
    return p


def sanitize_name(name):
    if (
        not isinstance(name, str)
        or not name
        or len(name) > 50
        or not SAFE_RE.match(name)
    ):
        return None
    return name


@app.route("/")
def index():
    path = os.path.join(BASE, "static", "index.html")
    if os.path.exists(path):
        return send_from_directory("static", "index.html")
    return "Manisa otobüs simülasyonu arka ucu çalışıyor. static/index.html henüz oluşturulmadı."


@app.route("/api/meta")
def api_meta():
    return jsonify({
        "periods": network.PERIODS,
        "default_params": DEFAULT_PARAMS,
        "center": [38.6140, 27.4290],
    })


@app.route("/api/stops")
def api_stops():
    return jsonify(list(get_stops().values()))


@app.route("/api/lines")
def api_lines():
    return jsonify(get_lines())


@app.route("/api/datareport")
def api_datareport():
    with open(REPORT_PATH, encoding="utf-8") as f:
        return jsonify(json.load(f))


@app.route("/api/scenarios")
def api_scenarios():
    names = ["base"]
    if os.path.isdir(SCEN_DIR):
        for fn in sorted(os.listdir(SCEN_DIR)):
            if fn.endswith(".json"):
                names.append(fn[:-5])
    return jsonify(names)


@app.route("/api/scenarios/<name>")
def api_scenarios_get(name):
    if name == "base":
        return jsonify({"name": "base", "lines": get_lines()})
    safe = sanitize_name(name)
    if safe is None:
        return jsonify({"error": "Geçersiz senaryo adı"}), 400
    path = os.path.join(SCEN_DIR, safe + ".json")
    if not os.path.exists(path):
        return jsonify({"error": "Senaryo bulunamadı"}), 404
    with open(path, encoding="utf-8") as f:
        return jsonify(json.load(f))


@app.route("/api/scenarios", methods=["POST"])
def api_scenarios_post():
    body = request.get_json(force=True, silent=True) or {}
    name = body.get("name")
    lines = body.get("lines")
    safe = sanitize_name(name)
    if safe is None or safe == "base":
        return jsonify({"error": "Geçersiz veya salt-okunur senaryo adı"}), 400
    if not isinstance(lines, list) or not lines:
        return jsonify({"error": "Hat listesi gerekli"}), 400
    os.makedirs(SCEN_DIR, exist_ok=True)
    payload = {"name": safe, "lines": lines}
    with open(os.path.join(SCEN_DIR, safe + ".json"), "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
    return jsonify({"ok": True})


@app.route("/api/simulate", methods=["POST"])
def api_simulate():
    body = request.get_json(force=True, silent=True) or {}
    lines = body.get("lines")
    if not isinstance(lines, list) or not lines:
        return jsonify({"error": "Hat listesi gerekli"}), 400
    params = merge_params(body.get("params"))
    stops = get_stops()
    missing = next((sid for line in lines if isinstance(line, dict)
                    for direction in (line.get("directions") or {}).values()
                    for sid in direction if sid not in stops), None)
    if missing is not None:
        return jsonify({"error": "Hat ve durak verileri eşleşmiyor. Sayfayı yenileyip tekrar deneyin."}), 409
    try:
        res = engine.simulate(stops, lines, params)
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    return jsonify(res)


@app.route("/api/optimize", methods=["POST"])
def api_optimize():
    body = request.get_json(force=True, silent=True) or {}
    lines = body.get("lines")
    if not isinstance(lines, list) or not lines:
        return jsonify({"error": "Hat listesi gerekli"}), 400
    params = merge_params(body.get("params"))
    mode = body.get("mode", "global")
    max_change = body.get("max_change", 2)
    try:
        res = optimizer.optimize(get_stops(), lines, params, mode=mode, max_change=max_change)
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    return jsonify(res)


@app.route("/api/cycle", methods=["POST"])
def api_cycle():
    body = request.get_json(force=True, silent=True) or {}
    line = body.get("line")
    if not isinstance(line, dict):
        return jsonify({"error": "Hat nesnesi gerekli"}), 400
    try:
        stops = get_stops()
        cycle = [round(network.cycle_time(line, stops, p), 2) for p in range(5)]
        length = network.line_length_km(line, stops)
        fleet = max(1, int(line.get("fleet", 1)))
        headways = list(line.get("headways") or [15] * 5)
        return jsonify(
            {
                "cycle_min": cycle,
                "length_km": length,
                "min_headway": [round(c / fleet, 2) for c in cycle],
                "fleet_needed": [
                    max(1, int(math.ceil(cycle[p] / headways[p]))) for p in range(5)
                ],
            }
        )
    except Exception as e:
        return jsonify({"error": str(e)}), 500


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False)
