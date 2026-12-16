"""Portable, searchable A4 reports with the same figures as the analysis view."""
from io import BytesIO
from pathlib import Path
import os
import tempfile

from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import simpleSplit
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

from .analysis_data import format_delta
from .model import clock_time

WIDTH, HEIGHT = A4
PAD = 36
AREA = WIDTH - 2 * PAD
INK = "#112845"
NAVY = "#102745"
TEAL = "#006c68"
SLOW = "#a23f1d"
MUTED = "#49617c"
LIGHT = "#e3ecf6"
WHITE = "#ffffff"
REGULAR, BOLD = "SSSans", "SSBold"


def register_fonts():
    folder = Path(__file__).with_name("fonts")
    for name, file in ((REGULAR, "DejaVuSans.ttf"), (BOLD, "DejaVuSans-Bold.ttf")):
        if name not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(name, str(folder / file)))


def lines(text, width, size, face):
    # Break long names without assuming that a space will occur before the margin.
    words = []
    for word in str(text).split():
        if pdfmetrics.stringWidth(word, face, size) <= width:
            words.append(word)
            continue
        chunk = ""
        for char in word:
            if pdfmetrics.stringWidth(chunk + char, face, size) > width:
                words.append(chunk)
                chunk = ""
            chunk += char
        words.append(chunk)
    return simpleSplit(" ".join(words), face, size, width)


