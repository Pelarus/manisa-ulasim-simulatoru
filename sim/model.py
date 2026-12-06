"""Explicit, editable assumptions, kept separate from MANULAS source records."""
import copy
import json
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / "data"
_CONFIG_CACHE = (None, None)
_CONTEXT_CACHE = (None, None)


def config():
    global _CONFIG_CACHE
    path = DATA / "model_assumptions.json"
    mtime = path.stat().st_mtime_ns
    if _CONFIG_CACHE[0] != mtime:
        with path.open(encoding="utf-8") as f:
            _CONFIG_CACHE = (mtime, json.load(f))
    return copy.deepcopy(_CONFIG_CACHE[1])


def context():
    global _CONTEXT_CACHE
    path = DATA / "demand_context.json"
    mtime = path.stat().st_mtime_ns
    if _CONTEXT_CACHE[0] != mtime:
        with path.open(encoding="utf-8") as f:
            _CONTEXT_CACHE = (mtime, json.load(f))
    return _CONTEXT_CACHE[1]


def resolved(params):
    settings = config()
    if params is not None and not isinstance(params, dict):
        raise ValueError("Parametreler nesne olmalı")
    p = {**settings["defaults"], **(params or {})}
    if not isinstance(p.get("demand_model", {}), dict):
        raise ValueError("Talep modeli nesne olmalı")
    p["demand_model"] = {**copy.deepcopy(settings["demand_model"]), **p.get("demand_model", {})}
    levels = settings["scenario_levels"]
    for dimension, key in (("demand", "demand_factor"), ("speed", "speed_factor"), ("headway", "headway_factor")):
        level = p.get(dimension + "_level", "medium")
        if level not in levels:
            raise ValueError("Geçersiz senaryo düzeyi: " + str(level))
        p[key] = levels[level][dimension]
    p["effective_demand_scale"] = p.get("demand_scale", 1) * p["demand_factor"]
    return p
