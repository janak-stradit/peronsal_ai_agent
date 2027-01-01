"""The printed timetable. No network, no database. Run: python -m unittest tests.test_trains -v"""
from __future__ import annotations

import unittest
from datetime import date

from personal_ai.sections import trains

SATURDAY, THURSDAY = date(2027, 1, 2), date(2027, 1, 7)


class TheTimetable(unittest.TestCase):
    def numbers(self, *args):
        return [t["number"] for t in trains.between(*args)]

    def test_cities_old_names_and_codes(self):
        self.assertTrue({"new delhi", "nizamuddin", "h nizamuddin"} <= trains.places("Delhi"))
        self.assertEqual(trains.places("Bangalore"), trains.places("Bengaluru"))
        self.assertEqual(trains.places("PUNE"), {"pune"})
        self.assertGreater(len(trains.places("Jhansi")), 3)          # one station, printed with several spellings
        self.assertEqual(trains.places("Zzyzx"), set())
        self.assertEqual(trains.places(""), set())
        self.assertIn("Ahmedabad", trains.like("Ahmdabad"))

    def test_only_the_days_it_runs(self):
        self.assertIn("22436", self.numbers("New Delhi", "Varanasi", SATURDAY))
        self.assertNotIn("22436", self.numbers("New Delhi", "Varanasi", THURSDAY))

    def test_days_are_those_at_the_station_they_board(self):
        t = {"days": ["MON"], "stops": []}
        stop = [None, "B", "01:00", "01:05", 2, None]
        self.assertEqual(trains._days_at(t, stop), "Tue")
        self.assertTrue(trains._runs(t, stop, date(2027, 1, 5)))
        self.assertFalse(trains._runs(t, stop, date(2027, 1, 4)))

    def test_unsure_is_said_and_not_hidden(self):
        found = trains.between("Pune", "Ahmedabad", SATURDAY)
        self.assertTrue([t for t in found if not t["sure"] and not t["days"]])

    def test_times_of_the_season(self):
        t = {"days": ["MON"], "valid": {"from": "11-01", "to": "06-09"}, "stops": []}
        stop = [None, "A", None, "10:00", 1, None]
        self.assertTrue(trains._runs(t, stop, date(2027, 1, 4)))
        self.assertFalse(trains._runs(t, stop, date(2027, 7, 5)))

    def test_without_a_day_only_this_season(self):
        found = [(t["number"], t["leaves"]) for t in trains.between("Mumbai", "Goa")]
        self.assertTrue(found)
        self.assertEqual(len({n for n, _ in found}), len(found))

    def test_after_a_time_and_in_order(self):
        found = trains.between("Mumbai", "Pune", SATURDAY, "18:00")
        self.assertTrue(found and all(t["leaves"] >= "18:00" for t in found))
        self.assertEqual([t["leaves"] for t in found], sorted(t["leaves"] for t in found))

    def test_how_long_it_takes(self):
        fast = {t["number"]: t["takes"] for t in trains.between("Mumbai", "Delhi", SATURDAY) + trains.between("Mumbai", "Goa", SATURDAY)}
        self.assertEqual((fast["12951"], fast["22229"]), (932, 400))

    def test_every_journey_time_agrees_with_the_clock(self):
        for t in trains._all()[0]:
            stops = [s for s in t["stops"] if s[2] or s[3]]
            if len(stops) > 1 and stops[0][3]:
                takes = trains._takes(stops[0], stops[-1], t["stops"])
                self.assertEqual((takes - trains._minutes(stops[-1][2] or stops[-1][3]) + trains._minutes(stops[0][3])) % 1440, 0, t["n"])

    def test_one_train(self):
        self.assertEqual(trains.train("train 12951")["stops"][-1]["name"], "New Delhi")
        self.assertIn("Deccan Queen", trains.train("Deccan Queen")["name"])
        self.assertIsNone(trains.train("99999"))
        self.assertIsNone(trains.train("the train"))

    def test_same_place(self):
        self.assertEqual(trains.between("Pune", "Pune"), [])


if __name__ == "__main__":
    unittest.main()
