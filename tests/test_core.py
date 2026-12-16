from datetime import date, timedelta
import unittest
from unittest.mock import patch

from sssports.model import HIGH, MODERATE, RACE, clock_time, forecast
from sssports.sources import (
    GARMIN_HISTORY_DAYS, GARMIN_REFRESH_DAYS, GARMIN_SOURCES, SkaterPage, SourceError,
    garmin_key_token, normalize_garmin, race_seconds, skater_id, sync_garmin,
)


class SourceTests(unittest.TestCase):
    def test_garmin_token_response_is_plain_text(self):
        with patch("sssports.sources.request", return_value=" abc.def.xyz\n") as request:
            self.assertEqual(garmin_key_token("personal-key"), "abc.def.xyz")
        self.assertEqual(request.call_args.kwargs["auth"], "ApiKey personal-key")
        self.assertEqual(request.call_args.kwargs["response_type"], "text")

    def test_garmin_dated_sleep_weight_and_activity(self):
        today = date(2026, 12, 16)
        day = today.isoformat()
        data = {
            "Сон": [{"calendarDate": day, "sleepTimeSeconds": 28800}],
            "ВСР": {"hrvSummaries": [{"calendarDate": day, "lastNightAvg": 60}]},
            "Пульс и самочувствие": {"data": [{"calendarDate": day, "heartRate": {"restingValue": 50}}]},
            "Вес": [{"calendarDate": day, "weight": 74600, "timestampGMT": 2},
                    {"calendarDate": day, "weight": 75, "timestampGMT": 1}],
            "Тренировки": [{"activityId": 81, "startTimeLocal": day + " 10:00:00", "duration": 3600,
                            "averageHR": 150, "activityType": {"typeKey": "cycling"}}] * 2,
            "Пульсовые зоны": [{"sport": "CYCLING", "restingHeartRateUsed": 50, "maxHeartRateUsed": 200}],
        }
        daily = normalize_garmin(data, today - timedelta(days=29), today)
        self.assertEqual(daily[day]["sleep"], 8)
        self.assertEqual(daily[day]["weight"], 74.6)
        self.assertEqual(daily[day]["rhr"], 50)
        self.assertEqual(daily[day]["hrv"], 60)
        self.assertEqual(daily[day]["minutes"], 60)
        self.assertAlmostEqual(daily[day]["load"], 26.6666667)
        self.assertEqual(daily["2026-12-15"]["load"], 0)

    def test_garmin_backfills_two_years_and_retries_only_missing_windows(self):
        today = date(2026, 12, 16)
        first = (today - timedelta(days=GARMIN_HISTORY_DAYS - 1)).isoformat()
        missing = today - timedelta(days=30)
        old_sleep = missing.isoformat()
        fail_old_sleep = True
        requests = []

        def fake_request(base, path, query=None, **options):
            if path.startswith("/biometric-service/"):
                return []
            if query:
                start, end = query["startDate"], query["endDate"]
                requests.append((path, start, end))
            else:
                path, start, end = path.rsplit("/", 2)
                requests.append((path, start, end))
            if path.endswith("dailySleepSummariesByDate"):
                if start <= old_sleep <= end:
                    if fail_old_sleep:
                        raise SourceError("Garmin: HTTP 503", 503)
                    return [{"calendarDate": old_sleep, "sleepTimeSeconds": 28800}]
                return []
            if path.endswith("dailysummaries"):
                return {"data": [{"calendarDate": first, "heartRate": {"restingValue": 50}}]
                        if start <= first <= end else []}
            if path.endswith("/hrv/daily"):
                return {"hrvSummaries": []}
            return []

        with patch("sssports.sources.garmin_key_token", return_value="token"), \
                patch("sssports.sources.request", side_effect=fake_request):
            initial, errors = sync_garmin("key", today, previous={"daily": {old_sleep: {"sleep": 7}}})
            self.assertEqual(errors, ["Сон"])
            self.assertEqual(initial["daily"][first]["rhr"], 50)
            self.assertEqual(initial["daily"][old_sleep]["sleep"], 7)
            self.assertNotIn(old_sleep, initial["garmin_coverage"]["Сон"])
            self.assertEqual(len(initial["garmin_coverage"]["Тренировки"]), GARMIN_HISTORY_DAYS)
            limits = {path.split("/{")[0]: limit for limit, path, _ in GARMIN_SOURCES.values()}
            for path, start, end in requests:
                self.assertLessEqual((date.fromisoformat(end) - date.fromisoformat(start)).days + 1, limits[path])

            fail_old_sleep = False
            requests.clear()
            updated, errors = sync_garmin("key", today, previous=initial)
            self.assertEqual(errors, [])
            self.assertEqual(updated["daily"][old_sleep]["sleep"], 8)
            self.assertEqual(updated["daily"][first]["rhr"], 50)
            self.assertEqual(len(updated["garmin_coverage"]["Сон"]), GARMIN_HISTORY_DAYS)
            self.assertEqual(len(requests), len(GARMIN_SOURCES) + 1)

            requests.clear()
            sync_garmin("key", today, previous=updated)
            recent = (today - timedelta(days=GARMIN_REFRESH_DAYS - 1)).isoformat()
            self.assertEqual(len(requests), len(GARMIN_SOURCES))
            self.assertTrue(all(start == recent and end == today.isoformat() for _, start, end in requests))

    def test_profile_url_must_target_known_site(self):
        self.assertEqual(skater_id("https://www.speedskatingresults.com/index.php?p=17&s=1010"), 1010)
        with self.assertRaises(SourceError):
            skater_id("https://speedskatingresults.com@localhost/index.php?p=17&s=1010")

    def test_distance_table_and_time_notation(self):
        page = SkaterPage('''
            <h1 class="underline">Ada Example</h1>
            <table class="skaterdistance">
              <tr><td class="time">1.28,62</td><td class="location"><a>Demo Rink</a></td></tr>
              <tr><td class="date">17 January 2026</td></tr>
              <tr><td class="time">DNF</td><td class="location">Demo Rink</td></tr>
              <tr><td class="date">16 January 2026</td></tr>
            </table>''')
        self.assertEqual(page.name, "Ada Example")
        self.assertEqual(page.races, [{"seconds": 88.62, "date": "2026-01-17", "location": "Demo Rink"}])
        self.assertEqual(race_seconds("1:28.62"), 88.62)
        self.assertEqual(race_seconds("38,23"), 38.23)
        self.assertEqual(clock_time(59.99), "1:00,0")


