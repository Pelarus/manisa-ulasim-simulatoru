import copy
import csv
import io
import json
import random
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import app as server
from sim import demand, geometry, model, network, observations, optimizer, validation
import test_simulation


class GeometryTests(unittest.TestCase):
    def test_curve_distance_uses_road_not_chord(self):
        stops = {s: {"lat": lat, "lon": lon} for s, lat, lon in [("A",38.6,27.4),("B",38.61,27.41)]}
        line = {"directions": {"G": ["A", "B"]}, "geometry": {"G": [[38.6,27.4],[38.6,27.41],[38.61,27.41]]}}
        metric = geometry.direction_metrics(line, "G", stops)
        self.assertEqual(metric["method"], "source_geometry")
        self.assertGreater(sum(metric["distances_m"]), 1900)
        self.assertAlmostEqual(network.travel_time_min(2000,600,{},True),6)

    def test_loop_repeated_stop_advances(self):
        stops = {s: {"lat": lat, "lon": lon} for s, lat, lon in [("A",38.6,27.4),("B",38.6,27.41),("C",38.61,27.4)]}
        line = {"directions": {"G": ["A","B","A","C"]},
                "geometry": {"G": [[38.6,27.4],[38.6,27.41],[38.6,27.4],[38.61,27.4]]}}
        metric = geometry.direction_metrics(line, "G", stops)
        self.assertEqual(metric["method"], "source_geometry")
        self.assertGreater(metric["positions_m"][2], metric["positions_m"][0]+1000)
        self.assertTrue(all(d > 800 for d in metric["distances_m"]))

    def test_invalid_sequence_falls_back_without_reversing(self):
        stops = {s: {"lat":38.6,"lon":27.4+i*.01} for i,s in enumerate("ABC")}
        line = {"directions": {"G": list("CBA")}, "geometry": {"G": [[38.6,27.4],[38.6,27.42]]}}
        self.assertEqual(geometry.direction_metrics(line,"G",stops)["method"],"fallback")
        self.assertEqual(geometry.direction_metrics(line,"D",stops)["method"],"unavailable")


class DemandTests(unittest.TestCase):
    def test_scope_districts_limit_trip_ends(self):
        stops = {"A":{"id":"A","name":"A","lat":38.614,"lon":27.429},
                 "B":{"id":"B","name":"B","lat":38.614,"lon":27.45},
                 "X":{"id":"X","name":"X","lat":38.924,"lon":27.836},
                 "Y":{"id":"Y","name":"Y","lat":38.924,"lon":27.85}}
        p = model.resolved({"daily_trips":300})
        self.assertEqual(p["demand_model"]["scope_districts"],["merkez","turgutlu"])
        trips, unserved = demand.generate(stops, set(stops), p, random.Random(1))
        self.assertTrue(trips)
        self.assertFalse(({o for _,o,_ in trips}|{d for _,_,d in trips}|set(unserved)) & {"X","Y"})
        p = model.resolved({"daily_trips":300})
        p["demand_model"]["scope_districts"] = None
        trips, unserved = demand.generate(stops, set(stops), p, random.Random(1))
        self.assertTrue(({o for _,o,_ in trips}|set(unserved)) & {"X","Y"})

    def test_markets_profiles_and_total(self):
        p = model.resolved({"daily_trips":200})
        stops = {"A":{"id":"A","name":"A","lat":38.614,"lon":27.429},
                 "B":{"id":"B","name":"B","lat":38.614,"lon":27.45},
                 "C":{"id":"C","name":"C","lat":38.499,"lon":27.705},
                 "D":{"id":"D","name":"D","lat":38.499,"lon":27.72}}
        trips, unserved = demand.generate(stops, set(stops), p, random.Random(42))
        self.assertEqual(len(trips)+sum(unserved.values()),200)
        self.assertTrue(all(v > 0 for v in p["demand_summary"]["generated_by_market"].values()))
        self.assertEqual((trips,unserved),demand.generate(stops,set(stops),model.resolved({"daily_trips":200}),random.Random(42)))
        profiles = p["demand_model"]["hourly_profiles"]
        self.assertNotEqual(profiles["center"]["weekday_school"],profiles["district"]["weekday_school"])
        self.assertEqual(len({tuple(v) for v in profiles["center"].values()}),4)
        self.assertTrue(all(c["population"] is None for c in model.context()["stops"].values()))


