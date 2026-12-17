"""Desktop refresh paths, including the case where the key is read on demand."""
from datetime import date
import tkinter as tk
import unittest
from unittest.mock import patch

from sssports import ui
from sssports.sources import SourceError


class DesktopSyncTests(unittest.TestCase):
    def setUp(self):
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        def close():
            for callback in root.tk.call("after", "info"):
                root.tk.call("after", "cancel", callback)
            root.destroy()

        self.addCleanup(close)
        self.callbacks = []
        root.report_callback_exception = lambda kind, error, tb: self.callbacks.append(error)
        self.app = ui.App(root, profile={})
        self.app.run = lambda status, work, done: done(work())
        for target in ("storage.save", "analysis_view.update_catalog", "analysis_view.update_weather"):
            self.enterContext(patch("sssports.ui." + target))

    def test_refresh_from_every_panel(self):
        app = self.app
        app.demo()
        del app.data["demo"]
        app.data["garmin_linked"] = True
        report = {"Тренировки": {"days": 7, "pages": 2}}
        result = {"garmin_report": report, "garmin_date": date.today().isoformat()}
        with patch.object(ui.storage, "read_key", return_value="stored") as vault, \
                patch.object(ui, "sync_local_garmin", return_value=(result, [])) as sync:
            for index, panel in enumerate(app.nav_buttons, 1):
                app.show(panel)
                app.root.update()
                self.assertTrue(app.garmin_button.winfo_ismapped())
                app.garmin_button.invoke()
                app.root.update()
                self.assertEqual(sync.call_count, index)
                self.assertEqual(app.open_panel, panel)
                self.assertIn("Все разделы обновлены", app.status.get())
                self.assertFalse(sync.call_args.kwargs["full"])
                self.assertEqual(sync.call_args.args[0], "stored")
            vault.assert_called_once()
            app.refresh(refresh_races=False, full=True)
            self.assertTrue(sync.call_args.kwargs["full"])
            sync.side_effect = SourceError("HTTP 500", 500)
            app.garmin_button.invoke()
            self.assertIn("HTTP 500", app.garmin_error)
            self.assertEqual(app.data["garmin_report"], report)
        self.assertFalse(self.callbacks)

    def test_first_key_survives_outage_but_failed_replacement_is_not_saved(self):
        app = self.app
        with patch.object(ui.storage, "read_key", return_value=None), \
                patch.object(ui.storage, "write_key", return_value=True) as vault, \
                patch.object(ui, "sync_local_garmin", side_effect=SourceError("HTTP 500", 500)):
            app.connect("first")
            self.assertTrue(app.key_saved)
            self.assertIn("HTTP 500", app.status.get())
            with self.assertRaises(SourceError):
                app.connect("another")
            vault.assert_called_once_with("first")
            self.assertEqual(app.key, "first")

    def test_select_rink_from_dashboard_and_analysis(self):
        app = self.app
        app.demo()
        del app.data["demo"]
        app.data["garmin_linked"] = True
        app.data["start_conditions"] = {"rinks": {"Коломна": {"kind": "Крытый", "ice": 0.3}}}
        app.show("Прогноз")

        def descendants(widget):
            for child in widget.winfo_children():
                yield child
                yield from descendants(child)

        def picker():
            return next(child for child in descendants(app.body)
                        if isinstance(child, ui.ttk.Combobox) and "Коломна" in child.cget("values"))

        picker().set("Коломна")
        picker().event_generate("<<ComboboxSelected>>")
        app.root.update()
        self.assertEqual(app.data["start_conditions"]["rink"], "Коломна")
        self.assertEqual(app.data["start_conditions"]["rinks"]["Коломна"]["ice"], 0.3)
        app.show("Анализ")
        app.root.update()
        self.assertEqual(picker().get(), "Коломна")
        for section in ui.analysis_view.SECTIONS:
            next(button for button in descendants(app.body)
                 if isinstance(button, ui.ttk.Button) and button.cget("text") == section).invoke()
            app.root.update()
            self.assertEqual(app.analysis_section, section)
        ui.analysis_view.select_rink(app, "Киров")
        app.show("Прогноз")
        app.root.update()
        self.assertEqual(picker().get(), "Киров")
        self.assertFalse(self.callbacks)

    def test_remember_toggle_and_session_only(self):
        app = self.app
        app.remember_key.set(False)
        with patch.object(ui.storage, "write_key", return_value=True) as write, \
                patch.object(ui.storage, "delete_key", return_value=True) as delete, \
                patch.object(ui, "sync_local_garmin", return_value=({}, [])) as sync:
            app.connect("session-only")
            self.assertFalse(sync.call_args.kwargs["remember"])
            write.assert_not_called()
            self.assertFalse(app.data["remember_key"])
            self.assertNotIn("session-only", str(app.data))
            app.remember_key.set(True)
            app.toggle_key()
            write.assert_called_once_with("session-only")
            self.assertTrue(app.key_saved)
            app.remember_key.set(False)
            app.toggle_key()
            delete.assert_called_once()
            self.assertFalse(app.key_saved)
            self.assertEqual(app.key, "session-only")

    def test_copy_only_clears_unchanged_clipboard(self):
        app = self.app
        app.key = "fake-private-key"
        for contents in ("unrelated", app.key):
            with patch.object(app.root, "clipboard_append") as copy, \
                    patch.object(app.root, "clipboard_clear") as clear, \
                    patch.object(app.root, "clipboard_get", return_value=contents), \
                    patch.object(app.root, "after") as schedule:
                app.copy_key()
                copy.assert_called_once_with(app.key)
                self.assertNotIn(app.key, app.status.get())
                self.assertEqual(schedule.call_args.args[0], 30000)
                schedule.call_args.args[1]()
                self.assertEqual(clear.call_count, 2 if contents == app.key else 1)

    def test_choice_styles_and_native_editing(self):
        app = self.app
        app.demo()

        def choices(parent):
            for widget in parent.winfo_children():
                if isinstance(widget, ui.ttk.Combobox):
                    yield widget
                else:
                    yield from choices(widget)

        for panel, count in (("Прогноз", 3), ("Анализ", 4), ("Забеги", 1), ("Дневник", 2)):
            app.show(panel)
            app.root.update()
            boxes = list(choices(app.body))
            self.assertEqual(len(boxes), count)
            for box in boxes:
                self.assertIn(box.cget("style"), ("Blue.TCombobox", "Violet.TCombobox", "Teal.TCombobox"))
                arrow = box.identify(box.winfo_width() - 18, box.winfo_height() // 2)
                self.assertTrue(arrow.endswith("downarrow"), arrow)
            if panel == "Прогноз":
                rink = next(box for box in boxes if box.instate(["!readonly"]))
                rink.delete(0, "end")
                rink.insert(0, "Коломна")
                self.assertEqual(rink.get(), "Коломна")

        editor = ui.diary_view.Editor(app, {}, {}, ui.CARD, ui.MUTED, ui.font)
        self.assertEqual({box.cget("style") for box in choices(editor.win)},
                         {"Card.Blue.TCombobox", "Card.Teal.TCombobox", "Card.Violet.TCombobox"})
        editor.fields["sport"].set("Вело")
        editor.fields["sport"].event_generate("<<ComboboxSelected>>")
        app.root.update()
        self.assertEqual(editor.kind.get(), "Ускорения")
        editor.win.destroy()
        self.assertFalse(self.callbacks)

    def test_navigation_reuses_views_until_inputs_change(self):
        app = self.app
        with patch.object(ui, "imported_activities", wraps=ui.imported_activities) as imports:
            app.demo()
            app.root.update()
            chart = app.chart
            app.show("Анализ")
            app.root.update()
            report = app.body
            app.show("Дневник")
            app.show("Прогноз")
            app.root.update()
            self.assertIs(app.chart, chart)
            app.show("Анализ")
            self.assertIs(app.body, report)
            self.assertEqual(imports.call_count, 1)
            app.horizon.set("2")
            app.show()
            app.root.update()
            self.assertFalse(chart.winfo_exists())
            self.assertFalse(report.winfo_exists())
            self.assertEqual(imports.call_count, 1)
            before = app.training_snapshot()[2]
            app.data["daily"] = dict(app.data["daily"])
            app.show("Прогноз")
            self.assertIsNot(app.training_snapshot()[2], before)
            self.assertEqual(imports.call_count, 2)
            app.data["diary"] = []
            app.show("Дневник")
            self.assertEqual(imports.call_count, 3)
            app.show("Источники")
            sources = app.body
            app.show("Прогноз")
            self.assertFalse(sources.winfo_exists())
            app.root.update()
        self.assertFalse(self.callbacks)

    def test_chart_labels_fit_and_do_not_overlap(self):
        app = self.app
        app.demo()
        for race in app.data["skater"]["races"]:
            race.update(distance=10000, seconds=830 + race["seconds"] / 250)
        app.distance.set("10000")
        for horizon in ("0", "7"):
            app.horizon.set(horizon)
            app.show()
            for size in ("960x650", "1410x960"):
                app.root.geometry(size)
                app.root.update()
                chart = app.chart
                bounds = [chart.bbox(item) for item in chart.find_all() if chart.type(item) == "text"]
                self.assertGreaterEqual(len(bounds), 5)
                for i, (x, y, right, bottom) in enumerate(bounds):
                    self.assertGreaterEqual(min(x, y), 0)
                    self.assertLessEqual(right, chart.winfo_width())
                    self.assertLessEqual(bottom, chart.winfo_height())
                    for x2, y2, right2, bottom2 in bounds[:i]:
                        self.assertTrue(right <= x2 or right2 <= x or bottom <= y2 or bottom2 <= y)
        self.assertFalse(self.callbacks)

    def test_analysis_scroll_and_wrapped_table_rows(self):
        app = self.app
        app.demo()
        app.root.geometry("960x650")
        app.analysis_section = "Тренировки"
        app.show("Анализ")
        app.root.update()

        def descendants(parent):
            for child in parent.winfo_children():
                yield child
                yield from descendants(child)

        def tab(name):
            return next(w for w in descendants(app.body)
                        if isinstance(w, ui.ttk.Button) and w.cget("text") == name)

        canvases = [w for w in descendants(app.body) if isinstance(w, tk.Canvas)]
        scroll = next(w for w in canvases if hasattr(w, "_scroll_canvas"))
        tables = [w for w in canvases if w is not scroll]
        self.assertTrue(tables)
        for table in tables:
            self.assertLessEqual(table.bbox("all")[3], table.winfo_height() + 1)
        tables[0].event_generate("<MouseWheel>", delta=-120)
        app.root.update()
        position = scroll.yview()
        self.assertGreater(position[0], 0)
        tab("Garmin").invoke()
        app.root.update()
        tab("Тренировки").invoke()
        app.root.update()
        self.assertTrue(scroll.winfo_ismapped())
        self.assertEqual(scroll.yview(), position)
        self.assertFalse(self.callbacks)

    def test_key_switch_tracks_storage_and_preserves_focus_target(self):
        app = self.app
        app.root.geometry("960x650")

        def find_switch(parent):
            for child in parent.winfo_children():
                if isinstance(child, ui.ttk.Checkbutton):
                    return child
                found = find_switch(child)
                if found is not None:
                    return found

        app.root.update()
        switch = find_switch(app.body)
        self.assertEqual(switch.cget("style"), "Switch.TCheckbutton")
        self.assertTrue(switch.instate(["selected"]))
        self.assertGreaterEqual(switch.winfo_width(), switch.winfo_reqwidth())
        switch.invoke()
        self.assertFalse(app.remember_key.get())
        app.key = "session-key"
        app.data = {"garmin_linked": True, "remember_key": False}
        app.show("Источники")
        app.root.update()
        switch = find_switch(app.body)
        hint = next(w for w in switch.master.winfo_children() if isinstance(w, ui.ttk.Label))
        self.assertIn("до выхода", hint.cget("text"))
        with patch.object(ui.storage, "write_key", side_effect=[False, True]) as write, \
                patch.object(ui.storage, "delete_key", return_value=True) as delete:
            switch.invoke()
            self.assertTrue(switch.instate(["!selected"]))
            self.assertFalse(app.key_saved)
            switch.invoke()
            self.assertEqual(write.call_count, 2)
            self.assertTrue(switch.instate(["selected"]))
            self.assertIn("сохранён", hint.cget("text"))
            app.busy = True
            switch.invoke()
            self.assertTrue(switch.instate(["selected"]))
            delete.assert_not_called()
            app.busy = False
            switch.invoke()
            delete.assert_called_once()
            self.assertTrue(switch.winfo_exists())
            self.assertFalse(app.key_saved)
            self.assertIn("до выхода", hint.cget("text"))
        self.assertFalse(self.callbacks)

    def test_slim_scrollbars_drag_and_page_in_both_directions(self):
        root = self.app.root
        frame = tk.Frame(root)
        frame.place(x=20, y=20)
        canvas = tk.Canvas(frame, width=320, height=240, scrollregion=(0, 0, 1600, 1200))
        canvas.grid(row=0, column=0)
        right = ui.ttk.Scrollbar(frame, style="Page.Vertical.TScrollbar", command=canvas.yview)
        right.grid(row=0, column=1, sticky="ns")
        bottom = ui.ttk.Scrollbar(frame, orient="horizontal", command=canvas.xview)
        bottom.grid(row=1, column=0, sticky="ew")
        canvas.configure(yscrollcommand=right.set, xscrollcommand=bottom.set)
        root.update()

        for bar, view in ((right, canvas.yview), (bottom, canvas.xview)):
            def point(offset):
                # The transparent margin also accepts a drag.
                return dict(x=1, y=offset) if bar is right else dict(x=offset, y=1)

            self.assertTrue(bar.identify(**point(8)).endswith("thumb"))
            self.assertTrue(bar.identify(**point(210)).endswith("trough"))
            bar.event_generate("<ButtonPress-1>", **point(8))
            bar.event_generate("<B1-Motion>", **point(54))
            bar.event_generate("<ButtonRelease-1>", **point(54))
            root.update()
            first = view()[0]
            self.assertGreater(first, 0)
            bar.event_generate("<ButtonPress-1>", **point(210))
            bar.event_generate("<ButtonRelease-1>", **point(210))
            root.update()
            self.assertGreater(view()[0], first)

        canvas.configure(scrollregion=(0, 0, 80, 60))
        root.update()
        for bar in (right, bottom):
            self.assertTrue(bar.instate(["disabled"]))
        self.assertFalse(self.callbacks)