class ForecastTests(unittest.TestCase):
    today = date(2026, 12, 16)

    def result(self, offsets, daily, horizon):
        races = [{"date": (self.today - timedelta(days=i)).isoformat(), "seconds": 41 + i / 100,
                  "distance": 500} for i in offsets]
        return forecast(races, 500, daily, self.today, horizon)

    def test_unknown_coverage_limits_training_and_widens_range(self):
        result = self.result([2, 6, 22], {}, 7)
        self.assertEqual(len(result.points), 8)
        self.assertEqual(result.points[-1].intensity, RACE)
        self.assertGreater(result.points[-1].margin, result.points[0].margin)
        self.assertFalse(any(point.intensity in (HIGH, MODERATE) for point in result.points))
        self.assertTrue(result.alternatives)

    def test_forecast_delta_reacts_to_sleep_and_load(self):
        daily = {(self.today - timedelta(days=i)).isoformat(): {
            "sleep": 8, "hrv": 61, "rhr": 48, "load": 24 if i % 2 else 0
        } for i in range(30)}
        fresh = self.result([1, 15, 40], daily, 0)
        daily[self.today.isoformat()].update(sleep=4.8, hrv=37, rhr=59, load=90)
        tired = self.result([1, 15, 40], daily, 0)
        self.assertGreater(tired.points[0].time, fresh.points[0].time)
        self.assertEqual(tired.points[0].intensity, RACE)

    def test_stale_record_does_not_produce_current_prediction(self):
        self.assertIsNone(self.result([170], {}, 7))


if __name__ == "__main__":
    unittest.main()
