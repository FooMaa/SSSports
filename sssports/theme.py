"""Desktop palette, typography and native canvas artwork."""
from io import BytesIO
from pathlib import Path
import sys
import tkinter as tk
from tkinter import ttk

from PIL import Image, ImageDraw

BG = "#eff4fc"
CARD = "#ffffff"
INK = "#102441"
MUTED = "#50657e"
ACCENT = "#00756f"
NAVY = "#101f43"
LINE = "#dce6f1"
MINT = "#57efd1"
BLUE = "#235edb"
SKY = "#92d9ff"
LILAC = "#cbbdff"
GOLD = "#ffda85"
CORAL = "#ffac91"
# Foreground and soft background pairs keep the load levels legible without the dots.
INTENSITIES = {
    "Отдых": ("#536786", "#f0f4fb"),
    "Лёгкая": ("#007168", "#e0f8ef"),
    "Умеренная": ("#915208", "#fff3d8"),
    "Интенсивная": ("#aa3b29", "#ffebe4"),
    "Старт": (BLUE, "#e1ecff"),
}
METRICS = {
    "sleep": ("#6550be", "#f0ecff"), "hrv": ("#1760bb", "#e9f2ff"),
    "rhr": ("#b7375c", "#ffedf2"), "minutes": ("#007064", "#def8ef"),
    "weight": ("#435c85", "#edf3fb"), "battery": ("#08715c", "#def8ef"),
    "stress": ("#9f5613", "#fff1df"), "vo2": ("#146c91", "#e0f6ff"),
}
FONT = {"win32": "Segoe UI", "darwin": "Helvetica Neue"}.get(sys.platform, "Noto Sans")


def font(size, weight="normal"):
    # Pixel sizes keep dropdowns, labels and the graph on the same scale.
    return FONT, -round(size * 1.35 + (3 if size < 12 else 2)), weight


def configure(root):
    for event in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
        root.bind(event, _scroll_under_pointer, add="+")
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure(".", font=font(10), foreground=INK)
    style.configure("TButton", background="#dfebf7", padding=(13, 7), borderwidth=0, font=font(9, "bold"))
    style.map("TButton", background=[("active", "#cddff4")], foreground=[("disabled", "#8191a4")])
    style.configure("Accent.TButton", background=ACCENT, foreground="white", padding=(17, 9))
    style.map("Accent.TButton", background=[("active", "#005550")])
    style.configure("Nav.TButton", background=NAVY, foreground="#bdcde0", padding=(15, 11), font=font(10))
    style.map("Nav.TButton", background=[("active", "#193353")])
    style.configure("Selected.TButton", background="#2355b0", foreground=CARD,
                    padding=(15, 11), font=font(10, "bold"))
    style.map("Selected.TButton", background=[("active", "#3167c8")])
    style.configure("TEntry", padding=6, fieldbackground=CARD, bordercolor="#bfcede",
                    lightcolor=CARD, darkcolor=CARD, background=CARD)
    style.map("TEntry", bordercolor=[("focus", ACCENT)])
    configure_controls(root, style)
    style.configure("Section.TButton", background=CARD, foreground=MUTED, padding=(10, 9), font=font(10, "bold"))
    style.configure("ActiveTab.TButton", background=ACCENT, foreground=CARD, padding=(10, 9), font=font(10, "bold"))
    style.map("ActiveTab.TButton", background=[("active", "#005550")])
    style.configure("Status.TLabel", background=BG, foreground=MUTED, font=font(9))
    style.configure("Treeview", background=CARD, fieldbackground=CARD, rowheight=37, borderwidth=0)
    style.map("Treeview", background=[("selected", "#c9f4ed")], foreground=[("selected", "#004e48")])
    style.configure("Treeview.Heading", font=font(9, "bold"), background="#dce8fd",
                    padding=(5, 9), relief="flat")


# Accent, text, field, border. The same choice keeps its color across pages.
CHOICES = {
    "Blue": (BLUE, "#143f87", "#e7f0ff", "#9cbbf6"),
    "Violet": ("#7151bf", "#50318e", "#f0ebff", "#bdaaf1"),
    "Teal": (ACCENT, "#00564f", "#e0f8f2", "#80d3c4"),
}


