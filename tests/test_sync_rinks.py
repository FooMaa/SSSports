from datetime import date, timedelta
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from sssports import sources, storage
from sssports.analysis_view import environment, race_choice, scenario, weather_key
from sssports.model import forecast
from sssports.venues import Track, kind_catalog, race_kind, target_kind


TODAY = date(2026, 12, 16)


def race(age, value, kind, site="Kolomna"):
    return {"date": (TODAY - timedelta(days=age)).isoformat(), "distance": 5000,
            "seconds": value, "kind": kind, "location": site}


class RinkForecastTests(unittest.TestCase):
    def test_filter_precedes_median_spread_and_twelve_date_cutoff(self):
        indoor = [race(23, 411, "Крытый"), race(33, 416, "Крытый"), race(50, 408, "Крытый")]
        extra = [race(age, 470, "Открытый", "Kirov") for age in range(1, 24)]
        extra.append(race(23, 390, None, "Unknown"))
        a = forecast(indoor, 5000, {}, TODAY, 5, target_kind="Крытый")
        b = forecast(indoor + extra, 5000, {}, TODAY, 5, target_kind="Крытый")
        self.assertEqual(a.baseline_days, b.baseline_days)
        self.assertEqual(a.points, b.points)
        self.assertEqual(len(b.excluded), 24)
        self.assertEqual(b.race_count, 3)
        outdoor = forecast(indoor + extra, 5000, {}, TODAY, 5, target_kind="Открытый")
        self.assertEqual(outdoor.race_count, 12)
        self.assertAlmostEqual(outdoor.baseline, 470)

    def test_fallback_is_explicit_and_uncertainty_is_wider(self):
        runs = [race(12, 440, "Открытый", "Kirov")]
        result = forecast(runs, 5000, {}, TODAY, 0, target_kind="Крытый")
        self.assertIn("Предварительная", result.rink_note)
        self.assertGreaterEqual(result.points[0].margin, 440 * .05)

    def test_auto_and_explicit_outdoor_reference_do_not_mix_conditions(self):
        outside = race(2, 440, "Открытый", "Kirov")
        inside = race(23, 410, "Крытый")
        data = {"skater": {"races": [outside, inside]}, "start_conditions": {"rink": "Kolomna"}}
        app = SimpleNamespace(data=data, distance=SimpleNamespace(get=lambda: "5000"),
                              comparison_race=None, rink_weather={})
        self.assertEqual(race_choice(app, TODAY)[1], inside)
        app.comparison_race = outside
        key = weather_key(TODAY, scenario(app, TODAY))
        app.rink_weather[key] = ({TODAY.isoformat(): {"pressure": 1040}}, {"pressure": 970}, [])
        effects, past, target = environment(app, TODAY, 410, TODAY)
        self.assertEqual(target["pressure"] - past["pressure"], 70)
        self.assertTrue(all(v is None for v in effects.values()))

    def test_manual_override_and_cached_catalog(self):
        row = race(4, 420, None, "Saint Petersburg")
        row["track_id"] = 257
        self.assertEqual(race_kind({}, row), "Открытый")
        future = {"start_conditions": {"rinks": {"Saint Petersburg": {"kind": "Крытый"}}}}
        self.assertEqual(target_kind(future, "Saint Petersburg"), "Крытый")
        self.assertEqual(race_kind(future, row), "Открытый")
        data = {"start_conditions": {"references": {"5000|2026-12-12|Saint Petersburg": {"kind": "Крытый"}}}}
        self.assertEqual(race_kind(data, row), "Крытый")
        self.assertEqual(target_kind({}, "Коломна"), "Крытый")
        self.assertIsNone(target_kind({}, "Другой стадион | Коломна"))
        tracks = {999: Track(999, "Example", "NOR")}
        data["track_kinds"] = kind_catalog(tracks, [dict(city="Example", country="NOR", isOutdoor=True)])
        self.assertEqual(target_kind(data, "Example (NOR)"), "Открытый")


