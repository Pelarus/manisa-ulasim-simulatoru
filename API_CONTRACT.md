# Manisa Otobüs Simülasyonu - API sözleşmesi (backend <-> frontend)

Server: Flask, `python app.py`, http://127.0.0.1:5000 . Static files in `static/` served at `/` (index.html) and `/static/...`.
All JSON is UTF-8 (`ensure_ascii=False`). Times are strings "HH:MM". Distances meters, durations minutes.

## Global periods (fixed, returned by /api/meta)
PERIODS = [
  {"key":"p0","label":"Sabah erken","start":"06:00","end":"07:00"},
  {"key":"p1","label":"Sabah zirve","start":"07:00","end":"09:30"},
  {"key":"p2","label":"Gün içi","start":"09:30","end":"16:00"},
  {"key":"p3","label":"Akşam zirve","start":"16:00","end":"19:30"},
  {"key":"p4","label":"Gece","start":"19:30","end":"23:30"}
]
Service day simulated: 06:00-23:30 (+ up to 90 min run-off so buses finish trips; passengers stop being generated at 23:30).

## Stop object
{"id":"1000","name":"BARBAROS KAVSAGI 1","lat":38.61,"lon":27.41,
 "source":"master"|"montaj"|"guzergah"|"hat"|"osm",   // osm = OSM 21 rota ilişkisinden gelen platform; varsa stop_code durak kodudur, osm_node_id OSM kimliğidir
 "shelter":true|false,            // montajı yapılmış (kapalı durak) mı
 "shelter_date":"2019-03-05"|null, "shelter_type":"Cam - 2019 Model Cam Panel Durak"|null,
 "weight_gen":1.7, "weight_att":3.2, "tags":["hastane"]   // uydurulmuş talep ağırlıkları
}

## Line object
{"id":"1","name":"YENİ TERMİNAL - ELGİNKAN VAKFI","color":"#e6194b",
 "fleet":8, "capacity":90, "layover_min":5,
 "service_start":"06:00","service_end":"23:30",
 "headways":[20,10,15,10,20],          // dakika, PERIODS ile aynı sırada (5 değer)
 "directions":{"G":["1000","1002",...],"D":[...]},   // D boş liste olabilir (tek yönlü / ring hat)
 "active":true,
 "custom":false}                        // kullanıcı tarafından eklenen hatlarda true

Varsayılan hatlar MANULAŞ hat listesinden aktarılır (`node scripts/import_manulas.js`).
Bu hatlarda `source:"manulas"`, `source_url`, `geometry.G` ve `assumptions` alanları vardır.
`directions.G` kaynakta yayımlanan sıralı duraklardır; `directions.D` kaynaktan
doğrulanamadığı için boştur. En az iki durağı olmayan hatlar `active:false` olarak
listelenir. Filo, kapasite, hizmet saatleri ve sefer aralıkları simülasyon
varsayımlarıdır. Aktarım sayımları `data/manulas_import.json` dosyasındadır.

OSM kaynaklı 21 hattında `source:"osm"`, `osm_relation_ids`, `osm_opening_hours` ve `geometry` alanları da vardır. `geometry.G` ve `geometry.D`, OSM yol parçalarının `[[[lat,lon],...],...]` biçimindeki dizileridir; haritada gerçek yol çizgisi için kullanılır. Simülasyon seyahat süresini halen duraklar arası mesafeden hesaplar. 21 hattının etkin durakları `directions` içindedir; `data/line_21_route.json` önce verilen kod listesini referans olarak korur.

## Endpoints
GET  /api/meta        -> {"periods":PERIODS, "default_params":{...}, "center":[38.6140,27.4290]}
GET  /api/stops       -> [Stop...]
GET  /api/lines       -> [Line...]  (data/lines.json base scenario)
GET  /api/datareport  -> data/data_report.json (veri kaynakları karşılaştırma özeti; see below)
GET  /api/scenarios   -> ["base", "my_scenario", ...]
GET  /api/scenarios/<name>  -> {"name":..., "lines":[Line...]}
POST /api/scenarios   body {"name":..., "lines":[...]} -> {"ok":true}
POST /api/simulate    body {"lines":[Line...], "params":Params} -> SimResult
POST /api/optimize    body {"lines":[Line...], "params":Params, "mode":"global"|"limited"|"line", "max_change":2} -> OptResult
POST /api/cycle       body {"line":Line} -> {"cycle_min":[c0..c4], "length_km":{"G":x,"D":y}, "min_headway":[..], "fleet_needed":[..]}  (for live feedback while editing a line)

Params (all optional, defaults from /api/meta.default_params):
{"demand_scale":1.0, "daily_trips":40000, "walk_radius_m":400, "transfer_radius_m":400, "max_wait_min":60, "seed":42, "sample_min":5}

## SimResult
{
 "kpi":{"trips_total":int,"trips_served":int,"trips_unserved":int,"trips_abandoned":int,
        "avg_wait_min":float,"p90_wait_min":float,"max_queue":int,"max_queue_stop":"stop_id","max_queue_time":"HH:MM",
        "left_behind":int,"transfers":int,"bus_km":float,"avg_load_factor":float,"fleet_total":int,
        "departures_planned":int,"departures_made":int,"avg_dispatch_delay_min":float,"total_wait_hours":float},
 "times":["06:00","06:05",...],                     // sample labels
 "hourly":[{"hour":6,"avg_wait_min":x,"waiting_avg":x,"boardings":n,"arrivals":n}, ...],
 "stops":{"<stop_id>":{"avg_wait_min":x,"max_queue":n,"boardings":n,"alightings":n,"left_behind":n,"queue":[n,...aligned with times]}},  // only stops with any activity
 "lines":[{"id":"1","name":"...","boardings":n,"peak_load":n,"avg_load_factor":x,
           "departures_planned":n,"departures_made":n,"avg_dispatch_delay_min":x,
           "cycle_min":[5 vals],"fleet":n,"min_feasible_headway":[5 vals],
           "period_boardings":[5],"period_peak_load":[5],"period_max_link_flow":[5]}],   // max passengers/hour on busiest link per period
 "buses":[[{"line":"1","lat":x,"lon":y,"load":n}, ...], ...],   // one list per sample time
 "unserved":[{"stop_id":"...","count":n}],          // origins of trips with no route (sorted desc)
 "elapsed_s":float
}

## OptResult
{"mode":"global","before":SimResult.kpi,"after":SimResult.kpi,
 "proposal":[{"id":"1","name":"...","fleet_before":8,"fleet_after":10,"headways_before":[..],"headways_after":[..]}],
 "lines_after":[Line...], "result_after":SimResult}

## data_report.json
{"master_total":3707,"master_in_scope":n,
 "montaj":{"Şehzadeler":{"rows":n,"parsed":n,"matched_master":n,"added_new":n},"Yunusemre":{...}},
 "guzergah":{"Şehzadeler":{"points":n,"matched":n,"added_new":n},"Yunusemre":{...}},
 "lines":{"count":n,"route_points":n,"snapped":n,"created":n,"skipped":["h74-48",...]},
 "stops_total":n,
 "new_stops":[{"id":..,"name":..,"source":..}],
 "sources":[{"name":"Duraklar (duraklar.xlsx)","url":"https://acikveri.manisa.bel.tr/dataset/duraklar"}, ...],
 "fabricated":["Yolcu talebi (saatlik profil + çekim modeli)","Filo büyüklükleri","Sefer aralıkları","Hat isimleri (uç durak adlarından)","Seyahat hızları"]}
