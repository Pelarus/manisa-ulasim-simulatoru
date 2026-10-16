"""Aggregate stop observations, no personal data. Intervals are [start, end)."""
import csv
import datetime
import io
from . import network

COLUMNS = ["durak_id", "tarih", "saat", "aralik_dk", "bekleyen", "binen", "inen", "binemeyen", "bekleme_dk", "kullanim"]
METRICS = {"bekleyen": "queue", "binen": "boardings", "inen": "alightings", "binemeyen": "denied_events", "bekleme_dk": "avg_wait_min"}


def parse(text, stops):
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    if reader.fieldnames != COLUMNS:
        raise ValueError("CSV sütunları şablon ile aynı sırada olmalı")
    rows, uses, windows = [], {}, {}
    for n, row in enumerate(reader, 2):
        if n > 10002:
            raise ValueError("CSV en fazla 10000 gözlem içerebilir")
        try:
            if row["durak_id"] not in stops:
                raise ValueError("Bilinmeyen durak kimliği")
            day = datetime.date.fromisoformat(row["tarih"]).isoformat()
            datetime.datetime.strptime(row["saat"], "%H:%M")
            start = network.minute_of(row["saat"])
            interval = int(row["aralik_dk"])
            if not 360 <= start < 1500 or not 1 <= interval <= 180 or start+interval > 1500:
                raise ValueError("Gözlem 06:00–25:00 içinde ve aralık 1–180 dakika olmalı")
            use = row["kullanim"]
            if use not in ("kalibrasyon", "dogrulama"):
                raise ValueError("kullanim: kalibrasyon veya dogrulama olmalı")
            if day in uses and uses[day] != use:
                raise ValueError("Aynı gün kalibrasyon ve doğrulamada kullanılamaz")
            uses[day] = use
            key = (day, row["durak_id"])
            if any(start < end and start+interval > begin for begin, end in windows.get(key, [])):
                raise ValueError("Aynı durak/gün için çakışan gözlem aralığı")
            windows.setdefault(key, []).append((start, start+interval))
            observed = {}
            for field in METRICS:
                value = row[field]
                if value in (None, ""):
                    observed[field] = None
                else:
                    value = float(value)
                    if not 0 <= value <= 100000 or (field != "bekleme_dk" and value != int(value)):
                        raise ValueError("Sayım negatif olmayan tam sayı; bekleme dakika olmalı")
                    observed[field] = value
            if all(v is None for v in observed.values()):
                raise ValueError("En az bir ölçüm doldurun; boş alanlar eksik ölçümdür")
            rows.append({"stop_id": row["durak_id"], "date": day, "start": start, "end": start+interval, "use": use, "observed": observed})
        except (ValueError, TypeError, KeyError) as exc:
            raise ValueError(f"CSV satır {n}: {exc}") from exc
    if not rows:
        raise ValueError("CSV boş")
    return rows, uses


def compare(rows, result):
    date = result["params"]["simulation_date"]
    day_type = "weekend" if datetime.date.fromisoformat(date).weekday() >= 5 else "weekday"
    if result["params"]["day_type"] != day_type:
        raise ValueError("Simülasyon tarihinin hafta içi/hafta sonu türü seçilen profil ile uyuşmuyor")
    comparisons, skipped = [], []
    for row in rows:
        if row["date"] != date:
            skipped.append({"stop_id": row["stop_id"], "date": row["date"], "reason": "Simülasyon tarihi farklı"})
            continue
        events = result.get("stop_events", {}).get(row["stop_id"], [])
        queue = 0
        for event in events:
            if event["t"] < row["start"]:
                queue = event["queue"]
        interval = [e for e in events if row["start"] <= e["t"] < row["end"]]
        values = {k: sum(e.get(k, 0) for e in interval) for k in ("boardings", "alightings", "denied_events", "wait_sum")}
        values["queue"] = queue
        values["avg_wait_min"] = values["wait_sum"] / values["boardings"] if values["boardings"] else None
        errors = {field: (abs(row["observed"][field] - values[key]) if row["observed"][field] is not None and values[key] is not None else None) for field, key in METRICS.items()}
        comparisons.append({**row, "simulated": {field: values[key] for field, key in METRICS.items()}, "absolute_errors": errors})
    if not comparisons:
        raise ValueError("Simülasyon tarihiyle eşleşen gözlem yok; tarih seçip yeniden çalıştırın")
    summary = {}
    for use in ("kalibrasyon", "dogrulama"):
        summary[use] = {}
        for metric in METRICS:
            values = [r["absolute_errors"][metric] for r in comparisons if r["use"] == use and r["absolute_errors"][metric] is not None]
            summary[use][metric] = {"n": len(values), "mae": sum(values)/len(values) if values else None, "unit": "dakika" if metric == "bekleme_dk" else "kişi/olay"}
    return {"rows": comparisons, "skipped": skipped, "summary": summary,
            "note": "Bekleyen: başlangıç anındaki olaylardan hemen önceki kuyruk. Aralık [başlangıç, bitiş). Binemeyen: aralıktaki binememe olayları. Bekleme: aralıkta binenlerin ortalaması; biniş yoksa hata hesaplanmaz. Kalibrasyon etiketi parametreleri otomatik değiştirmez."}
