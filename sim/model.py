"""Explicit, editable assumptions, kept separate from MANULAS source records."""
import copy
import json
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / "data"


def config():
    with (DATA / "model_assumptions.json").open(encoding="utf-8") as f:
        return json.load(f)


def context():
    with (DATA / "demand_context.json").open(encoding="utf-8") as f:
        return json.load(f)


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