class Document:
    def __init__(self, report, stream):
        register_fonts()
        self.report = report
        self.pdf = Canvas(stream, pagesize=A4, pageCompression=1)
        self.pdf.setTitle(f"SSSports · {report.distance} м · {report.target_day:%d.%m.%Y}")
        self.pdf.setAuthor("SSSports")
        self.title = ""

    def text(self, x, top, value, size=10, color=INK, face=REGULAR, right=False):
        self.pdf.setFillColor(HexColor(color))
        self.pdf.setFont(face, size)
        draw = self.pdf.drawRightString if right else self.pdf.drawString
        draw(x, HEIGHT - top - size, str(value))

    def rect(self, x, top, width, height, color):
        self.pdf.setFillColor(HexColor(color))
        self.pdf.rect(x, HEIGHT - top - height, width, height, stroke=0, fill=1)

    def page(self, title):
        if self.title:
            self.pdf.showPage()
        self.title = title
        r = self.report
        self.rect(PAD, 24, 4, 17, TEAL)
        self.text(PAD + 11, 21, "SSSports", 15, NAVY, BOLD)
        self.text(WIDTH - PAD, 25, f"{r.distance} м    /    Старт {r.target_day:%d.%m.%Y}", 10, MUTED, BOLD, True)
        self.rect(PAD, HEIGHT - 44, AREA, 1, LIGHT)
        self.text(PAD, HEIGHT - 35, f"Составлено {r.created:%d.%m.%Y}    ·    Сценарная оценка модели", 9, MUTED)
        self.text(WIDTH - PAD, HEIGHT - 35, f"Стр. {self.pdf.getPageNumber()}", 9, TEAL, BOLD, True)
        self.text(PAD, 55, title, 19, NAVY, BOLD)
        self.y = 85

    def ensure(self, height):
        if self.y + height > HEIGHT - 54:
            self.page(self.title)
            return True
        return False

    def paragraph(self, text, size=10, color=MUTED, face=REGULAR):
        if text:
            for line in lines(text, AREA, size, face):
                self.ensure(size + 5)
                self.text(PAD, self.y, line, size, color, face)
                self.y += size + 4
            self.y += 6

    def table(self, title, headers, rows, ratios, note=""):
        widths = [AREA * ratio / sum(ratios) for ratio in ratios]

        def row(values, i, draw=True):
            total = values[0].startswith(("Итого", "Все занятия"))
            cells = []
            for value, width in zip(values, widths):
                delta = value.endswith(" с") and value.startswith(("+", "−"))
                face = BOLD if delta or total or i == 0 else REGULAR
                color = (SLOW if value.startswith("+") else TEAL) if delta else INK
                cells.append((lines(value, width - 14, 9.5, face), face, color))
            height = max(len(cell[0]) for cell in cells) * 12.5 + 7
            if draw:
                bg = LIGHT if not i else "#dff7f0" if total else "#f2f6fb" if i % 2 else WHITE
                self.rect(PAD, self.y, AREA, height, bg)
                x = PAD
                for (content, face, tone), width in zip(cells, widths):
                    for j, line in enumerate(content):
                        self.text(x + 7, self.y + 3 + j * 12.5, line, 9.5, tone, face)
                    x += width
                self.y += height
            return height

        def heading():
            self.text(PAD, self.y, title, 13, TEAL, BOLD)
            self.y += 23
            row(headers, 0)

        self.ensure(23 + row(headers, 0, False) + sum(row(v, 1, False) for v in rows[:2]))
        heading()
        for i, values in enumerate(rows, 1):
            if self.ensure(row(values, i, False)):
                heading()
            row(values, i)
        self.y += 6
        self.paragraph(note, 9)
        self.y += 7

    def summary(self):
        r = self.report
        self.page("Прогноз и причины разницы")
        self.paragraph(f"{r.athlete}   /   {r.rink}   /   {r.kind}", 11, INK, BOLD)
        self.paragraph(f"Сравнение со стартом {r.past_day:%d.%m.%Y} · {r.past_rink}")
        delta = r.difference
        self.ensure(74)
        self.rect(PAD, self.y, AREA, 62, NAVY)
        for i, (title, value, color) in enumerate((
            ("Прогноз", clock_time(r.projected, 2), "#64efd1"),
            ("Прошлый старт", clock_time(r.previous, 2), WHITE),
            ("Разница", format_delta(delta), "#ffba93" if delta > 0 else "#64efd1"),
        )):
            x = PAD + 13 + AREA * i / 3
            self.text(x, self.y + 8, title, 10, "#c6dbf3")
            self.text(x, self.y + 23, value, 20, color, BOLD)
        self.y += 70
        self.paragraph("Ориентировочный диапазон  " + r.interval)
        self.paragraph(r.explanation, 11, INK, BOLD)
        self.paragraph(r.readiness)
        self.paragraph(r.conditions_note)
        section = r.sections["seconds"]
        self.table(section.title, section.headers, section.rows, (29, 15, 56),
                   "Плюс увеличивает время, минус сокращает. Вклады округлены до сотых. "
                   "У Garmin указаны замер / личная норма и дата. Пропуски не дают поправки.")

    def training(self):
        r = self.report
        self.page("Восстановление и тренировки")
        health = r.sections["garmin"]
        self.table("Как изменилась готовность", health.headers, health.rows, (26, 28, 28, 18),
                   "Сравниваем только общие показатели. В каждой ячейке указаны замер / личная норма и дата. "
                   "Разница здесь служит для сравнения и повторно в прогноз не входит.")
        week = r.sections["weekly"]
        self.table("Две недели подготовки", week.headers, week.rows, (37, 31, 32),
                   "Показаны семь полных дней перед каждой датой. Сегодняшние занятия учитываются отдельно. "
                   "Средний пульс взвешен по времени тренировок с измерением.")

    def conditions(self):
        r = self.report
        self.page("История стартов и условия")
        self.paragraph(r.rink_note, 10, INK)
        base = r.sections["baseline"]
        self.table("Какие забеги сформировали прогноз", base.headers, base.rows, (41, 23, 16, 20),
                   "Чем свежее забег, тем больше его вес. Вклад даты равен разнице с прошлым стартом, "
                   "умноженной на вес. Стрелка показывает ограничение выброса.")
        if "excluded" in r.sections:
            excluded = r.sections["excluded"]
            self.table("Забеги с нулевым весом", excluded.headers, excluded.rows, (20, 33, 22, 25))
        weather = r.sections["weather"]
        rows = list(weather.rows)
        if "venues" in r.sections:
            venue = r.sections["venues"].rows
            rows = venue[:3] + rows + [venue[-1]]
        self.table("Погода, лёд и каток", weather.headers, rows, (27, 26, 26, 21),
                   r.conditions_note or "Погода по городу катка. Температура влияет на время только на двух открытых катках. "
                   "Ветер приведён для справки. Данные Open-Meteo, ISU и SpeedSkatingResults.")
        if len(r.plan) > 1:
            self.ensure(88)
            self.text(PAD, self.y, "План до старта", 13, TEAL, BOLD)
            self.y += 23
            step = AREA / len(r.plan)
            for i, (day, name, seconds) in enumerate(r.plan):
                x = PAD + i * step
                self.rect(x, self.y, step - 2, 55, "#dff7f0" if i == len(r.plan)-1 else "#f0f5fb")
                self.text(x + 5, self.y + 4, day.strftime("%d.%m"), 9, MUTED)
                self.text(x + 5, self.y + 18, clock_time(seconds, 2), 10, INK, BOLD)
                size = min(9, (step - 11) / pdfmetrics.stringWidth(name, REGULAR, 1))
                self.text(x + 5, self.y + 35, name, size, TEAL)

    def render(self):
        self.summary()
        self.training()
        self.conditions()
        self.pdf.save()


def save_pdf(report, destination):
    if not report or report.projected is None:
        raise ValueError("Для отчёта нужен прогноз на выбранной дистанции.")
    target = Path(destination)
    stream = BytesIO()
    Document(report, stream).render()
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as handle:
        temp = Path(handle.name)
        try:
            handle.write(stream.getvalue())
            handle.close()
            os.replace(temp, target)
        finally:
            temp.unlink(missing_ok=True)
