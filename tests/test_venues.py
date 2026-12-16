from datetime import date
import unittest
from unittest.mock import patch

from sssports.conditions import altitude_fraction, compare_track_marks, comparison_factors
from sssports.sources import SkaterPage
from sssports.venues import Track, TrackDirectory, TrackMark, resolve_venue, track_marks


class VenueTests(unittest.TestCase):
    def test_import_keeps_exact_track_id_and_matches_isu_metadata(self):
        directory = TrackDirectory('''<div id="FIN"><table class="tracklist">
            <tr><td><a href="index.php?p=50&amp;t=60">Helsinki</a></td></tr></table></div>''')
        page = SkaterPage('''<table class="skaterdistance">
            <tr><td class="time">39,10</td><td class="location"><a href="index.php?p=50&amp;t=60">
            Helsinki (FIN)</a></td></tr><tr><td class="date">17 January 2026</td></tr></table>''')
        record = {"name": "Oulunkylän Liikuntapuisto", "city": "Helsinki", "country": "FIN",
                  "isOutdoor": True, "altitude": 40, "latitude": "60.23", "longitude": "24.95"}
        venue = resolve_venue("Helsinki (FIN)", page.races[0]["track_id"], directory.tracks, [record])
        self.assertEqual(venue.kind, "Открытый")
        self.assertEqual(venue.altitude, 40)
        self.assertEqual(venue.coordinates, (60.23, 24.95))
        self.assertIsNone(resolve_venue("Unknown | Helsinki (FIN)", None, directory.tracks, [record]).kind)

    def test_three_year_window_and_official_record_parsing(self):
        html = '''<table class="records">
            <tr><td class="time">6.41,25</td><td class="name"><a href="index.php?p=17&amp;s=17">A</a></td>
            <td class="info"><span class="date">16 December 2023</span></td></tr>
            <tr><td class="time">6.45,69</td><td class="name"><a href="index.php?p=17&amp;s=17">A</a></td>
            <td class="info"><span class="date">15 December 2023</span></td></tr></table>'''
        with patch("sssports.venues.request", return_value=html) as request:
            marks = track_marks(777, 5000, None, 1, date(2026, 12, 16))
        self.assertEqual(request.call_args.args[2], {"p": 48, "t": 777, "d": 5000, "g": 1})
        self.assertEqual(marks, [TrackMark(2023, 1, "17", date(2023, 12, 16), 401.25, True)])

    def test_same_skater_comparison_and_independent_altitude_and_weather(self):
        past_alt, target_alt = 100, 1000
        fractions = altitude_fraction(past_alt, target_alt)
        day = date(2025, 12, 1)
        past = [TrackMark(2025, 1, str(i), day, 400) for i in range(6)]
        target = [TrackMark(2025, 1, str(i), day, 400 * (1 + fractions)) for i in range(6)]
        # A different group or season must not supply a cross-track match.
        target.append(TrackMark(2024, 1, "2", day, 370))
        target.append(TrackMark(2025, 0, "3", day, 370))
        self.assertAlmostEqual(compare_track_marks(past, target, past_alt, target_alt)[0], 0)
        self.assertEqual(compare_track_marks(past, target, past_alt, target_alt)[1], 6)
        self.assertEqual(compare_track_marks(past[:3], target, past_alt, target_alt), (None, 3))
        factors = comparison_factors(400, {"pressure": 1010}, {"pressure": 900},
                                     past_altitude=past_alt, future_altitude=target_alt)
        self.assertAlmostEqual(factors["Высота катка"] + factors["Давление"],
                               comparison_factors(400, {"pressure": 1010}, {"pressure": 900})["Давление"])
