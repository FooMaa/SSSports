from datetime import date, timedelta
from unittest import TestCase
from unittest.mock import patch
from tempfile import TemporaryDirectory
from pathlib import Path

from sssports import storage
from sssports.model import forecast, fatigue_coefficient
from sssports.sources import normalize_garmin, sync_garmin
from sssports.training import (DAILY_RETENTION, combine, imported_activities, make_block, measure,
                               preparation, sport_summary, training_days, validate_entry)


class TrainingTests(TestCase):
    today = date(2026, 12, 16)

    def day(self, age):
        return (self.today - timedelta(days=age)).isoformat()

    def session(self, **fields):
        return dict(dict(id="1", date=self.day(1), time="10:00", minutes=50, sport="Лёд",
                         hr=145, peak=180, zones=[0, 0, 0, 0, 0]), **fields)

    def note(self, **fields):
        return dict(self.session(id="A", hr=None, peak=None, link="auto", blocks=[]), **fields)

    def test_import_ice_from_name_and_strength_volume(self):
        stamp = self.day(0) + " 12:00:00"
        ice = dict(activityId=1, activityName="Тренировка на льду", activityType={"typeKey": "other"},
                   duration=3600, averageHR=148, maxHR=190, startTimeLocal=stamp, hrTimeInZone_4=640)
        weights = dict(activityId=2, activityType={"typeKey": "strength_training"}, duration=1500,
                       startTimeLocal=stamp, summarizedExerciseSets=[{"reps": 12, "volume": 1200000}])
        data = normalize_garmin({"Тренировки": [ice, ice, weights]}, self.today, self.today)
        a, b = data[self.day(0)]["activities"]
        self.assertEqual((a["sport"], a["hr"], a["peak"]), ("Лёд", 148, 190))
        self.assertAlmostEqual(a["zones"][3], 640 / 60)
        self.assertEqual((b["sport"], b["reps"], b["volume"]), ("Силовая", 12, 1200))
        self.assertEqual(data[self.day(0)]["minutes"], 85)

    def test_old_coverage_without_sessions_is_refetched(self):
        old = self.day(35)
        previous = {"daily": {old: {"load": 24, "minutes": 60}},
                    "garmin_coverage": {"Тренировки": [old]}, "diary": [self.note()]}
        def reply(base, path, query=None, **kwargs):
            if "activitylist" in path and query["startDate"] <= old <= query["endDate"]:
                return [dict(activityId=1, startTimeLocal=old + " 10:00:00", duration=3600)]
            if "hrv-service" in path or "usersummary" in path:
                return {}
            return []
        with patch("sssports.sources.garmin_key_token", return_value="token"), \
                patch("sssports.sources.request", side_effect=reply):
            result, _ = sync_garmin("", self.today, previous=previous)
        self.assertEqual(len(result["daily"][old]["activities"]), 1)
        self.assertNotIn("activities", previous["daily"][old])
        self.assertNotIn("diary", result)

    def test_auto_link_and_manual_override_use_one_activity(self):
        a = self.session()
        note = self.note(time="10:15", minutes=49, hr=130)
        linked, = combine([a], [note])
        self.assertEqual(linked["hr"], 145)
        self.assertEqual(linked["minutes"], 49)
        self.assertEqual(linked["origin"], "Автосвязь")
        manual, = combine([a], [{**note, "sport": "ОФП", "link": "1"}])
        self.assertEqual(manual["sport"], "ОФП")
        for field in ({"sport": "Бег"}, {"time": "11:00"}, {"minutes": 10},
                      {"date": self.day(2)}, {"link": None}):
            self.assertEqual(len(combine([a], [{**note, **field}])), 2)

    def test_ambiguous_match_after_sync_does_not_double_count(self):
        daily = {self.day(1): {"activities": [self.session(), self.session(id="2")], "load": 50}}
        data = {"daily": daily, "diary": [self.note()]}
        sessions = combine(imported_activities(data), data["diary"])
        self.assertEqual(sum(bool(s.get("pending")) for s in sessions), 1)
        self.assertEqual(training_days(data)[self.day(1)]["minutes"], 100)
        data["diary"][0]["link"] = "2"
        self.assertEqual(training_days(data)[self.day(1)]["minutes"], 100)

    def test_laps_power_and_strength_change_load(self):
        def load(b):
            return measure(self.session(blocks=[b]))["load"]
        def laps(times):
            return make_block("Круги", 3, times=times, meters="400")
        self.assertGreater(load(laps("31,5 32 32,2")), load(laps("41")))
        self.assertEqual(measure(self.session(blocks=[laps("35")]))["meters"], 1200)
        def bike(watts):
            return make_block("Ускорения", 6, times="1:10", watts=watts, rest="60")
        self.assertGreater(load(bike(350)), load(bike(180)))
        def squats(kg):
            return make_block("Упражнение", 4, exercise="Присед", reps=6, kg=kg)
        self.assertGreater(load(squats(110)), load(squats(40)))
        summary = measure(self.session(volume=2400, reps=24, blocks=[squats(100)]))
        self.assertEqual((summary["volume"], summary["reps"]), (2400, 24))

    def test_validate_bad_inputs(self):
        for times in ("30 32", "1:60", "nan", "0:00", "-5", ""):
            with self.assertRaises(ValueError):
                make_block("Круги", 3, times=times, meters=400)
        for kwargs in ({"date": self.day(-1)}, {"hr": 170, "peak": 120},
                       {"blocks": [make_block("Ускорения", 10, times="300", rest=90)]}):
            with self.assertRaises(ValueError):
                validate_entry(self.note(**kwargs), self.today)

    def test_weighted_heart_rate_and_zones_affect_estimate(self):
        self.assertGreater(measure(self.session(hr=160))["load"], measure(self.session(hr=130))["load"])
        hard = self.session(zones=[0, 0, 0, 0, 50])
        easy = self.session(zones=[50, 0, 0, 0, 0])
        self.assertGreater(measure(hard)["load"], measure(easy)["load"])
        daily = {self.day(i): {"rhr": 47} for i in range(2, 8)}
        daily[self.day(1)] = {"activities": [hard]}
        daily[self.day(0)] = {"rhr": 120}
        self.assertEqual(imported_activities({"daily": daily})[0]["resting"], 47)
        self.assertNotIn("resting", hard)

    def test_persistence_reload_and_no_mutation(self):
        note = self.note(blocks=[make_block("Круги", 3, meters=400, times="35 34 33")])
        data = {"diary": [note], "daily": {self.day(1): {"activities": [self.session()]}}}
        with TemporaryDirectory() as tmp, patch("sssports.storage.directory", return_value=Path(tmp)):
            storage.save(data)
            restored = storage.load()
        self.assertEqual(training_days(restored)[self.day(1)]["minutes"], 50)
        self.assertEqual(restored, data)

    def test_sparse_diary_counts_and_past_race_day_excluded(self):
        races = [{"date": self.day(5), "distance": 5000, "seconds": 415}]
        empty = forecast(races, 5000, {}, self.today, 0)
        data = {"diary": [self.note(id=str(i), date=self.day(i), rpe=7) for i in (0, 1, 5, 6, 13)]}
        daily = training_days(data)
        projected = forecast(races, 5000, daily, self.today, 0)
        self.assertGreater(projected.points[0].time, empty.points[0].time)
        self.assertFalse(preparation(daily, self.today)["known"])
        past = preparation(daily, date.fromisoformat(self.day(5)), before_race=True)
        self.assertEqual([s["date"] for s, _ in past["rows"]], [self.day(6)])

    def test_breakdown_after_cap_matches_forecast_and_plan_decay(self):
        daily = {self.day(i): {"load": 15, "minutes": 45, "hrv": 55, "sleep": 8} for i in range(40)}
        notes = [self.note(id=str(i), date=self.day(i), minutes=180, rpe=10) for i in (0, 1, 2)]
        daily = training_days({"daily": daily, "diary": notes})
        result = forecast([{"date": self.day(9), "distance": 5000, "seconds": 410}], 5000, daily, self.today, 3)
        state = preparation(daily, self.today)
        self.assertLess(state["cap"], 1)
        factor = result.baseline * fatigue_coefficient(5000)
        current = sum(s["seconds"] for s in sport_summary(state, factor).values())
        self.assertAlmostEqual(current, result.points[0].fatigue)
        projected = sum(s["seconds"] for s in sport_summary(state, factor, 3).values())
        self.assertAlmostEqual(current * DAILY_RETENTION ** 3, projected)
        self.assertGreaterEqual(result.points[-1].fatigue + 1e-8, projected)
