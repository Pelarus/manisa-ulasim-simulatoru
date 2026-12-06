import json
import math
import os
import re
import uuid
import threading
from concurrent.futures import ThreadPoolExecutor

from flask import Flask, jsonify, request, send_from_directory

from sim import engine, network, optimizer, model, validation, observations, geometry

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, "data")
SCEN_DIR = os.path.join(DATA, "scenarios")
LINES_PATH = os.path.join(DATA, "lines.json")
STOPS_PATH = os.path.join(DATA, "stops.json")
REPORT_PATH = os.path.join(DATA, "data_report.json")

app = Flask(__name__, static_folder="static", static_url_path="/static")
app.json.ensure_ascii = False

DEFAULT_PARAMS = model.config()["defaults"]
app.config["MAX_CONTENT_LENGTH"] = 32 * 1024 * 1024
JOBS = {}
JOB_LOCK = threading.Lock()
WORKER = ThreadPoolExecutor(max_workers=1)

SAFE_RE = re.compile(r"^[A-Za-z0-9_\-ğüşıöçĞÜŞİÖÇ]+$")

_stops_cache = None
_stops_mtime = None
_lines_cache = None
_lines_mtime = None


def _write_json_atomic(path, payload, indent=1):
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=indent)
    os.replace(tmp, path)


def get_stops():
    global _stops_cache, _stops_mtime
    mtime = os.stat(STOPS_PATH).st_mtime_ns
    if _stops_cache is None or _stops_mtime != mtime:
        lst = network.load_stops(STOPS_PATH)
        _stops_cache = {s["id"]: s for s in lst}
        _stops_mtime = mtime
    return _stops_cache


def get_lines():
    global _lines_cache, _lines_mtime
    mtime = os.stat(LINES_PATH).st_mtime_ns
    if _lines_cache is None or _lines_mtime != mtime:
        _lines_cache = network.load_lines(LINES_PATH)
        _lines_mtime = mtime
    return _lines_cache


def merge_params(data):
    if data is not None and not isinstance(data, dict):
        raise ValueError("Parametreler nesne olmalı")
    return {**DEFAULT_PARAMS, **(data or {})}


def json_body():
    body = request.get_json(force=True, silent=True)
    if not isinstance(body, dict):
        raise ValueError("JSON gövdesi nesne olmalı")
    return body


def save_result(result):
    run_id = uuid.uuid4().hex
    with JOB_LOCK:
        prune_jobs()
        JOBS[run_id] = {"status": "done", "message": "Tamamlandı", "result": result}
    result["run_id"] = run_id
    return result


def prune_jobs():
    done = [key for key, job in JOBS.items() if job["status"] in ("done", "error")]
    for key in done[:-2]:
        JOBS.pop(key, None)


def run_simulation(lines, params, progress=None, scenario_range=False):
    validation.validate(lines, get_stops(), params)
    result = engine.simulate(get_stops(), lines, params, progress)
    if scenario_range:
        scenarios = [{"label": "Seçilen", "kpi": result["kpi"], "levels": {k: params.get(k, "medium") for k in ("demand_level", "speed_level", "headway_level")}}]
        for label, demand_level, speed_level, headway_level in (("Düşük baskı", "low", "high", "low"), ("Orta", "medium", "medium", "medium"), ("Yüksek baskı", "high", "low", "high")):
            scenario_params = {**params, "demand_level": demand_level, "speed_level": speed_level, "headway_level": headway_level}
            if progress:
                progress(label + " senaryosu hazırlanıyor")
            same_levels = all(params.get(k, "medium") == scenario_params[k] for k in ("demand_level", "speed_level", "headway_level"))
            r = result if same_levels else engine.simulate(get_stops(), lines, scenario_params, (lambda msg, label=label: progress(label + " · " + msg)) if progress else None)
            scenarios.append({"label": label, "kpi": r["kpi"], "levels": {k: scenario_params[k] for k in ("demand_level", "speed_level", "headway_level")}})
        metrics = ["trips_served", "avg_wait_min", "denied_events", "denied_unique_passengers", "trips_abandoned"]
        result["scenario_range"] = {"label": "Senaryo aralığı", "note": "Ölçülmüş doğruluk veya istatistiksel güven aralığı değildir; seçilen sabit tohum ve varsayımların karşılaştırmasıdır.",
                                    "scenarios": scenarios, "metrics": {k: {"min": min(r["kpi"][k] for r in scenarios), "max": max(r["kpi"][k] for r in scenarios)} for k in metrics}}
    return result


@app.errorhandler(ValueError)
@app.errorhandler(TypeError)
@app.errorhandler(KeyError)
def bad_input(error):
    return jsonify({"error": str(error)}), 400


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
        "model": model.config(),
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
        report = json.load(f)
    with open(os.path.join(DATA, "model_sources.json"), encoding="utf-8") as f:
        report["model_v2"] = json.load(f)
    ctx = model.context()
    report["context"] = {k: v for k, v in ctx.items() if k != "stops"}
    return jsonify(report)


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
        return jsonify({"name": "base", "lines": get_lines(), "params": DEFAULT_PARAMS, "schema_version": 2})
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
    body = json_body()
    name = body.get("name")
    lines = body.get("lines")
    safe = sanitize_name(name)
    if safe is None or safe == "base":
        return jsonify({"error": "Geçersiz veya salt-okunur senaryo adı"}), 400
    if not isinstance(lines, list) or not lines:
        return jsonify({"error": "Hat listesi gerekli"}), 400
    os.makedirs(SCEN_DIR, exist_ok=True)
    params = merge_params(body.get("params"))
    validation.validate(lines, get_stops(), params)
    payload = {"name": safe, "lines": lines, "params": params, "schema_version": 2}
    _write_json_atomic(os.path.join(SCEN_DIR, safe + ".json"), payload, indent=1)
    return jsonify({"ok": True})


