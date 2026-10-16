import datetime
import math
from . import model, network


def number(value, label, lo, hi, integer=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not lo <= value <= hi or (integer and value != int(value)):
        raise ValueError(f"{label}: {lo}–{hi} aralığında {'tam ' if integer else ''}sayı gerekli")


def validate(lines, stops, params=None):
    if not isinstance(lines, list) or not 1 <= len(lines) <= 1000:
        raise ValueError("1–1000 hat gerekli")
    seen = set()
    for line in lines:
        if not isinstance(line, dict) or not isinstance(line.get("id"), str) or not line["id"] or line["id"] in seen:
            raise ValueError("Hat kimlikleri dolu ve benzersiz olmalı")
        seen.add(line["id"])
        for key, default, lo, hi, integer in (("fleet",1,1,1000,True),("capacity",90,1,500,True),("layover_min",5,0,180,False)):
            number(line.get(key, default), key, lo, hi, integer)
        hw = line.get("headways", [15]*5)
        if not isinstance(hw, list) or len(hw) != 5:
            raise ValueError("Beş dönem için sefer aralığı gerekli")
        for value in hw:
            number(value, "Sefer aralığı", 1, 240)
        directions = line.get("directions", {})
        if not isinstance(directions, dict) or any(k not in ("G", "D") for k in directions):
            raise ValueError("Yönler G ve D olmalı")
        for ids in directions.values():
            if not isinstance(ids, list) or len(ids) > 2000 or any(not isinstance(sid, str) or sid not in stops for sid in ids):
                raise ValueError("Hat–durak referansı geçersiz; mevcut durak kimliklerini kullanın")
        table = line.get("timetable")
        if table is not None:
            if not isinstance(table, dict) or not isinstance(table.get("basis_headways"), list):
                raise ValueError("Sefer çizelgesi nesne olmalı")
            for key in ("weekday", "weekend"):
                day = table.get(key) or {}
                if not isinstance(day, dict) or any(k not in ("G", "D") for k in day):
                    raise ValueError("Sefer çizelgesi yönleri G ve D olmalı")
                for times in day.values():
                    if not isinstance(times, list) or len(times) > 2000:
                        raise ValueError("Kalkış listesi geçersiz")
                    for t in times:
                        number(t, "Kalkış dakikası", 0, 1440)
        shape = line.get("geometry") or {}
        if not isinstance(shape, dict):
            raise ValueError("Geometri yön nesnesi olmalı")
        for points in shape.values():
            if not isinstance(points, list) or len(points) > 100000:
                raise ValueError("Geometri nokta listesi geçersiz")
            for point in points:
                if not isinstance(point, list) or len(point) != 2:
                    raise ValueError("Geometri [enlem,boylam] biçiminde olmalı")
                number(point[0], "Enlem", -90, 90)
                number(point[1], "Boylam", -180, 180)
        try:
            start = network.minute_of(line.get("service_start", "06:00"))
            end = network.minute_of(line.get("service_end", "23:30"))
            for key in ("service_start", "service_end"):
                datetime.datetime.strptime(line.get(key, "06:00" if key == "service_start" else "23:30"), "%H:%M")
            if not 360 <= start < end <= 1410:
                raise ValueError()
        except (ValueError, TypeError, AttributeError):
            raise ValueError("Hizmet aralığı 06:00–23:30 içinde HH:MM olmalı")
    if params is not None and not isinstance(params, dict):
        raise ValueError("Parametreler nesne olmalı")
    p = model.resolved(params)
    ranges = {"daily_trips": (0,200000,True), "demand_scale":(0,3,False), "walk_radius_m":(0,2000,False),
              "transfer_radius_m":(0,2000,False), "max_wait_min":(1,180,False), "sample_min":(1,60,True),
              "seed":(0,2147483647,True), "dwell_base_min":(0,10,False), "dwell_per_passenger_sec":(0,30,False),
              "fallback_detour":(1,3,False), "geometry_tolerance_m":(10,500,False)}
    for key, (lo, hi, integer) in ranges.items():
        number(p[key], key, lo, hi, integer)
    if p["day_type"] not in ("weekday", "weekend") or p["season"] not in ("school", "holiday"):
        raise ValueError("Gün türü veya okul dönemi geçersiz")
    datetime.date.fromisoformat(p["simulation_date"])
    if not isinstance(p["speeds_kph"], list) or len(p["speeds_kph"]) != 5:
        raise ValueError("Beş dönem hızı gerekli")
    for speed in p["speeds_kph"]:
        number(speed, "Hız", 3, 100)
    dm = p["demand_model"]
    for key in ("market_shares", "distance_decay_km"):
        if set(dm[key]) != {"center", "district", "interdistrict"}:
            raise ValueError(key + ": merkez, ilçe ve ilçeler arası kategorileri gerekli")
        for value in dm[key].values():
            number(value, key, 0 if key == "market_shares" else .1, 100)
    if sum(dm["market_shares"].values()) <= 0:
        raise ValueError("En az bir pozitif talep payı gerekli")
    for key in ("missing_population_weight", "missing_feature_weight", "school_holiday_factor", "school_weekend_factor"):
        number(dm[key], key, 0, 100)
    number(dm["population_per_weight"], "population_per_weight", 1, 1000000)
    for value in dm["feature_weights"].values():
        number(value, "Özellik ağırlığı", 0, 100)
    if not dm["district_centers"]:
        raise ValueError("Bölge merkezleri gerekli")
    for coordinates in dm["district_centers"].values():
        if len(coordinates) != 2:
            raise ValueError("Bölge koordinatları geçersiz")
        number(coordinates[0], "Enlem", -90, 90)
        number(coordinates[1], "Boylam", -180, 180)
    scope = dm.get("scope_districts")
    if scope is not None and (not isinstance(scope, list) or not scope or any(d not in dm["district_centers"] for d in scope)):
        raise ValueError("Çalışma kapsamı tanımlı bölge merkezlerinden oluşan bir liste olmalı")
    for market in ("center", "district", "interdistrict"):
        for day in ("weekday", "weekend"):
            for season in ("school", "holiday"):
                values = dm["hourly_profiles"][market][day + "_" + season]
                if not isinstance(values, list) or len(values) != 18:
                    raise ValueError("06–23 için 18 saatlik profil gerekli")
                for value in values:
                    number(value, "Saatlik ağırlık", 0, 1000)
                if sum(values) <= 0:
                    raise ValueError("Saatlik ağırlık toplamı pozitif olmalı")
    for sid, override in dm.get("stop_overrides", {}).items():
        if sid not in stops or not isinstance(override, dict):
            raise ValueError("Durak varsayımı kimliği geçersiz")
        if override.get("district") is not None and override["district"] not in dm["district_centers"]:
            raise ValueError("Durak bölgesi tanımlı merkezlerden biri olmalı")
        if override.get("population") is not None:
            number(override["population"], "Çevre nüfusu", 0, 1000000)
            if not override.get("population_source"):
                raise ValueError("Nüfus için kaynak veya 'varsayım' etiketi gerekli")
        for value in override.get("features", {}).values():
            number(value, "Çevre özelliği", 0, 100000)
    return p
