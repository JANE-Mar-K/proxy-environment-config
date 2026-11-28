"""Shared desktop window and control styling."""
import ctypes
from ctypes import wintypes
import tkinter as tk
from tkinter import font as tkfont, ttk


BG = "#121a28"
SURFACE = "#1c293b"
BORDER = "#30445f"
TEXT = "#e8eff9"
MUTED = "#a8b8cc"
ACCENT = "#8bd6e7"
HOVER = "#2e465f"


def window_handle(window):
    ancestor = ctypes.windll.user32.GetAncestor
    ancestor.argtypes = (wintypes.HWND, wintypes.UINT)
    ancestor.restype = wintypes.HWND
    handle = window.winfo_id()
    return ancestor(handle, 2) or handle


def round_window(window, radius=18):
    hwnd = window_handle(window)
    bounds = wintypes.RECT()
    ctypes.windll.user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(bounds))
    size = (bounds.right - bounds.left + 1, bounds.bottom - bounds.top + 1, radius)
    if getattr(window, "_rounded_size", None) == size or min(size[:2]) < 2:
        return
    create = ctypes.windll.gdi32.CreateRoundRectRgn
    create.argtypes = (ctypes.c_int,) * 6
    create.restype = wintypes.HRGN
    region = create(0, 0, *size[:2], radius * 2, radius * 2)
    if region:
        apply = ctypes.windll.user32.SetWindowRgn
        apply.argtypes = (wintypes.HWND, wintypes.HRGN, wintypes.BOOL)
        window._rounded_size = size
        if not apply(hwnd, region, True):
            window._rounded_size = None
            ctypes.windll.gdi32.DeleteObject(wintypes.HRGN(region))


def configure_theme(window):
    style = ttk.Style(window)
    if "clam" in style.theme_names():
        style.theme_use("clam")
    style.configure("TFrame", background=BG)
    style.configure("TLabel", background=BG, foreground=TEXT, font=("Segoe UI", 10))
    style.configure("TCheckbutton", background=BG, foreground=TEXT, indicatormargin=6)
    style.map("TCheckbutton", background=[("active", SURFACE)], foreground=[("disabled", MUTED)])
    for name in ("TEntry", "TCombobox"):
        style.configure(name, fieldbackground=SURFACE, background=SURFACE,
                        foreground=TEXT, insertcolor=TEXT, bordercolor=BORDER, padding=5)
        style.map(name, fieldbackground=[("readonly", SURFACE)], foreground=[("readonly", TEXT)])
    style.configure("Treeview", background=SURFACE, fieldbackground=SURFACE, foreground=TEXT,
                    rowheight=29, borderwidth=0, font=("Segoe UI", 10))
    style.configure("Treeview.Heading", background=BG, foreground=MUTED, borderwidth=0,
                    font=("Segoe UI", 9, "bold"))
    style.map("Treeview", background=[("selected", HOVER)], foreground=[("selected", TEXT)])
    style.configure("Vertical.TScrollbar", background=SURFACE, troughcolor=BG, bordercolor=BG, arrowcolor=MUTED)


def dialog(parent, title):
    window = tk.Toplevel(parent)
    window.title(title)
    window.configure(bg=BG)
    window.attributes("-topmost", True)
    window.attributes("-alpha", 0.96)
    value = ctypes.c_int(2)
    ctypes.windll.dwmapi.DwmSetWindowAttribute(
        wintypes.HWND(window_handle(window)), 33, ctypes.byref(value), ctypes.sizeof(value),
    )
    window.bind("<Configure>", lambda event: round_window(window, 14) if event.widget == window else None)
    return window


def rounded_surface(canvas, width, height, radius, color, edge, **options):
    return canvas.create_polygon(
        radius, 1, width - radius, 1, width, 1, width, radius, width, height - 1,
        width - radius, height - 1, radius, height - 1, 1, height - 1, 1, radius, 1, 1,
        smooth=True, splinesteps=24, fill=color, outline=edge, **options,
    )


class Card(tk.Canvas):
    def __init__(self, parent, inset=8):
        super().__init__(parent, borderwidth=0, highlightthickness=0, bg=parent.cget("bg"), height=1)
        self.inset = inset
        self.content = tk.Frame(self, bg=SURFACE)
        self.surface = self.create_window(inset, inset, anchor="nw", window=self.content)
        self.bind("<Configure>", self._draw)
        self.content.bind("<Configure>", self._size)

    def _size(self, _event):
        self.configure(height=self.content.winfo_reqheight() + 2 * self.inset)

    def _draw(self, event):
        self.delete("background")
        self.itemconfigure(self.surface, width=max(1, event.width - 2 * self.inset))
        shape = rounded_surface(self, event.width - 1, event.height - 1, 15, SURFACE, BORDER, tags="background")
        self.tag_lower(shape)


class Pill(tk.Canvas):
    def __init__(self, parent, text, command, *, primary=False, state="normal", font=("Segoe UI", 9)):
        self.text = text
        self.command = command
        self.primary = primary
        self.state = state
        self.hot = False
        self.focused = False
        self.face = tkfont.Font(parent, font=font)
        super().__init__(parent, width=self.face.measure(text) + 22, height=max(26, self.face.metrics("linespace") + 10),
                         highlightthickness=0, borderwidth=0,
                         bg=BG if isinstance(parent, ttk.Frame) else parent.cget("bg"), takefocus=True)
        self.bind("<Configure>", self.redraw)
        self.bind("<Enter>", lambda _event: self._hover(True))
        self.bind("<Leave>", lambda _event: self._hover(False))
        self.bind("<FocusIn>", lambda _event: self._focus(True))
        self.bind("<FocusOut>", lambda _event: self._focus(False))
        self.bind("<ButtonRelease-1>", lambda event: self.invoke() if
                  0 <= event.x <= self.winfo_width() and 0 <= event.y <= self.winfo_height() else None)
        self.bind("<space>", lambda _event: self.invoke())
        self.bind("<Return>", lambda _event: self.invoke())

    def configure(self, cnf=None, **kwargs):
        text = kwargs.pop("text", None)
        state = kwargs.pop("state", None)
        if text is not None:
            self.text = text
            kwargs["width"] = self.face.measure(text) + 22
        if state is not None:
            self.state = state
            kwargs["takefocus"] = state != "disabled"
        result = super().configure(cnf, **kwargs)
        if text is not None or state is not None:
            self.redraw()
        return result

    config = configure

    def _hover(self, value):
        self.hot = value
        self.redraw()

    def _focus(self, value):
        self.focused = value
        self.redraw()

    def redraw(self, _event=None):
        self.delete("all")
        w, h = self.winfo_width() - 1, self.winfo_height() - 1
        if w < 4 or h < 4:
            return
        radius = min(w, h) / 2
        face = ACCENT if self.primary else SURFACE
        ink = BG if self.primary else TEXT
        edge = ACCENT if self.focused else BORDER
        if self.state == "disabled":
            face, ink = SURFACE, MUTED
        elif self.hot:
            face, ink = HOVER, TEXT
        rounded_surface(self, w, h, radius, face, edge)
        self.create_text(w / 2, h / 2, text=self.text, fill=ink, font=self.face)

    def invoke(self):
        if self.state != "disabled":
            return self.command()
