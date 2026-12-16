from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from sssports.analysis_data import build_report, scenario, weather_key, with_environment
from sssports.model import clock_time, forecast
from sssports.pdf_report import save_pdf


class ReportTests(unittest.TestCase):
    today = date(2026, 12, 16)

    def setUp(self):
        runs = [dict(date="2026-12-10", distance=5000, seconds=411.42, location="Челябинск", kind="Крытый"),
                dict(date="2026-12-03", distance=5000, seconds=405, location="Коломна", kind="Крытый"),
                dict(date="2026-11-29", distance=5000, seconds=439, location="Киров", kind="Открытый")]
        self.data = {"skater": {"name": "Алексей Петров", "races": runs},
                     "start_conditions": {"rink": "Коломна"}, "daily": {}}
        self.app = SimpleNamespace(data=self.data, distance=SimpleNamespace(get=lambda: "5000"),
                                   comparison_race=None, rink_weather={}, key="DUMMY_PRIVATE_KEY")
        key = weather_key(self.today, scenario(self.app, self.today))
        self.app.rink_weather[key] = ({"2026-12-19": {"pressure": 1025}}, {"pressure": 990}, [])
        self.model = forecast(runs, 5000, {}, self.today, 3, target_kind="Крытый")

    def test_analysis_matches_forecast_with_pressure_and_exclusions(self):
        r = build_report(self.app, self.today, self.model)
        self.assertAlmostEqual(r.projected, with_environment(self.app, self.today, self.model).points[-1].time)
        self.assertAlmostEqual(sum(v for _, v in r.effects), r.projected - r.previous)
        self.assertEqual(r.plan[-1][-1], r.projected)
        self.assertGreater(dict(r.effects)["Давление"], 0)
        self.assertEqual(r.sections["excluded"].rows[0][1], "Киров")
        self.assertIn("не хватает", r.readiness)

    def test_export_and_missing_data(self):
        with TemporaryDirectory() as folder:
            target = Path(folder) / "Отчёт.pdf"
            report = build_report(self.app, self.today, self.model)
            save_pdf(report, target)
            pdf = target.read_bytes()
            self.assertTrue(pdf.startswith(b"%PDF-"))
            self.assertNotIn(self.app.key.encode(), pdf)
            with self.assertRaises(ValueError):
                save_pdf(build_report(self.app, self.today, None), target)
            self.assertEqual(target.read_bytes(), pdf)

    def test_pdf_russian_text_and_repeated_pages(self):
        try:
            from pypdf import PdfReader
        except ImportError:
            self.skipTest("Install requirements-build.txt for PDF text extraction")
        with TemporaryDirectory() as folder:
            target = Path(folder) / "export.pdf"
            report = build_report(self.app, self.today, self.model)
            excluded = report.sections["excluded"].rows
            excluded.extend(excluded * 49)
            save_pdf(report, target)
            reader = PdfReader(target)
            pages = [page.extract_text() for page in reader.pages]
            self.assertGreater(len(pages), 3)
            output = "\n".join(pages)
            self.assertEqual(output.count("Киров"), 50)
            self.assertNotIn(self.app.key, output)
            for value in (report.athlete, report.rink, clock_time(report.projected, 2),
                          "Пульс покоя", "Давление", "План до старта"):
                self.assertIn(value, output)
            for index, page in enumerate(pages, 1):
                self.assertIn(f"Стр. {index}", page)
