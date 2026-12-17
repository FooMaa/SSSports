"""Desktop workout journal and structured session editor."""
from datetime import date, timedelta
import tkinter as tk
from tkinter import messagebox, ttk
from uuid import uuid4

from . import storage
from .theme import CORAL, GOLD, INK, LILAC, MINT, SKY, choice, scroll_columns
from .training import (BLOCKS, SPORTS, block_text, combine, describe, make_block,
                       numeric, pulse, validate_entry)


def save_notes(app, notes):
    updated = {**app.data, "diary": notes}
    if not updated.get("demo"):
        try:
            storage.save(updated)
        except OSError:
            messagebox.showerror("Дневник", "Не удалось записать дневник на диск.", parent=app.root)
            return False
    app.data = updated
    app.show("Дневник")
    return True


def render(app, *, bg, card, muted, accent, font):
    header = tk.Frame(app.body, bg=bg)
    header.pack(fill="x", pady=(0, 10))
    app.label(header, "Дневник тренировок", 23, bold=True).pack(side="left")
    imports, sessions, _ = app.training_snapshot()
    notes = app.data.get("diary", [])
    period = choice(header, "Violet", state="readonly", width=11, values=("7 дней", "30 дней", "90 дней", "Всё время"))
    sport = choice(header, "Teal", state="readonly", width=16, values=("Все виды", *SPORTS))
    period.set(getattr(app, "diary_period", "Всё время"))
    sport.set(getattr(app, "diary_sport", "Все виды"))

    def edit(s=None):
        note = next((n for n in notes if s and n["id"] == s.get("note")), {})
        Editor(app, note, s or {}, card, muted, font)

    ttk.Button(header, text="+ Тренировка", style="Accent.TButton", command=edit).pack(side="right")
    for box in (period, sport):
        box.pack(side="right", padx=(0, 8))
    navy = "#193463"
    top = tk.Frame(app.body, bg=navy, padx=16, pady=10)
    top.pack(fill="x")
    stats = []
    for i, caption in enumerate(("Занятия", "Время", "Круги", "Тоннаж", "Нагрузка")):
        top.grid_columnconfigure(i, weight=1, uniform="stats")
        app.label(top, caption, 9, tone="#c6dbf3", bg=navy).grid(row=0, column=i, sticky="w")
        value = app.label(top, "", 14, bold=True, tone=(MINT, SKY, LILAC, GOLD, CORAL)[i], bg=navy)
        value.grid(row=1, column=i, sticky="w")
        stats.append(value)
    if not imports:
        message = ("Garmin не вернул занятий за загруженные дни." if app.data.get("garmin_coverage", {}).get("Тренировки")
                   else "История тренировок Garmin ещё не загружена.")
        message += " Добавьте занятие вручную или обновите Garmin."
    else:
        message = "Откройте занятие Garmin двойным щелчком, чтобы добавить круги, отрезки или упражнения."
    if any(s.get("pending") for s in sessions):
        message = "Уточните связь записей с Garmin. До выбора в расчёт входят только исходные занятия Garmin."
    if app.data.get("garmin_limited"):
        message += " Garmin прервал загрузку. Повторите позже."
    if app.data.get("demo"):
        message = "Демо · изменения дневника действуют до выхода из демо."
    app.label(app.body, message, 9, tone=muted, bg=bg, wraplength=865, justify="left").pack(fill="x", pady=6)

    bottom = app.card(app.body)
    bottom.pack(side="bottom", fill="x", pady=(10, 0))
    buttons = tk.Frame(bottom, bg=card)
    buttons.pack(side="bottom", fill="x", pady=(8, 0))
    details = tk.Text(bottom, height=5, bg=card, relief="flat", wrap="word", font=font(10),
                      foreground=INK, highlightthickness=0)
    detail_scroll = ttk.Scrollbar(bottom, command=details.yview)
    detail_scroll.pack(side="right", fill="y")
    details.configure(yscrollcommand=detail_scroll.set)
    details.pack(fill="x")
    frame = tk.Frame(app.body, bg=card)
    frame.pack(fill="both", expand=True)
    table = ttk.Treeview(frame, show="headings", selectmode="browse",
                         columns=("day", "kind", "minutes", "hr", "load", "source", "name"))
    scroll = ttk.Scrollbar(frame, command=table.yview)
    table.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")
    table.pack(fill="both", expand=True)
    titles = ("Дата и время", "Вид спорта", "Мин", "ЧСС ср. / макс.", "Нагрузка", "Источник", "Название")
    sizes = (170, 152, 62, 235, 100, 173, 160)
    for col, title, size in zip(table["columns"], titles, sizes):
        table.heading(col, text=title, anchor="w")
        table.column(col, width=size, minwidth=size, stretch=col == "name")
    scroll_columns(table, "name", (s["name"] for s in sessions if s.get("name")))

    def fit_columns(event):
        # The detail pane always includes the full name, even on small screens.
        columns = table["columns"]
        visible = columns if event.width >= sum(sizes) else columns[:-1]
        if tuple(table["displaycolumns"]) != visible:
            table.configure(displaycolumns=visible)

    table.bind("<Configure>", fit_columns)
    table.column("source", stretch=True)
    table.tag_configure("stripe", background="#f3f7fc")
    shown = []

    def selected():
        return shown[int(table.selection()[0])] if table.selection() else None

    def select(_=None):
        s = selected()
        change.configure(state="normal" if s else "disabled", text="Изменить" if s and s.get("note") else "Дополнить запись")
        delete.configure(state="normal" if s and s.get("note") else "disabled")
        lines = ["Пока нет записей. Измените фильтры или добавьте тренировку."]
        if s:
            lines = [f'{s["sport"]} · {s.get("name") or s["origin"]} · {describe(s)}',
                     f'Нагрузка {s["load"]:.2f} усл. ед. = {s["base"]:.2f} ({s["source"]}) + {s["extra"]:.2f} за работу в сериях и упражнениях.']
            if sum(s.get("zones", [])):
                lines.append("Пульсовые зоны в минутах   " + "   ".join(
                    f"З{i} · {v:.1f}" for i, v in enumerate(s["zones"], 1)))
            if s.get("activity") and s.get("note"):
                a = next(a for a in imports if a["id"] == s["activity"])
                lines.append(f'Garmin · {a["time"]} · {a["minutes"]:.1f} мин · пульс {pulse(a)}')
            if s["origin"] == "Уточните связь":
                lines.append("Несколько совпадений. Пока в расчёте только занятия Garmin. Выберите связь или отдельную запись.")
            lines.extend(block_text(b) for b in s.get("blocks", []))
            if s.get("comment"):
                lines.append(s["comment"])
        details.configure(state="normal")
        details.delete("1.0", "end")
        details.insert("1.0", "\n".join(lines))
        details.configure(state="disabled")

    def remove():
        s = selected()
        if s and s.get("note") and messagebox.askyesno(
                "Удалить запись?", "Удалить запись дневника? Исходное занятие Garmin сохранится.", parent=app.root):
            if save_notes(app, [n for n in notes if n["id"] != s["note"]]):
                app.status.set("Запись дневника удалена.")

    change = ttk.Button(buttons, command=lambda: edit(selected()))
    change.pack(side="left")
    delete = ttk.Button(buttons, text="Удалить запись", command=remove)
    delete.pack(side="left", padx=8)
    ttk.Button(buttons, text="К анализу", command=lambda: app.show("Анализ")).pack(side="right")

    def filter_rows(_=None):
        app.diary_period, app.diary_sport = period.get(), sport.get()
        days = (7, 30, 90, None)[period.current()]
        cutoff = (date.today() - timedelta(days=days - 1)).isoformat() if days else ""
        shown[:] = [s for s in sessions if s["date"] >= cutoff and (not sport.current() or s["sport"] == sport.get())]
        table.delete(*table.get_children())
        for i, s in enumerate(shown):
            when = date.fromisoformat(s["date"]).strftime("%d.%m.%Y") + "  " + s["time"]
            values = (when, s["sport"], f'{s["minutes"]:.1f}', pulse(s),
                      f'{s["load"]:.1f}', s["origin"], s.get("name") or "—")
            table.insert("", "end", iid=str(i), tags=("stripe",) if i % 2 else (), values=values)
        counted = [s for s in shown if not s.get("pending")]
        totals = (str(len(counted)), f'{sum(s["minutes"] for s in counted)/60:.1f} ч',
                  str(sum(s["laps"] for s in counted)), f'{sum(s["volume"] for s in counted):g} кг',
                  f'{sum(s["load"] for s in counted):.1f}')
        for label, value in zip(stats, totals):
            label.configure(text=value.replace(".", ","))
        if shown:
            table.selection_set("0")
        select()

    table.bind("<<TreeviewSelect>>", select)
    table.bind("<Double-1>", lambda e: edit(selected()) if table.identify_row(e.y) else None)
    for box in (period, sport):
        box.bind("<<ComboboxSelected>>", filter_rows)
    filter_rows()