class ObservationTests(unittest.TestCase):
    def csv(self, records):
        output=io.StringIO(); writer=csv.writer(output); writer.writerow(observations.COLUMNS)
        writer.writerows(records)
        return output.getvalue()

    def test_interval_errors_missing_wait_and_date_matching(self):
        rows,_=observations.parse(self.csv([["A","2026-10-13","07:00",15,5,4,3,2,6,"dogrulama"],
                                           ["A","2026-10-14","07:00",15,5,4,3,2,6,"kalibrasyon"]]),{"A":{}})
        result={"params":{"simulation_date":"2026-10-13","day_type":"weekday"},"stop_events":{"A":[
            {"t":419,"queue":3}, {"t":420,"queue":1,"boardings":2,"alightings":1,"denied_events":1,"wait_sum":8},
            {"t":435,"queue":0,"boardings":1}]}}
        compared=observations.compare(rows,result)
        self.assertEqual(compared["rows"][0]["absolute_errors"],{"bekleyen":2,"binen":2,"inen":2,"binemeyen":1,"bekleme_dk":2})
        self.assertEqual(len(compared["skipped"]),1)
        result["stop_events"]={}
        self.assertIsNone(observations.compare(rows,result)["rows"][0]["absolute_errors"]["bekleme_dk"])

    def test_day_leakage_and_overlap_rejected(self):
        for records in (
            [["A","2026-10-13","07:00",15,1,1,1,1,1,"kalibrasyon"],["A","2026-10-13","08:00",15,1,1,1,1,1,"dogrulama"]],
            [["A","2026-10-13","07:00",15,1,1,1,1,1,"dogrulama"],["A","2026-10-13","07:10",15,1,1,1,1,1,"dogrulama"]]):
            with self.assertRaises(ValueError): observations.parse(self.csv(records),{"A":{}})


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.client=server.app.test_client()
        self.lines=server.get_lines()

    def test_references_and_source_preservation(self):
        stops=server.get_stops()
        self.assertEqual(len(self.lines),309)
        validation.validate(self.lines,stops,{})
        backup=next(Path('backups').glob('before-model-v2-*/data'))
        self.assertEqual((backup/'manulas_import.json').read_bytes(),(Path('data')/'manulas_import.json').read_bytes())
        # MANULAŞ stops stay as imported; scripts/fix_directions.py may only flag them or add OSM stops.
        old_stops={s['id']:s for s in json.loads((backup/'stops.json').read_text(encoding='utf-8'))}
        self.assertEqual(len(old_stops),2357)
        for sid,stop in old_stops.items():
            self.assertEqual({k:v for k,v in stops[sid].items() if k!='quality_flags'},stop)
        for sid in set(stops)-set(old_stops):
            self.assertEqual((stops[sid]['source'],stops[sid]['added_by']),('osm','fix_directions'))
        # Every MANULAŞ stop list stays recoverable, and D is filled only from a verified source.
        old_lines=json.loads((backup/'lines.json').read_text(encoding='utf-8'))
        for line,old in zip(self.lines,old_lines):
            self.assertEqual(line['id'],old['id'])
            self.assertEqual(line.get('directions_original',line['directions']),old['directions'])
            if line['directions'].get('D'):
                self.assertIn(line['directions_source']['D'],('verified','inferred_twin','inferred_reverse'))

    def test_bad_input_is_400(self):
        for params in ({"daily_trips":-1},{"speeds_kph":[0]*5},{"seed":float('nan')},{"demand_level":"bad"},{"sample_min":0}):
            response=self.client.post('/api/simulate',json={"lines":self.lines[:1],"params":params})
            self.assertEqual(response.status_code,400,response.get_json())
        line=copy.deepcopy(self.lines[0]);line["headways"][0]=0
        self.assertEqual(self.client.post('/api/simulate',json={"lines":[line]}).status_code,400)
        line=copy.deepcopy(self.lines[0]);line["directions"]["G"][0]='unknown'
        self.assertEqual(self.client.post('/api/simulate',json={"lines":[line]}).status_code,400)

    def test_scenario_roundtrip_and_legacy(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as folder, patch.object(server,'SCEN_DIR',folder):
            p={"daily_trips":123,"speed_level":"low"}
            self.assertEqual(self.client.post('/api/scenarios',json={"name":"test","lines":self.lines[:1],"params":p}).status_code,200)
            result=self.client.get('/api/scenarios/test').get_json()
            self.assertEqual(result["lines"],self.lines[:1]);self.assertEqual(result["params"]["daily_trips"],123)
            Path(folder,'legacy.json').write_text(json.dumps({"name":"legacy","lines":self.lines[:1]}),encoding='utf-8')
            self.assertEqual(self.client.get('/api/scenarios/legacy').status_code,200)

    def test_saved_observation_day_cannot_leak_across_imports(self):
        sid=next(iter(server.get_stops()))
        result={"params":{"simulation_date":"2026-10-13","day_type":"weekday"},"stop_events":{}}
        text=','.join(observations.COLUMNS)+f'\n{sid},2026-10-13,07:00,15,0,0,0,0,,kalibrasyon\n'
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as folder, patch.object(server,'DATA',folder):
            server.JOBS['test-observation']={"status":"done","result":result}
            try:
                self.assertEqual(self.client.post('/api/observations/compare',json={"run_id":"test-observation","csv":text}).status_code,200)
                self.assertEqual(self.client.post('/api/observations/compare',json={"run_id":"test-observation","csv":text.replace('kalibrasyon','dogrulama')}).status_code,400)
            finally: server.JOBS.pop('test-observation')

    def test_optimizer_preserves_geometry_and_budget(self):
        line=self.lines[0]
        changed=optimizer._apply([line],[line['id']],[3],{line['id']:[12]*5})[0]
        self.assertEqual(changed['geometry'],line['geometry'])
        self.assertEqual(changed['source_url'],line['source_url'])
        self.assertEqual(sum(optimizer._allocate([1,1,1],4,[1,100,1])),4)


class MoreAccountingTests(unittest.TestCase):
    setUp = test_simulation.AccountingTests.setUp
    run_trips = test_simulation.AccountingTests.run_trips
    def test_queue_peak_between_samples(self):
        self.line['capacity']=20; self.line['service_end']='06:01'
        r=self.run_trips([(361,'B','C')]*10,sample_min=60)
        self.assertEqual(r['stops']['B']['max_queue'],10)
        self.assertEqual(r['stops']['B']['boardings'],10)

    def test_onboard_at_cutoff_not_completed(self):
        self.stops['C']['lon']=32
        r=self.run_trips([(360,'A','C')],speeds_kph=[3]*5)
        self.assertEqual(r['kpi']['trips_served'],0)
        self.assertEqual(r['kpi']['trips_onboard'],1)

    def test_transfer_abandonment_conserved(self):
        from sim import engine
        self.line['directions']['G']=['A','B'];self.line['service_end']='06:01'
        other={**self.line,'id':'other','directions':{'G':['B','C']},'service_start':'10:00','service_end':'10:01'}
        with patch('sim.demand.generate',return_value=([(360,'A','C')],{})):
            r=engine.simulate(self.stops,[self.line,other],{'max_wait_min':10})
        self.assertEqual(r['kpi']['trips_abandoned'],1)
        self.assertEqual(r['kpi']['boardings'],1)
        self.assertEqual(r['kpi']['alightings'],1)
        self.assertEqual(r['kpi']['transfers'],1)


if __name__ == '__main__':
    unittest.main()
