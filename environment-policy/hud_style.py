"""Shared desktop window and control styling."""
import ctypes
from ctypes import wintypes
import tkinter as tk
from tkinter import font as tkfont, ttk


BG = "#000000"
SURFACE = "#151515"
BORDER = "#383838"
TEXT = "#f0f0f0"
MUTED = "#b5b5b5"
ACCENT = "#dedede"
HOVER = "#2a2a2a"

SWP_NOSIZE = 0x0001
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
USER = ctypes.WinDLL("user32", use_last_error=True)
USER.GetWindowRect.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.RECT))
USER.GetWindowRect.restype = wintypes.BOOL
USER.SetWindowPos.argtypes = (wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                              ctypes.c_int, ctypes.c_int, wintypes.UINT)
USER.SetWindowPos.restype = wintypes.BOOL
USER.GetAncestor.argtypes = (wintypes.HWND, wintypes.UINT)
USER.GetAncestor.restype = wintypes.HWND


class MonitorInfo(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("monitor", wintypes.RECT),
                ("work", wintypes.RECT), ("flags", wintypes.DWORD)]


def monitor_bounds(x, y):
    USER.MonitorFromPoint.argtypes = (wintypes.POINT, wintypes.DWORD)
    USER.MonitorFromPoint.restype = wintypes.HMONITOR
    USER.GetMonitorInfoW.argtypes = (wintypes.HMONITOR, ctypes.POINTER(MonitorInfo))
    info = MonitorInfo()
    info.size = ctypes.sizeof(info)
    monitor = USER.MonitorFromPoint(wintypes.POINT(int(x), int(y)), 2)
    if USER.GetMonitorInfoW(monitor, ctypes.byref(info)):
        return info.work.left, info.work.top, info.work.right, info.work.bottom
    return 0, 0, USER.GetSystemMetrics(0), USER.GetSystemMetrics(1)


def window_handle(window):
    handle = window.winfo_id()
    return USER.GetAncestor(handle, 2) or handle


def window_rect(window):
    bounds = wintypes.RECT()
    if not USER.GetWindowRect(window_handle(window), ctypes.byref(bounds)):
        raise ctypes.WinError(ctypes.get_last_error())
    return bounds.left, bounds.top, bounds.right, bounds.bottom


def place_window(window, x, y, *, topmost=False):
    after = wintypes.HWND(-1) if topmost else None
    flags = SWP_NOSIZE | SWP_NOACTIVATE
    if not topmost:
        flags |= SWP_NOZORDER
    if not USER.SetWindowPos(window_handle(window), after, x, y, 0, 0, flags):
        raise ctypes.WinError(ctypes.get_last_error())


def clamp_window(x, y, width, height, bounds):
    left, top, right, bottom = bounds
    return max(left, min(x, right - width)), max(top, min(y, bottom - height))


def round_window(window, radius=18):
    hwnd = window_handle(window)
    left, top, right, bottom = window_rect(window)
    size = (right - left + 1, bottom - top + 1, radius)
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
    style.configure("Form.TLabel", foreground=MUTED, font=("Segoe UI", 9, "bold"))
    style.configure("TCheckbutton", background=BG, foreground=TEXT, indicatormargin=6)
    style.map("TCheckbutton", background=[("active", SURFACE)], foreground=[("disabled", MUTED)])
    for name in ("TEntry", "TCombobox"):
        style.configure(name, fieldbackground=SURFACE, background=SURFACE,
                        foreground=TEXT, insertcolor=TEXT, bordercolor=BORDER,
                        lightcolor=BORDER, darkcolor=BORDER, arrowcolor=TEXT, padding=(8, 5))
        style.map(name, fieldbackground=[("readonly", SURFACE)], foreground=[("readonly", TEXT)])
    style.configure("Treeview", background=SURFACE, fieldbackground=SURFACE, foreground=TEXT,
                    rowheight=29, borderwidth=0, font=("Segoe UI", 10))
    style.configure("Treeview.Heading", background=BG, foreground=MUTED, borderwidth=0,
                    lightcolor=BG, darkcolor=BG, font=("Segoe UI", 9, "bold"))
    style.map("Treeview", background=[("selected", HOVER)], foreground=[("selected", TEXT)])
    style.configure("Vertical.TScrollbar", background=SURFACE, troughcolor=BG, bordercolor=BG, arrowcolor=MUTED)


def dialog(parent, title):
    window = tk.Toplevel(parent)
    window.withdraw()
    window.title(title)
    window.overrideredirect(True)
    window.configure(bg=BORDER)
    window.attributes("-topmost", True)
    window.attributes("-alpha", 0.96)

    shell = tk.Frame(window, bg=BG)
    shell.pack(fill="both", expand=True, padx=1, pady=1)
    header = tk.Frame(shell, bg=BG, cursor="fleur")
    header.pack(fill="x", padx=18, pady=(12, 9))
    heading = tk.Label(header, text=title, bg=BG, fg=TEXT, font=("Segoe UI", 13, "bold"),
                       cursor="fleur")
    heading.pack(side="left")
    Pill(header, "关闭", window.destroy).pack(side="right")
    tk.Frame(shell, bg=BORDER, height=1).pack(fill="x", padx=18)
    body = ttk.Frame(shell, padding=(18, 12, 18, 17))
    body.pack(fill="both", expand=True)
    anchor = None

    def press(event):
        nonlocal anchor
        x, y, _, _ = window_rect(window)
        anchor = (event.x_root - x, event.y_root - y)

    def move(event):
        if anchor is not None:
            place_window(window, event.x_root - anchor[0], event.y_root - anchor[1])

    def finish(event):
        nonlocal anchor
        if anchor is None:
            return
        x, y, right, bottom = window_rect(window)
        place_window(window, *clamp_window(
            x, y, right - x, bottom - y, monitor_bounds(event.x_root, event.y_root),
        ))
        anchor = None

    for handle in (header, heading):
        handle.bind("<ButtonPress-1>", press)
        handle.bind("<B1-Motion>", move)
        handle.bind("<ButtonRelease-1>", finish)

    def show():
        if not window.winfo_exists():
            return
        window.update_idletasks()
        width, height = window.winfo_reqwidth(), window.winfo_reqheight()
        owner_left, owner_top, owner_right, owner_bottom = window_rect(parent.winfo_toplevel())
        x, y = (owner_left + owner_right - width) // 2, (owner_top + owner_bottom - height) // 2
        bounds = monitor_bounds((owner_left + owner_right) // 2, (owner_top + owner_bottom) // 2)
        window.geometry(f"{width}x{height}")
        window.deiconify()
        window.update_idletasks()
        place_window(window, *clamp_window(x, y, width, height, bounds), topmost=True)
        round_window(window, 16)
        window.focus_force()

    window.bind("<Configure>", lambda event: round_window(window, 16) if event.widget == window else None)
    window.bind("<Escape>", lambda _event: window.destroy())
    window.after(0, show)
    return window, body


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
    def fit(self, content_height):
        self.configure(height=content_height + 2 * self.inset)
        self.itemconfigure(self.surface, height=content_height)

    def _draw(self, event):
        self.delete("background")
        self.itemconfigure(self.surface, width=max(1, event.width - 2 * self.inset))
        radius = min(14, event.width // 2, event.height // 2)
        shape = rounded_surface(self, event.width - 1, event.height - 1, radius, SURFACE, BORDER, tags="background")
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
