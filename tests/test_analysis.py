from datetime import date, timedelta
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from sssports.analysis_view import with_environment, weather_key, scenario
from sssports.conditions import comparison_factors
from sssports.model import RecoveryReading, compare_recovery, forecast, load_state, recovery_readings
from sssports.weather import fetch_weather, parse_weather


class AnalysisTests(unittest.TestCase):
    today = date(2026, 12, 16)

    def test_past_start_uses_available_morning_values_without_race_day_load(self):
        day = self.today.isoformat()
        baseline = { (self.today - timedelta(days=i)).isoformat(): {
            "load": 24, "sleep": 8, "rhr": 48
        } for i in range(1, 25)}
        daily = {**baseline, day: {"load": 240, "sleep": 5, "rhr": 65}}
        before = recovery_readings(daily, self.today, before_race=True)
        self.assertEqual(before["sleep"].value, 5)
        self.assertEqual(before["rhr"].value, 48)
        self.assertEqual(load_state(daily, self.today, before_race=True)[2], 0)
        self.assertLess(load_state(daily, self.today, before_race=True)[3], load_state(daily, self.today)[3])

    def test_baseline_weights_explain_a_slower_prediction_than_the_latest_start(self):
        races = [{"date": (self.today - timedelta(days=age)).isoformat(), "distance": 5000,
                  "seconds": seconds}
                 for age, seconds in [(7, 412), (21, 435), (28, 430)]]
        result = forecast(races, 5000, {}, self.today, 0)
        history = result.baseline_days
        self.assertAlmostEqual(sum(row.weight for row in history), 1.0)
        self.assertGreater(history[0].weight, history[-1].weight)
        self.assertAlmostEqual(sum(row.weight * (row.used_time - 412) for row in history),
                               result.baseline - 412)
        self.assertGreater(result.baseline, 412)

    def test_recovery_limit_can_cancel_changes_in_the_individual_signals(self):
        def readings(hrv_debt):
            return {key: RecoveryReading(key, "", self.today, None, None, debt)
                    for key, debt in {"hrv": hrv_debt, "sleep": -0.75, "rhr": -0.25}.items()}

        individual, now, past, limit = compare_recovery(readings(-0.15), readings(-0.30), 420, 0)
        self.assertGreater(individual["hrv"], 0)
        self.assertAlmostEqual(now, -2.016)
        self.assertAlmostEqual(now, past)
        self.assertAlmostEqual(sum(individual.values()) + limit, now - past)

    def test_pressure_temperature_and_rated_ice_change_prediction(self):
        past = {"pressure": 980, "temperature": -8}
        future = {"pressure": 1000, "temperature": 0}
        indoor = comparison_factors(40, past, future, 0, 1)
        self.assertGreater(indoor["Давление"], 0)
        self.assertAlmostEqual(indoor["Лёд"], 0.4)
        self.assertIsNone(indoor["Температура воздуха"])
        self.assertLess(comparison_factors(40, past, future, both_outdoor=True)["Температура воздуха"], 0)
        self.assertIsNone(comparison_factors(40, {}, future)["Давление"])
        self.assertIsNone(comparison_factors(40, past, future, target_ice=2)["Лёд"])

    def test_forecast_points_and_analysis_use_the_same_conditions(self):
        race = {"distance": 500, "date": "2026-12-10", "seconds": 41.0, "location": "Moscow (RUS)"}
        app = SimpleNamespace(data={"skater": {"races": [race]}}, distance=SimpleNamespace(get=lambda: "500"),
                              comparison_race=None, rink_weather={})
        original = forecast([race], 500, {}, self.today, 1)
        target_day = original.points[-1].day.isoformat()
        key = weather_key(self.today, scenario(app, self.today))
        app.rink_weather[key] = ({target_day: {"pressure": 1000}}, {"pressure": 980}, [])
        adjusted = with_environment(app, self.today, original)
        delta = comparison_factors(original.baseline, {"pressure": 980}, {"pressure": 1000})["Давление"]
        self.assertAlmostEqual(adjusted.points[-1].time, original.points[-1].time + delta)
        self.assertEqual(adjusted.points[0].time, original.points[0].time)
        p = original.points[-1]
        self.assertAlmostEqual(p.time, original.baseline + p.recovery + p.fatigue + p.plan_effect + p.limit_effect)

    def test_weather_archive_requests_race_day_and_keeps_missing_values(self):
        day = self.today - timedelta(days=24)

        def reply(host, path, query):
            if path == "search":
                self.assertEqual(query["countryCode"], "RU")
                return {"results": [{"name": "Moscow", "country_code": "RU", "latitude": 55.75, "longitude": 37.62}]}
            if path == "archive":
                self.assertEqual(query["start_date"], day.isoformat())
                self.assertEqual(query["start_date"], query["end_date"])
                return {"daily": {"time": [day.isoformat()], "surface_pressure_mean": [985.2]}}
            return {"daily": {"time": [self.today.isoformat()], "surface_pressure_mean": [1004.3],
                              "temperature_2m_mean": [None], "wind_speed_10m_max": [15]}}

        with patch("sssports.weather.weather_json", side_effect=reply) as request:
            current, past, issues = fetch_weather("Arena | Moscow (RUS)", "Arena | Moscow (RUS)", day, self.today)
        self.assertEqual(request.call_count, 3)
        self.assertEqual(past["pressure"], 985.2)
        self.assertEqual(current[self.today.isoformat()]["wind"], 15)
        self.assertNotIn("temperature", current[self.today.isoformat()])
        self.assertEqual(issues, [])
        self.assertEqual(parse_weather({}, "city", "archive"), {})