def _photo(root, image, size):
    png = BytesIO()
    image.resize(size, Image.Resampling.LANCZOS).save(png, format="PNG")
    return tk.PhotoImage(master=root, data=png.getvalue())


def configure_controls(root, style):
    # Ttk stores only Tcl image names. Keep the objects alive with this root.
    if hasattr(root, "_control_images"):
        return
    root._control_images = []
    with Image.open(Path(__file__).resolve().parents[1] / "packaging" / "SSSports.png") as icon:
        root._app_icons = {n: _photo(root, icon, (n, n)) for n in (256, 16, 24, 32, 48, 64)}
    # The macOS application bundle supplies its own high-resolution Dock icon.
    if sys.platform != "darwin" or not getattr(sys, "frozen", False):
        root.iconphoto(True, *root._app_icons.values())

    def picture(size, paint):
        image = Image.new("RGBA", tuple(4 * n for n in size))
        paint(ImageDraw.Draw(image))
        icon = _photo(root, image, size)
        root._control_images.append(icon)
        return icon

    configure_switch(style, picture)
    configure_choices(root, style, picture)
    configure_scrollbars(style, picture)


def configure_scrollbars(style, picture):
    """Keep Tk's native drag and page bindings, with a wider hit area than the thumb."""
    style.element_create("Flat.trough", "from", "default", "trough")
    for axis in ("Vertical", "Horizontal"):
        vertical = axis == "Vertical"
        size = (16, 32) if vertical else (32, 16)
        border = (0, 8, 0, 8) if vertical else (8, 0, 8, 0)

        def thumb(color, inset):
            def paint(draw):
                x, y = (inset, 2) if vertical else (2, inset)
                bounds = (4 * x, 4 * y, 4 * (size[0] - x) - 1, 4 * (size[1] - y) - 1)
                draw.rounded_rectangle(bounds, radius=4 * (8 - inset), fill=color)
            return picture(size, paint)

        name = f"{axis}.TScrollbar"
        element = f"Slim.{axis}.thumb"
        style.element_create(element, "image", thumb("#8ca2bc", 4),
                             ("disabled", picture(size, lambda draw: None)),
                             ("pressed", thumb("#365f97", 3)),
                             ("active", thumb("#597da8", 3)), border=border, sticky="nsew")
        style.layout(name, [("Flat.trough", {"sticky": "nsew", "children": [
            (element, {"sticky": "nsew"})]})])
        style.configure(name, borderwidth=0, troughrelief="flat", troughcolor=CARD, background=CARD)
    style.configure("Page.Vertical.TScrollbar", troughcolor=BG, background=BG)


def configure_switch(style, picture):
    """Use a native checkbutton so keyboard, focus and variable bindings still work."""
    def switch(on, *, active=False, focus=False, disabled=False):
        track = ("#005f58" if active else "#008578") if on else ("#526985" if active else "#70849e")
        if disabled:
            track = "#a9b8cb"

        def paint(draw):
            if focus:
                draw.rounded_rectangle((1, 1, 238, 142), 71, outline=BLUE, width=7)
            draw.rounded_rectangle((16, 16, 223, 127), 56, fill=track)
            x = 168 if on else 72
            draw.ellipse((x - 43, 29, x + 43, 115), fill=CARD)
            if on:
                draw.line([(x - 21, 71), (x - 5, 87), (x + 23, 57)], fill=track, width=10, joint="curve")

        return picture((60, 36), paint)

    style.element_create("Switch.indicator", "image", switch(False),
                         ("disabled", "selected", switch(True, disabled=True)),
                         ("disabled", switch(False, disabled=True)),
                         ("focus", "selected", switch(True, focus=True)),
                         ("focus", switch(False, focus=True)),
                         ("active", "selected", switch(True, active=True)),
                         ("active", switch(False, active=True)), ("selected", switch(True)))
    style.layout("Switch.TCheckbutton", [
        ("Switch.indicator", {"side": "left", "sticky": ""}),
        ("Checkbutton.padding", {"side": "left", "children": [
            ("Checkbutton.label", {"sticky": "w"})]})])
    style.configure("Switch.TCheckbutton", background=CARD, foreground=INK,
                    font=font(10, "bold"), padding=(8, 0, 0, 0))
    style.map("Switch.TCheckbutton", background=[("active", CARD)],
              foreground=[("disabled", MUTED), ("active", ACCENT)])