class Editor:
    def __init__(self, app, note, session, card, muted, font):
        self.app, self.note = app, note
        self.imports = app.training_snapshot()[0]
        self.blocks = list(note.get("blocks", []))
        self.edit_index = None
        self.card, self.muted, self.font = card, muted, font
        win = self.win = tk.Toplevel(app.root, class_=app.root.winfo_class(), bg=card, padx=18, pady=12)
        win.title("Запись тренировки")
        win.transient(app.root)
        win.grab_set()
        win.geometry(f"{min(1010, win.winfo_screenwidth()-32)}x{min(740, win.winfo_screenheight()-90)}")
        win.minsize(905, 630)
        win.bind("<Escape>", lambda _: win.destroy())
        bar = tk.Frame(win, bg=card)
        bar.pack(side="bottom", fill="x", pady=(10, 0))
        ttk.Button(bar, text="Сохранить тренировку", style="Accent.TButton", command=self.save).pack(side="right")
        ttk.Button(bar, text="Отмена", command=win.destroy).pack(side="right", padx=10)
        self.error = app.label(bar, "", 9, bg=card, tone="#aa4130", wraplength=450, justify="left")
        self.error.pack(side="left")
        self.title("Тренировка")
        data = note or session
        line = tk.Frame(win, bg=card)
        line.pack(fill="x")
        self.fields = {}
        for key, label, default, width in (
                ("date", "Дата", date.today().isoformat(), 11), ("time", "Начало", "10:00", 6),
                ("sport", "Вид спорта", SPORTS[0], 15), ("minutes", "Всего, мин", "", 9),
                ("rpe", "Усилие 1–10", "", 10), ("hr", "ЧСС ср.", "", 7), ("peak", "ЧСС макс.", "", 9)):
            self.fields[key] = self.field(line, label, data.get(key, default), width, SPORTS if key == "sport" else ())
        self.fields["sport"].bind("<<ComboboxSelected>>", self.sport_changed)
        self.fields["date"].bind("<FocusOut>", self.link_choices)
        self.link = tk.StringVar(value=note.get("link", session.get("activity", "auto")) or "")
        self.links = choice(win, "Blue", state="readonly")
        self.links.pack(fill="x", pady=(8, 2))
        self.links.bind("<<ComboboxSelected>>", self.pick)
        self.link_choices()
        app.label(win, "Укажите общее время с паузами. Пульс и усилие необязательны. При привязке приоритет у пульса Garmin.",
                  9, tone=muted, bg=card, wraplength=850, justify="left").pack(fill="x")
        self.title("Круги, интервалы и силовая работа")
        row = tk.Frame(win, bg=card)
        row.pack(fill="x")
        self.kind = self.field(row, "Тип серии", self.default_kind(), 13, BLOCKS)
        self.kind.bind("<<ComboboxSelected>>", self.build_block)
        self.inputs = tk.Frame(row, bg=card)
        self.inputs.pack(side="left", fill="x", expand=True)
        self.hint = app.label(win, "", 9, tone=muted, bg=card, wraplength=850, justify="left")
        self.hint.pack(fill="x", pady=(3, 5))
        actions = tk.Frame(win, bg=card)
        actions.pack(fill="x", pady=(0, 6))
        self.add = ttk.Button(actions, text="+ Добавить серию", style="Accent.TButton", command=self.add_block)
        self.add.pack(side="left")
        ttk.Button(actions, text="Изменить серию", command=self.edit_block).pack(side="left", padx=8)
        ttk.Button(actions, text="Убрать серию", command=self.remove_block).pack(side="left")
        ttk.Button(actions, text="Очистить поля", command=self.build_block).pack(side="right")
        self.build_block()
        footer = tk.Frame(win, bg=card)
        footer.pack(side="bottom", fill="x", pady=(5, 0))
        self.comment = self.field(footer, "Заметка о тренировке", note.get("comment", ""), 70, expand=True)
        self.listbox = tk.Listbox(win, font=font(10), height=5, relief="flat", bg="#eef3f8",
                                  exportselection=False, selectbackground="#087d77")
        scroll = ttk.Scrollbar(win, command=self.listbox.yview)
        scroll.pack(side="right", fill="y")
        self.listbox.configure(yscrollcommand=scroll.set)
        self.listbox.pack(fill="both", expand=True)
        self.listbox.bind("<Double-1>", self.edit_block)
        self.show_blocks()

    def title(self, text):
        self.app.label(self.win, text, 14, bold=True, bg=self.card).pack(fill="x", pady=(5, 5))

    def field(self, parent, title, value, width, choices=(), expand=False):
        frame = tk.Frame(parent, bg=self.card)
        frame.pack(side="left", padx=(0, 6), fill="x", expand=expand)
        self.app.label(frame, title, 9, bg=self.card, tone=self.muted).pack(fill="x")
        var = tk.StringVar(value=f"{value:.5f}".rstrip("0").rstrip(".") if isinstance(value, float)
                           else "" if value is None else str(value))
        if choices:
            box = choice(frame, "Teal" if choices == SPORTS else "Violet", values=choices,
                         state="readonly", width=width, textvariable=var)
        else:
            box = ttk.Entry(frame, width=width, textvariable=var, font=self.font(10))
        box.var = var
        box.pack(fill="x")
        return box

    def link_choices(self, _=None):
        day = self.fields["date"].get()
        reserved = {n.get("link") for n in self.app.data.get("diary", []) if n != self.note}
        choices = [a for a in self.imports if a["date"] == day and a["id"] not in reserved]
        self.options = {a["id"]: a for a in choices}
        self.ids = ["auto", "", *self.options]
        labels = ["Garmin · подобрать автоматически по дате, времени, виду и длительности",
                  "Отдельная тренировка · не связывать с Garmin"]
        labels.extend(f'Garmin · {a["time"]} · {a["name"]} · {a["minutes"]:.1f} мин · ЧСС {pulse(a)}' for a in choices)
        if self.link.get() not in self.ids:
            if self.note.get("date") == day and self.note.get("link") == self.link.get():
                self.ids.append(self.link.get())
                labels.append("Прежняя запись Garmin временно недоступна")
            else:
                self.link.set("auto")
        self.links.configure(values=labels)
        self.links.current(self.ids.index(self.link.get()))

    def pick(self, _=None):
        self.link.set(self.ids[self.links.current()])
        if self.link.get() in self.options:
            a = self.options[self.link.get()]
            for key in ("time", "minutes", "sport", "hr", "peak"):
                self.fields[key].var.set(round(a[key], 5) if key == "minutes" else a.get(key) or "")
            self.sport_changed()

    def default_kind(self):
        return {"Лёд": "Круги", "Силовая": "Упражнение", "Прыжки": "Упражнение",
                "Вело": "Ускорения"}.get(self.fields["sport"].get(), "Отрезки")

    def sport_changed(self, _=None):
        if not self.pending():
            self.kind.set(self.default_kind())
            self.build_block()

    def build_block(self, _=None, block=None):
        for widget in self.inputs.winfo_children():
            widget.destroy()
        if not block:
            self.edit_index = None
        self.add.configure(text="Применить изменения" if block else "+ Добавить серию")
        strength = self.kind.get() == "Упражнение"
        laps = self.kind.get() == "Круги"
        if strength:
            specs = [("exercise", "Упражнение", 24), ("count", "Подходы", 9),
                     ("reps", "Повторения", 11), ("kg", "Вес, кг", 9)]
            hint = "Для упражнений с собственным весом оставьте вес пустым. Для смены веса добавьте следующую серию."
        else:
            specs = [("count", "Круги" if laps else "Повторы", 8), ("meters", "Длина, м", 9),
                     ("times", "Время каждого, с", 23), ("watts", "Ватты", 7), ("rest", "Пауза, с", 8)]
            hint = "Одно время на все повторы или через пробел, например 33,4 33,1 32,9. Можно ввести 1:15,2. Пауза между повторами."
        self.hint.configure(text=hint)
        self.values = {}
        for key, title, width in specs:
            value = (block or {}).get(key, "400" if laps and key == "meters" else "")
            if isinstance(value, list):
                value = " ".join(str(t) for t in value)
            self.values[key] = self.field(self.inputs, title, value, width)
        self.defaults = self.block_values()

    def block_values(self):
        return {key: box.get().strip() for key, box in self.values.items()}

    def pending(self):
        return self.edit_index is not None or self.block_values() != self.defaults

    def show_blocks(self):
        self.listbox.delete(0, "end")
        for i, b in enumerate(self.blocks, 1):
            self.listbox.insert("end", f"  {i}.   " + block_text(b))

    def add_block(self):
        try:
            block = make_block(self.kind.get(), **self.block_values())
        except ValueError as exc:
            self.error.configure(text=str(exc))
            return False
        if self.edit_index is None:
            self.blocks.append(block)
        else:
            self.blocks[self.edit_index] = block
        self.show_blocks()
        self.build_block()
        self.error.configure(text="")
        return True

    def edit_block(self, _=None):
        if self.listbox.curselection():
            self.edit_index = self.listbox.curselection()[0]
            block = self.blocks[self.edit_index]
            self.kind.set(block["kind"])
            self.build_block(block=block)

    def remove_block(self):
        if self.listbox.curselection():
            self.blocks.pop(self.listbox.curselection()[0])
            self.build_block()
            self.show_blocks()

    def save(self):
        if self.pending() and not self.add_block():
            return
        self.link_choices()
        values = {k: box.get().strip() for k, box in self.fields.items()}
        try:
            for field, title, low, high in (("minutes", "Длительность", 0.01, 1440),
                                             ("hr", "Средний пульс", 25, 240), ("peak", "Максимум", 25, 250),
                                             ("rpe", "Усилие", 1, 10)):
                values[field] = numeric(values[field], title, low, high, optional=field != "minutes", integer=field == "rpe")
            entry = dict(values, id=self.note.get("id") or uuid4().hex, link=self.link.get() or None,
                         comment=self.comment.get().strip(), blocks=self.blocks)
            validate_entry(entry, date.today())
        except ValueError as exc:
            self.error.configure(text=str(exc))
            return
        notes = [n for n in self.app.data.get("diary", []) if n["id"] != entry["id"]]
        if entry["link"] and any(n.get("link") == entry["link"] for n in notes) and entry["link"] != "auto":
            self.error.configure(text="К этому занятию уже есть запись в дневнике.")
            return
        notes.append(entry)
        result = next(s for s in combine(self.app.training_snapshot()[0], notes) if s.get("note") == entry["id"])
        if result["origin"] == "Уточните связь":
            self.error.configure(text="Совпадает с несколькими занятиями. Выберите Garmin или отдельную запись.")
            return
        if result["origin"] == "Автосвязь":
            entry["link"] = result["activity"]
        self.app.diary_sport, self.app.diary_period = "Все виды", "Всё время"
        if save_notes(self.app, notes):
            self.win.destroy()
            self.app.status.set(f'Тренировка сохранена · {result["origin"]} · нагрузка {result["load"]:.1f} усл. ед.')