@app.route("/api/simulate", methods=["POST"])
def api_simulate():
    body = json_body()
    lines = body.get("lines")
    if not isinstance(lines, list) or not lines:
        return jsonify({"error": "Hat listesi gerekli"}), 400
    params = merge_params(body.get("params"))
    return jsonify(save_result(run_simulation(lines, params, scenario_range=bool(body.get("scenario_range")))))


@app.route("/api/jobs", methods=["POST"])
def api_job_start():
    body = json_body()
    lines, params = body.get("lines"), merge_params(body.get("params"))
    validation.validate(lines, get_stops(), params)
    job_id = uuid.uuid4().hex
    with JOB_LOCK:
        if any(j["status"] == "running" for j in JOBS.values()):
            return jsonify({"error": "Bir simülasyon sürüyor; bitmesini bekleyin"}), 409
        prune_jobs()
        JOBS[job_id] = {"status": "running", "message": "309 hat ağı hazırlanıyor"}
    def progress(message):
        with JOB_LOCK:
            JOBS[job_id]["message"] = message
    def work():
        try:
            result = run_simulation(lines, params, progress, bool(body.get("scenario_range")))
            result["run_id"] = job_id
            with JOB_LOCK:
                JOBS[job_id].update(status="done", message="Tamamlandı", result=result)
        except Exception as exc:
            app.logger.exception("Simulation job failed")
            with JOB_LOCK:
                JOBS[job_id].update(status="error", message=str(exc))
    WORKER.submit(work)
    return jsonify({"job_id": job_id}), 202


@app.route("/api/jobs/<job_id>")
def api_job_status(job_id):
    with JOB_LOCK:
        job = JOBS.get(job_id)
        if job is None:
            return jsonify({"error": "İş bulunamadı veya bellekteki eski sonuç temizlendi"}), 404
        snap = dict(job)
    return jsonify(snap)


@app.route("/api/observations/template.csv")
def observation_template():
    sid = next(iter(get_stops()))
    text = ",".join(observations.COLUMNS) + "\n" + f"{sid},2026-10-13,07:00,15,,,,,,dogrulama\n"
    return app.response_class("\ufeff"+text, mimetype="text/csv", headers={"Content-Disposition": "attachment; filename=gozlem_sablonu.csv"})


@app.route("/api/observations/compare", methods=["POST"])
def observation_compare():
    body = json_body()
    rows, uses = observations.parse(body.get("csv", ""), get_stops())
    with JOB_LOCK:
        job = JOBS.get(body.get("run_id"), {})
        if job.get("status") != "done":
            raise ValueError("Önce bir simülasyon çalıştırın; eski sonuç bellekte olmayabilir")
        result = job["result"]
    comparison = observations.compare(rows, result)
    registry_path = os.path.join(DATA, "observation_days.json")
    with JOB_LOCK:
        registry = {}
        if os.path.exists(registry_path):
            with open(registry_path, encoding="utf-8") as f:
                registry = json.load(f)
        for day, use in uses.items():
            if day in registry and registry[day] != use:
                raise ValueError(day + " daha önce " + registry[day] + " için ayrıldı; doğrulama günlerini kalibrasyondan ayrı tutun")
        # Only matched/used dates are registered, not skipped observations.
        for row in comparison["rows"]:
            registry[row["date"]] = row["use"]
        _write_json_atomic(registry_path, registry, indent=2)
    comparison["day_registry"] = registry
    return jsonify(comparison)


@app.route("/api/model/context/<sid>")
def api_context(sid):
    if sid not in get_stops():
        return jsonify({"error": "Durak bulunamadı"}), 404
    return jsonify(model.context()["stops"].get(sid, {}))


@app.route("/api/optimize", methods=["POST"])
def api_optimize():
    body = json_body()
    lines = body.get("lines")
    if not isinstance(lines, list) or not lines:
        return jsonify({"error": "Hat listesi gerekli"}), 400
    params = merge_params(body.get("params"))
    mode = body.get("mode", "global")
    max_change = body.get("max_change", 2)
    validation.validate(lines, get_stops(), params)
    try:
        res = optimizer.optimize(get_stops(), lines, params, mode=mode, max_change=max_change)
    except (ValueError, TypeError, KeyError, ZeroDivisionError) as e:
        return jsonify({"error": str(e)}), 400
    return jsonify(res)


@app.route("/api/cycle", methods=["POST"])
def api_cycle():
    body = json_body()
    line = body.get("line")
    if not isinstance(line, dict):
        return jsonify({"error": "Hat nesnesi gerekli"}), 400
    try:
        stops = get_stops()
        params = validation.validate([line], stops, body.get("params"))
        cycle = [round(network.cycle_time(line, stops, p, params), 2) for p in range(5)]
        length = network.line_length_km(line, stops, params)
        fleet = max(1, int(line.get("fleet", 1)))
        headways = list(line.get("headways") or [15] * 5)
        return jsonify(
            {
                "cycle_min": cycle,
                "distance_methods": {di: geometry.direction_metrics(line, di, stops, params)["method"] for di in ("G", "D")},
                "note": "Çevrim boş dönüş varsayımını içerir; yolculu dönüş yönü üretilmez. Durak taban beklemesi dahildir; yolcuya bağlı ek süre simülasyonda hesaplanır.",
                "length_km": length,
                "min_headway": [round(c / fleet, 2) for c in cycle],
                "fleet_needed": [
                    max(1, int(math.ceil(cycle[p] / headways[p]))) for p in range(5)
                ],
            }
        )
    except (ValueError, TypeError, KeyError, ZeroDivisionError) as e:
        return jsonify({"error": str(e)}), 400


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False)