def configure_choices(root, style, picture):
    """Style native comboboxes without replacing their keyboard or editing behavior."""
    def field(fill, outline, weight=1):
        # Tk tiles the centre between the 10px borders on every repaint.
        # A wide tile keeps a full-width picker down to a handful of copies.
        return picture((80, 36), lambda draw: draw.rounded_rectangle(
            (0, 0, 80 * 4 - 1, 36 * 4 - 1), 33, fill=fill, outline=outline, width=weight * 4))

    def arrow(fill, opened=False):
        def paint(draw):
            draw.rounded_rectangle((0, 0, 111, 111), 26, fill=fill)
            points = [(34, 48), (56, 68), (78, 48)]
            if opened:
                points = [(x, 112 - y) for x, y in points]
            draw.line(points, fill=CARD, width=10, joint="curve")
        return picture((33, 28), paint)

    disabled_field = field("#f2f4f8", "#ced8e7")
    disabled_arrow = arrow("#9baabd")
    for color, (accent, text, tint, border) in CHOICES.items():
        name = color + ".TCombobox"
        edge, button = color + ".field", color + ".downarrow"
        focus = field(tint, accent, 2)
        style.element_create(edge, "image", field(tint, border),
                             ("disabled", disabled_field), ("pressed", focus), ("focus", focus),
                             ("active", field(tint, accent)), border=10, width=22, height=22, padding=0, sticky="nsew")
        style.element_create(button, "image", arrow(accent), ("disabled", disabled_arrow),
                             ("pressed", arrow(text, True)), ("active", arrow(text)))
        style.layout(name, [(edge, {"sticky": "nsew", "children": [
            (button, {"side": "right", "sticky": ""}),
            ("Combobox.padding", {"sticky": "nsew", "children": [
                ("Combobox.textarea", {"sticky": "nsew"})]})]})])
        style.configure(name, padding=(10, 8, 4, 8), foreground=text, insertcolor=text,
                        selectbackground=accent, selectforeground=CARD, fieldbackground=tint)
        # The corners outside the rounded field match the page or dialog behind it.
        style.map("Card." + name, background=[("", CARD)])
        style.map(name, background=[("", BG)], foreground=[("disabled", MUTED), ("!disabled", text)],
                  fieldbackground=[("disabled", "#f2f4f8"), ("!disabled", tint)],
                  selectbackground=[("readonly", tint)], selectforeground=[("readonly", text)])
    for key, value in {
        "font": font(10), "selectForeground": CARD,
        "selectBorderWidth": 3, "borderWidth": 0, "highlightThickness": 0,
    }.items():
        root.option_add("*TCombobox*Listbox." + key, value)
    style.configure("ComboboxPopdownFrame", borderwidth=1, relief="flat", background="#a6bff1")


def choice(parent, color, **options):
    options.setdefault("font", font(10))
    prefix = "Card." if parent.cget("background") == CARD else ""
    # Scope the native dropdown list colors by widget name. Names can be reused
    # on different pages, keeping the Tk option database independent of redraws.
    stem = "pick" + color
    name = stem
    index = 1
    while name in parent.children:
        index += 1
        name = f"{stem}{index}"
    accent, text, tint, _ = CHOICES[color]
    for key, value in (("background", tint), ("foreground", text), ("selectBackground", accent)):
        parent.option_add(f"*{name}*Listbox.{key}", value)
    return ttk.Combobox(parent, name=name, style=prefix + color + ".TCombobox", **options)


def selection_detail(parent, boxes):
    """Show the full selected values below controls that cannot fit them."""
    label = tk.Label(parent, bg=BG, fg=MUTED, font=font(9), anchor="w", justify="left")
    widths = [(box, box.tk.call("font", "measure", box.cget("font"), box.get())) for box in boxes]

    def fit(_):
        overflow = [box.get() for box, width in widths if width + 50 > box.winfo_width()]
        if overflow:
            label.configure(text="\n".join(overflow), wraplength=max(200, parent.winfo_width() - 10))
            label.grid(row=2, column=0, columnspan=4, sticky="ew", pady=(3, 0))
        else:
            label.grid_remove()

    for box in boxes:
        box.bind("<Configure>", fit, add="+")


