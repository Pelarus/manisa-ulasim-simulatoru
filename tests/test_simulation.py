import copy
import unittest
from unittest.mock import patch
from sim import engine


class AccountingTests(unittest.TestCase):
    def setUp(self):
        self.stops = {s: {"id": s, "name": s, "lat": 38.6, "lon": 27.4 + i * .01}
                      for i, s in enumerate("ABC")}
        self.line = {"id": "test", "name": "Test", "directions": {"G": list("ABC"), "D": []},
                     "fleet": 2, "capacity": 1, "headways": [10]*5,
                     "service_start": "06:00", "service_end": "06:11", "layover_min": 0}

    def run_trips(self, trips, **params):
        with patch("sim.demand.generate", return_value=(trips, {})):
            return engine.simulate(self.stops, [self.line], {"seed": 42, "max_wait_min": 35, **params})

    def test_alighting_releases_capacity(self):
        self.line["service_end"] = "06:01"
        r = self.run_trips([(360, "A", "B"), (361, "B", "C")])
        self.assertEqual(r["kpi"]["trips_served"], 2)
        self.assertEqual(r["kpi"]["denied_events"], 0)
        self.assertEqual(r["kpi"]["boardings"], r["kpi"]["alightings"])

    def test_two_missed_buses_one_person(self):
        r = self.run_trips([(360, "A", "C"), (361, "B", "C"), (370, "A", "C")])
        self.assertEqual(r["kpi"]["denied_events"], 2)
        self.assertEqual(r["kpi"]["denied_unique_passengers"], 1)
        self.assertEqual(r["kpi"]["trips_abandoned"], 1)
        self.assertEqual(r["stops"]["B"]["max_queue"], 1)

    def test_repeatable_and_bounded(self):
        trips = [(360, "A", "C"), (361, "B", "C"), (370, "A", "C")]
        a, b = self.run_trips(trips), self.run_trips(trips)
        self.assertEqual(a["kpi"], b["kpi"])
        self.assertTrue(all(0 <= bus["load"] <= 1 for snapshot in a["buses"] for bus in snapshot))

    def test_repeated_stop_only_boards_for_downstream_destination(self):
        self.line["directions"]["G"] = ["A", "B", "A", "C"]
        self.line["service_end"] = "06:01"
        r = self.run_trips([(364, "A", "B")])
        self.assertEqual(r["kpi"]["boardings"], 0)
        self.assertEqual(r["kpi"]["trips_abandoned"], 1)



class TimetableTests(unittest.TestCase):
    def setUp(self):
        self.line = {"id": "t", "headways": [30] * 5, "service_start": "06:00", "service_end": "23:30",
                     "directions": {"G": ["A", "B"], "D": ["B", "A"]},
                     "timetable": {"basis_headways": [30] * 5,
                                   "weekday": {"G": [400, 300, 450, 1420], "D": [410]},
                                   "weekend": {"G": [500], "D": []}}}

    def test_published_departures_used_while_headways_unchanged(self):
        from sim import network
        self.assertEqual(network.timetable_times(self.line, "G", {}), [400, 450])
        self.assertEqual(network.timetable_times(self.line, "G", {"day_type": "weekend"}), [500])
        self.assertIsNone(network.timetable_times(self.line, "G", {"headway_factor": 1.25}))
        self.line["headways"] = [20] * 5
        self.assertIsNone(network.timetable_times(self.line, "G", {}))

    def test_engine_plans_timetable_departures(self):
        stops = {s: {"id": s, "name": s, "lat": 38.6, "lon": 27.4 + i * .01} for i, s in enumerate("AB")}
        line = {**self.line, "name": "T", "fleet": 2, "capacity": 10, "layover_min": 0}
        with patch("sim.demand.generate", return_value=([], {})):
            r = engine.simulate(stops, [line], {"seed": 1})
        self.assertEqual(r["lines"][0]["departures_planned"], 3)


if __name__ == "__main__":
    unittest.main()