class GarminTests(unittest.TestCase):
    def test_pages_overlap_and_exact_multiple(self):
        starts = []
        def page(path, params):
            offset = params["start"]
            starts.append(offset)
            return [{"activityId": i + 1} for i in range(offset, offset + 99)] if offset < 198 else []
        self.assertEqual(len(sources.garmin_activities(page, "/", {})), 198)
        self.assertEqual(starts, [0, 99, 198])
        first = [{"activityId": i} for i in range(1, 100)]
        rows = sources.garmin_activities(lambda p, q: first if q["start"] == 0 else
                                         [{"activityId": "99"}, {"activityId": 100}], "/", {})
        self.assertEqual(len(rows), 100)
        with self.assertRaises(sources.SourceError):
            sources.garmin_activities(lambda p, q: first, "/", {})

    def test_all_sources_full_refresh_and_failures_preserve_previous(self):
        day = TODAY.isoformat()
        old = {"daily": {day: {"load": 24, "sleep": 7, "activities": [{"id": "old"}]}},
               "garmin_coverage": {key: sources.calendar_days(TODAY-timedelta(days=729), TODAY)
                                   for key in sources.GARMIN_SOURCES}}
        fail = False
        def reply(base, path, query=None, **options):
            if "biometric" in path:
                return [{"sport": "DEFAULT", "maxHeartRateUsed": 200}]
            if "activitylist" in path:
                if query["endDate"] != day:
                    return []
                if fail and query["start"]:
                    raise sources.SourceError("Interrupted")
                return [{"activityId": n + 1, "startTimeLocal": day + " 10:00:00", "duration": 120}
                        for n in range(query["start"], min(221, query["start"] + query["limit"]))]
            if "sleep-service" in path:
                if fail:
                    return None
                return [{"calendarDate": day, "sleepTimeSeconds": 28800}]
            if "hrv-service" in path:
                return {"hrvSummaries": [{"calendarDate": day, "lastNightAvg": 60}]}
            if "usersummary" in path:
                return {"data": [{"calendarDate": day, "heartRate": {"restingValue": 50}}]}
            if "weight-service" in path:
                return [{"calendarDate": day, "weight": 74}]
            if "metrics-service" in path:
                return [{"generic": {"calendarDate": day, "vo2MaxValue": 59}}]
            self.fail(path)
        with patch("sssports.sources.request", side_effect=reply):
            data, errors = sources.sync_garmin("key", TODAY, previous=old, full=True, token="test")
            self.assertFalse(errors)
            self.assertEqual(data["garmin_report"]["Тренировки"]["pages"], 3)
            self.assertEqual(data["garmin_report"][sources.ZONES]["count"], 1)
            for name in sources.GARMIN_SOURCES:
                self.assertEqual(data["garmin_report"][name]["days"], 730)
            self.assertEqual(len(data["daily"][day]["activities"]), 221)
            self.assertEqual([data["daily"][day][k] for k in ("hrv", "sleep", "weight", "vo2", "rhr")],
                             [60, 8, 74, 59, 50])
            fail = True
            partial, errors = sources.sync_garmin("key", TODAY, previous=old, token="test")
            self.assertEqual(set(errors), {"Тренировки", "Сон"})
            self.assertEqual(partial["daily"][day]["activities"], [{"id": "old"}])
            self.assertEqual(partial["daily"][day]["sleep"], 7)
            self.assertNotIn(day, partial["garmin_coverage"]["Тренировки"])
            self.assertEqual(partial["daily"][day]["weight"], 74)

    def test_system_storage_and_session_isolation(self):
        vault = {}
        with patch.object(storage.keyring, "get_password", side_effect=lambda s, a: vault.get(a)), \
                patch.object(storage.keyring, "set_password", side_effect=lambda s, a, v: vault.update({a: v})), \
                patch.object(storage.keyring, "delete_password", side_effect=lambda s, a: vault.pop(a)):
            self.assertTrue(storage.write_key("private"))
            storage.write_session("private", "cache")
            self.assertIsNone(storage.read_session("different"))
            self.assertEqual(storage.read_key(), "private")
            self.assertEqual(storage.read_session("private"), "cache")
            with patch("sssports.storage.time", return_value=1e12):
                self.assertIsNone(storage.read_session("private"))
            self.assertTrue(storage.delete_key())
            self.assertFalse(vault)

    def test_cached_session_renewed_once_after_401(self):
        with patch.object(storage, "read_session", return_value="previous"), \
                patch.object(storage, "delete_secret"), patch.object(storage, "write_session") as save, \
                patch.object(sources, "garmin_key_token", return_value="fresh") as auth, \
                patch.object(sources, "sync_garmin", side_effect=[sources.SourceError("401", 401), ({}, [])]):
            sources.sync_local_garmin("key", TODAY)
            auth.assert_called_once_with("key")
            save.assert_called_once_with("key", "fresh")