def scroll_columns(table, column, values, *, bold=False):
    """Keep long names readable without stealing space from other columns."""
    # Measure each distinct name once using the same font as the rows.
    probe = tk.Canvas(table)
    item = probe.create_text(0, 0, font=font(10, "bold" if bold else "normal"))
    width = table.column(column, "width")
    for value in set(values):
        probe.itemconfigure(item, text=value)
        left, _, right, _ = probe.bbox(item)
        width = max(width, right - left + 14)
    probe.destroy()
    table.column(column, minwidth=width, width=width)
    bar = ttk.Scrollbar(table.master, orient="horizontal", command=table.xview)

    def update(first, last):
        if float(first) > 0 or float(last) < 1:
            if not bar.winfo_manager():
                bar.pack(side="bottom", fill="x", before=table)
            bar.set(first, last)
        elif bar.winfo_manager():
            bar.pack_forget()

    table.configure(xscrollcommand=update)


def logo(parent):
    mark = tk.Label(parent, image=parent.winfo_toplevel()._app_icons[48], bg=NAVY, borderwidth=0)
    mark.pack(side="left", padx=(0, 8))


def skating_art(canvas, right, bottom, scale):
    """Draw the skater in profile, in a low gliding position."""
    def coords(points):
        return [(right + (x-230)*scale, bottom + (y-134)*scale) for x, y in points]

    def shape(color, *points):
        canvas.create_polygon(coords(points), fill=color)

    def stroke(color, width, *points):
        canvas.create_line(coords(points), fill=color, width=width*scale, capstyle="round", joinstyle="round")

    for i, width in enumerate((58, 34, 72, 39)):
        y = 44 + i*17
        stroke("#3875ae", 1.5, (81-width, y), (81, y))
    stroke("#427db5", 2, (9, 126), (228, 126))
    stroke(MINT, 1, (115, 130), (196, 130))
    # Trailing leg, skate, and rear arm.
    shape("#517fd9", (89, 49), (108, 61), (77, 89), (32, 99), (28, 93), (63, 74))
    shape("#82b3fc", (63, 74), (89, 49), (95, 55), (73, 79), (33, 96), (28, 93))
    shape("#081e3e", (32, 92), (35, 101), (24, 108), (16, 106), (23, 94))
    stroke("#d2efff", 2, (12, 107), (37, 112))
    shape("#3465b6", (147, 24), (113, 24), (75, 35), (62, 33), (73, 28), (111, 12), (152, 15))
    # Bent knee and supporting leg.
    shape("#2762ca", (87, 48), (108, 45), (156, 74), (157, 83), (120, 116),
          (108, 113), (130, 82), (89, 68), (82, 57))
    shape("#9bc3ff", (131, 81), (151, 77), (145, 87), (114, 114), (108, 113))
    shape("#0a234c", (108, 111), (122, 114), (141, 119), (140, 123), (104, 123))
    stroke("#f1fcff", 2.4, (98, 125), (149, 125))
    # Suit, shoulder stripe and reaching arm.
    shape("#d9f6ff", (82, 55), (88, 42), (127, 19), (147, 14), (164, 20),
          (173, 35), (154, 48), (114, 53), (105, 61))
    shape("#54ead1", (85, 49), (121, 29), (147, 23), (162, 34), (132, 43), (108, 59), (89, 62))
    shape("#158ea7", (84, 55), (112, 47), (144, 33), (156, 45), (116, 53), (105, 65), (90, 67))
    shape("#4481ee", (155, 23), (168, 29), (158, 53), (185, 68), (181, 75),
          (140, 59), (139, 49))
    stroke("#92ccff", 3, (160, 30), (150, 52), (174, 66))
    shape("#081e3e", (184, 67), (201, 74), (202, 79), (191, 77), (180, 74))
    # Helmet and visor.
    shape("#162f57", (164, 24), (174, 16), (199, 21), (198, 35), (188, 45), (169, 38))
    shape("#f1fcff", (162, 22), (169, 10), (186, 6), (199, 11), (207, 23), (177, 27))
    shape("#58ebce", (177, 26), (206, 22), (196, 34), (183, 34))
    stroke("#2873c0", 2, (170, 19), (183, 13), (194, 13))


def banner(parent, items, *, height=152):
    canvas = tk.Canvas(parent, bg="#112e55", height=height, highlightthickness=0)
    canvas.pack(fill="x", pady=(0, 14))

    def paint(event):
        w, h = event.width, event.height
        canvas.delete("all")
        art = min(w * .24, h * 1.9)
        # Interpolate across the banner, behind the labels and skating illustration.
        for i in range(96):
            rgb = tuple(round(a + (b-a)*i/95) for a, b in zip((16, 36, 76), (33, 72, 152)))
            canvas.create_rectangle(i*w/96, 0, (i+1)*w/96+1, h, fill="#%02x%02x%02x" % rgb, outline="")
        for offset, color in ((45, "#1c478e"), (15, "#285dc1"), (-20, "#346fd9")):
            x = w-art-offset
            canvas.create_polygon(x-45, h, x+45, 0, w, 0, w, h, fill=color)
        skating_art(canvas, w-12, h-9, min((h-14)/134, art/230))
        step = (w-art-8)/len(items)
        for i, (caption, value, detail) in enumerate(items):
            x = i * step + 23
            if i:
                canvas.create_line(x-19, 25, x-19, h-25, fill="#345578")
            canvas.create_text(x, 25, text=caption, font=font(10, "bold"), fill="#c6dbf3", anchor="w")
            size = 27 if i < 2 else 21
            label = canvas.create_text(x, h/2-3, text=value, font=font(size, "bold"),
                                       fill=(MINT, CARD, GOLD)[i], anchor="w")
            while canvas.bbox(label)[2] - x > step-35 and size > 14:
                size -= 1
                canvas.itemconfigure(label, font=font(size, "bold"))
            canvas.create_text(x, h-27, text=detail, width=step-25, font=font(9), fill="#c6dbf3", anchor="w")

    canvas.bind("<Configure>", paint)
    return canvas


def _scroll_under_pointer(event):
    widget = event.widget
    while isinstance(widget, tk.Widget):
        if isinstance(widget, (ttk.Combobox, ttk.Treeview, tk.Text, tk.Listbox)):
            return
        if hasattr(widget, "_scroll_canvas"):
            widget._scroll_canvas.yview_scroll(-2 if event.num == 4 or event.delta > 0 else 2, "units")
            return
        widget = widget.master


def scroll_page(parent, *, expand=False):
    """Let the content request its height, with a viewport minimum for tall screens."""
    canvas = tk.Canvas(parent, bg=BG, highlightthickness=0, yscrollincrement=24)
    scroll = ttk.Scrollbar(parent, orient="vertical", style="Page.Vertical.TScrollbar", command=canvas.yview)
    canvas.configure(yscrollcommand=scroll.set)
    canvas.pack(side="left", fill="both", expand=True)
    layout = tk.Frame(canvas, bg=BG)
    canvas._scroll_canvas = canvas
    window = canvas.create_window((0, 0), window=layout, anchor="nw")
    shape = None

    def fit(_):
        nonlocal shape
        width, viewport, requested = canvas.winfo_width(), canvas.winfo_height(), layout.winfo_reqheight()
        # Moving the embedded window while scrolling also emits Configure.
        if shape == (width, viewport, requested):
            return
        shape = width, viewport, requested
        if requested > viewport and not scroll.winfo_manager():
            scroll.pack(side="right", fill="y", before=canvas)
        elif requested <= viewport and scroll.winfo_manager():
            scroll.pack_forget()
        canvas.itemconfigure(window, width=width, height=viewport if expand and requested <= viewport else 0)
        canvas.configure(scrollregion=(0, 0, width, max(requested, viewport)))

    canvas.bind("<Configure>", fit)
    layout.bind("<Configure>", fit)
    return layout
