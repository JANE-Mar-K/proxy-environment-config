"""Desktop monitor with a compact screen-edge tab and a local environment assistant."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import time
import tkinter as tk
from tkinter import font as tkfont

from .hud_environment import EnvironmentPane
from .hud_style import ACCENT, BG, BORDER, HOVER, MUTED, SURFACE, TEXT, configure_theme, round_window, window_handle
from .obs.rules import short_label
from .obs.sampler import fmt_bps

FG = TEXT
DIM = "#8799b0"
KEY = MUTED
SEP = BORDER
MENU_BG = BG
MENU_HL = HOVER
MENU_BORDER = BORDER

LEVEL_COLOR = {
    "ok": "#4ade80",
    "info": "#8b8b93",
    "warn": "#fbbf24",
    "bad": "#f87171",
    "leak": "#ff3b5c",
}
LEVEL_ICON = {"ok": "✓", "warn": "⚠", "bad": "✕", "leak": "✕", "info": "○"}

FONT_CANDIDATES = ["Cascadia Mono", "Consolas", "JetBrains Mono", "Courier New"]

# ---------------------------------------------------------------- 尺寸
COL_KEY_W = 46
COL_VAL_W = 198
COL_GAP = 10
MAX_ROWS = 8
MIN_WIDTH = 470

DOCK_SNAP = 26
TAB_THICKNESS = 12
TAB_LENGTH = 78
HIT_MARGIN = 5          # 悬停判定的外扩像素
COLLAPSE_DELAY = 0.65
POLL_MS = 160
TOPMOST_EVERY = 5       # 每 N 次轮询重申一次置顶

FS_SMALL = 9
FS_TIME = 13

# Win32
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
HWND_TOPMOST = -1
GWL_EXSTYLE = -20
WS_EX_TRANSPARENT = 0x00000020
WS_EX_LAYERED = 0x00080000


def _pick_font(root) -> str:
    try:
        fams = set(tkfont.families(root))
    except Exception:
        return "Consolas"
    for f in FONT_CANDIDATES:
        if f in fams:
            return f
    return "Consolas"


class MonitorInfo(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("monitor", wintypes.RECT),
                ("work", wintypes.RECT), ("flags", wintypes.DWORD)]


def monitor_bounds(x, y):
    user = ctypes.windll.user32
    find = user.MonitorFromPoint
    find.argtypes = (wintypes.POINT, wintypes.DWORD)
    find.restype = wintypes.HMONITOR
    info = MonitorInfo()
    info.size = ctypes.sizeof(info)
    monitor = find(wintypes.POINT(int(x), int(y)), 2)
    if user.GetMonitorInfoW(wintypes.HMONITOR(monitor), ctypes.byref(info)):
        return info.work.left, info.work.top, info.work.right, info.work.bottom
    return 0, 0, user.GetSystemMetrics(0), user.GetSystemMetrics(1)


def _ellipsis(s: str, n: int) -> str:
    s = str(s)
    return s if len(s) <= n else s[: n - 1] + "…"


def _disp_width(s: str) -> int:
    """等宽字体下的显示宽度：中文算 2 列。"""
    w = 0
    for ch in s:
        w += 2 if ord(ch) > 0x2E7F else 1
    return w


def _fit(s: str, limit: int = 26) -> str:
    """把过长的值截断，保证不会顶出窗口右边。"""
    s = str(s)
    if _disp_width(s) <= limit:
        return s
    out = ""
    w = 0
    for ch in s:
        cw = 2 if ord(ch) > 0x2E7F else 1
        if w + cw > limit - 1:
            break
        out += ch
        w += cw
    return out + "…"


def _flag(cc: str | None) -> str:
    if not cc or len(cc) != 2:
        return ""
    base = 0x1F1E6
    try:
        return chr(base + ord(cc[0].upper()) - 65) + chr(base + ord(cc[1].upper()) - 65)
    except Exception:
        return ""


class Hud:
    def __init__(self, sampler, store=None, alpha: float = 0.92,
                 detailed: bool = False, auto_hide: bool = True, activation=None):
        self.sampler = sampler
        self.store = store
        self.detailed = detailed
        self.auto_hide = auto_hide
        self.activation = activation

        self.dock: str | None = None
        self.collapsed = False
        self._hover = False
        self._dragging = False
        self._click_through = False
        self._menu_win: tk.Toplevel | None = None

        self._x = 0
        self._y = 0
        self._w = 400
        self._h = 150
        self._tab = None
        self._idle_since = None
        self._wake_until = time.monotonic() + 1.4
        self._bounds = monitor_bounds(0, 0)

        self.root = tk.Tk()
        self.root.title("na-hud")
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.attributes("-alpha", alpha)
        self.root.configure(bg=BG)
        configure_theme(self.root)

        self.font = _pick_font(self.root)
        self._build()
        self.root.update_idletasks()
        self._restore_pos()

        self._bind_events()
        self.root.after(120, self._poll)
        self.refresh()
        try:
            from .config import LOG_DIR
            with (LOG_DIR / "hud.log").open("a", encoding="utf-8") as f:
                f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  启动 "
                        f"{self._w}x{self._h} dock={self.dock} "
                        f"collapsed={self.collapsed} detailed={self.detailed}\n")
        except Exception:
            pass

    # ------------------------------------------------------------ 构建
    def _build(self):
        """一次性建好所有控件，切换视图只显示/隐藏，不销毁，避免绑定丢失。"""
        self.outer = tk.Frame(self.root, bg=BORDER)
        self.outer.pack(fill="both", expand=True)

        inner = tk.Frame(self.outer, bg=BG)
        inner.pack(fill="both", expand=True, padx=1, pady=1)

        # 左侧状态色条
        self.bar = tk.Frame(inner, bg=LEVEL_COLOR["ok"], width=3)
        self.bar.pack(side="left", fill="y")

        body = tk.Frame(inner, bg=BG)
        body.pack(side="left", fill="both", expand=True, padx=(12, 12), pady=(11, 10))
        self.body = body

        # ---- 表头：时间靠左、判定靠右，各占满整行，避免右侧被裁
        self.header = tk.Frame(body, bg=BG)
        self.header.pack(fill="x", pady=(0, 5))

        self.lbl_time = tk.Label(self.header, text="--:--:--", bg=BG, fg=FG,
                                 font=(self.font, FS_TIME, "bold"), anchor="w")
        self.lbl_time.pack(side="left")

        self.lbl_verdict = tk.Label(self.header, text="…", bg=BG, fg=LEVEL_COLOR["ok"],
                                    font=(self.font, FS_SMALL, "bold"), anchor="e")
        self.lbl_verdict.pack(side="right")

        self.sep1 = tk.Frame(body, bg=SEP, height=1)
        self.sep1.pack(fill="x", pady=(0, 5))

        self.grid = tk.Frame(body, bg=BG)
        self.grid.pack(fill="both", expand=True)
        for col, w in ((0, COL_KEY_W), (1, COL_VAL_W), (2, COL_GAP),
                       (3, COL_KEY_W), (4, COL_VAL_W)):
            self.grid.columnconfigure(col, minsize=w)

        # ---- 第 0 行：列标题
        self.lbl_h1 = tk.Label(self.grid, text="外部观测", bg=BG, fg=KEY,
                               font=(self.font, FS_SMALL, "bold"), anchor="w")
        self.lbl_h1.grid(row=0, column=0, columnspan=2, sticky="w")

        self.lbl_h2 = tk.Label(self.grid, text="内部观测", bg=BG, fg=KEY,
                               font=(self.font, FS_SMALL, "bold"), anchor="w")
        self.lbl_h2.grid(row=0, column=3, columnspan=2, sticky="w")

        # ---- 数据行（建满，按需显示）
        self.rows: list[dict] = []
        for i in range(MAX_ROWS):
            r = 1 + i
            ek = tk.Label(self.grid, text="", bg=BG, fg=DIM, font=(self.font, FS_SMALL), anchor="w")
            ek.grid(row=r, column=0, sticky="w", pady=1)
            ev = tk.Label(self.grid, text="", bg=BG, fg=FG, font=(self.font, FS_SMALL), anchor="w")
            ev.grid(row=r, column=1, sticky="w", pady=1)
            ik = tk.Label(self.grid, text="", bg=BG, fg=DIM, font=(self.font, FS_SMALL), anchor="w")
            ik.grid(row=r, column=3, sticky="w", pady=1)
            iv = tk.Label(self.grid, text="", bg=BG, fg=FG, font=(self.font, FS_SMALL), anchor="w")
            iv.grid(row=r, column=4, sticky="w", pady=1)
            self.rows.append({"ek": ek, "ev": ev, "ik": ik, "iv": iv, "shown": True})

        self.labels = [self.lbl_time, self.lbl_verdict, self.lbl_h1, self.lbl_h2]
        for rr in self.rows:
            self.labels += [rr["ek"], rr["ev"], rr["ik"], rr["iv"]]

        self.environment = EnvironmentPane(
            body, self._resize_environment, bg=BG, fg=FG, muted=KEY,
            font=("Segoe UI", FS_SMALL),
        )
        self._relayout()

    def _resize_environment(self):
        self._relayout()
        self._clamp()
        if not self.collapsed:
            self._apply(*self._expanded_xy())

    def _visible_rows(self) -> int:
        return 8 if self.detailed else 4

    def _relayout(self):
        """按当前视图显示/隐藏行，并重算窗口尺寸。"""
        n = self._visible_rows()
        for i, rr in enumerate(self.rows):
            show = i < n
            if show and not rr["shown"]:
                for k in ("ek", "ev", "ik", "iv"):
                    rr[k].grid()
                rr["shown"] = True
            elif not show and rr["shown"]:
                for k in ("ek", "ev", "ik", "iv"):
                    rr[k].grid_remove()
                rr["shown"] = False

        # 宽高都按实际内容实测：宽度不够会把右边那列裁掉（真实踩过）
        try:
            self.body.update_idletasks()
            self.grid.update_idletasks()
            req_w = self.grid.winfo_reqwidth()
            need = self.body.winfo_reqheight()
        except Exception:
            req_w = COL_KEY_W * 2 + COL_VAL_W * 2 + COL_GAP
            need = 26 + 9 + 17 + n * 24

        self._w = max(MIN_WIDTH, req_w + 30)
        self._h = max(120, need + 18)
        self._apply_size()

    # ------------------------------------------------------------ 窗口句柄
    def _hwnd(self):
        return window_handle(self.root)

    def _apply(self, x: int, y: int):
        self._x, self._y = int(x), int(y)
        hwnd = self._hwnd()
        if hwnd:
            try:
                ctypes.windll.user32.SetWindowPos(
                    wintypes.HWND(hwnd), 0, self._x, self._y, 0, 0,
                    SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE)
                return
            except Exception:
                pass
        if x >= 0 and y >= 0:
            self.root.geometry(f"+{int(x)}+{int(y)}")

    def _apply_size(self):
        self.root.geometry(f"{self._w}x{self._h}")
        self.root.update_idletasks()
        if not self.collapsed:
            round_window(self.root)

    def _expanded_xy(self):
        left, top, right, bottom = self._bounds
        x = {"left": left, "right": right - self._w}.get(self.dock, self._x)
        y = {"top": top, "bottom": bottom - self._h}.get(self.dock, self._y)
        return x, y

    def _restore_pos(self):
        from .config import load_state
        state = load_state()
        self.detailed = bool(state.get("hud_detailed", self.detailed))
        if self.auto_hide:
            self.auto_hide = bool(state.get("hud_auto_dock", True))
        self.dock = state.get("hud_dock")
        self._relayout()
        pos = state.get("hud_pos")
        if isinstance(pos, (list, tuple)) and len(pos) == 2:
            self._x, self._y = map(int, pos)
            self._bounds = monitor_bounds(self._x + self._w // 2, self._y + self._h // 2)
        else:
            left, top, right, bottom = self._bounds
            self._x, self._y = right - self._w - 24, top + 60
        self._clamp()
        self._apply(*self._expanded_xy())

    def _clamp(self):
        left, top, right, bottom = self._bounds
        self._x = max(left, min(self._x, right - self._w))
        self._y = max(top, min(self._y, bottom - self._h))

    def _detect_dock(self, x, y):
        left, top, right, bottom = self._bounds
        distances = {"left": abs(x - left), "right": abs(right - x - self._w),
                     "top": abs(y - top), "bottom": abs(bottom - y - self._h)}
        closest = min(distances, key=distances.get)
        return closest if distances[closest] <= DOCK_SNAP else None

    def _save_state(self):
        try:
            from .config import load_state, save_state
            st = load_state()
            st["hud_pos"] = [self._x, self._y]
            st["hud_dock"] = self.dock
            st["hud_detailed"] = self.detailed
            st["hud_auto_dock"] = self.auto_hide
            save_state(st)
        except Exception:
            pass

    def _expand(self):
        if not self.collapsed:
            return
        self.collapsed = False
        self._tab.destroy()
        self._tab = None
        self.root.deiconify()
        round_window(self.root)
        self._apply(*self._expanded_xy())
        self.root.lift()

    def _collapse(self):
        if not self.dock or self.collapsed or not self.auto_hide:
            return
        left, top, right, bottom = self._bounds
        vertical = self.dock in {"left", "right"}
        width, height = (TAB_THICKNESS, TAB_LENGTH) if vertical else (TAB_LENGTH, TAB_THICKNESS)
        x = min(max(self._x + (self._w - width) // 2, left), right - width)
        y = min(max(self._y + (self._h - height) // 2, top), bottom - height)
        x = {"left": left, "right": right - width}.get(self.dock, x)
        y = {"top": top, "bottom": bottom - height}.get(self.dock, y)
        tab = tk.Toplevel(self.root)
        tab.overrideredirect(True)
        tab.attributes("-topmost", True)
        tab.attributes("-alpha", 0.88)
        tab.configure(bg=ACCENT)
        tab.geometry(f"{width}x{height}")
        tab.update_idletasks()
        hwnd = window_handle(tab)
        ctypes.windll.user32.SetWindowPos(wintypes.HWND(hwnd), HWND_TOPMOST, x, y, 0, 0,
                                         SWP_NOSIZE | SWP_NOACTIVATE)
        round_window(tab, 6)
        tab.bind("<Button-1>", lambda _event: self._expand())
        self._tab = tab
        self.collapsed = True
        self.root.withdraw()

    def _hit_area(self):
        if self.collapsed:
            x, y = self._tab.winfo_rootx(), self._tab.winfo_rooty()
            width, height = self._tab.winfo_width(), self._tab.winfo_height()
        else:
            x, y, width, height = self._x, self._y, self._w, self._h
        m = HIT_MARGIN
        return x - m, y - m, width + 2 * m, height + 2 * m

    def _apply_click_through(self, on: bool):
        try:
            u = ctypes.windll.user32
            hwnd = self._hwnd()
            cur = u.GetWindowLongW(wintypes.HWND(hwnd), GWL_EXSTYLE)
            if on:
                u.SetWindowLongW(wintypes.HWND(hwnd), GWL_EXSTYLE, cur | WS_EX_TRANSPARENT | WS_EX_LAYERED)
            else:
                u.SetWindowLongW(wintypes.HWND(hwnd), GWL_EXSTYLE, (cur & ~WS_EX_TRANSPARENT) | WS_EX_LAYERED)
        except Exception:
            pass

    def _assert_topmost(self):
        """定期重申置顶 —— 单靠 Tk 的 -topmost 会被别的窗口抢走层级。"""
        try:
            hwnd = self._hwnd()
            if hwnd:
                ctypes.windll.user32.SetWindowPos(
                    wintypes.HWND(hwnd), HWND_TOPMOST, 0, 0, 0, 0,
                    SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
        except Exception:
            pass

    def _poll(self):
        try:
            now = time.monotonic()
            if self.activation:
                kernel, event = self.activation
                if kernel.WaitForSingleObject(event, 0) == 0:
                    self._expand()
                    self._wake_until = now + 1.6
                    self.root.lift()
            px, py = self.root.winfo_pointerxy()
            hx, hy, width, height = self._hit_area()
            inside = hx <= px <= hx + width and hy <= py <= hy + height
            if inside != self._hover:
                self._hover = inside
                if self._click_through and not self.collapsed:
                    self._apply_click_through(not inside)
            if inside and self.collapsed:
                self._expand()
            active = inside or self._dragging or self._menu_win is not None or self.environment.interaction_open()
            if active or self.collapsed or not self.auto_hide or not self.dock or now < self._wake_until:
                self._idle_since = None
            elif self._idle_since is None:
                self._idle_since = now
            elif now - self._idle_since >= COLLAPSE_DELAY:
                self._collapse()
            self._topmost_n = getattr(self, "_topmost_n", 0) + 1
            if not self.collapsed and self._topmost_n % TOPMOST_EVERY == 0:
                self._assert_topmost()
        finally:
            self.root.after(POLL_MS, self._poll)

    def _bind_events(self):
        state = {"x": 0, "y": 0, "ox": 0, "oy": 0}
        drag_widgets = [self.root, self.outer] + self.labels

        def press(e):
            if e.widget not in drag_widgets:
                return
            self._close_menu()
            self._dragging = True
            state.update({"x": e.x_root, "y": e.y_root, "ox": self._x, "oy": self._y})

        def move(e):
            if not self._dragging:
                return
            self._apply(state["ox"] + (e.x_root - state["x"]),
                        state["oy"] + (e.y_root - state["y"]))

        def release(e):
            if not self._dragging:
                return
            self._dragging = False
            self.collapsed = False
            self._bounds = monitor_bounds(e.x_root, e.y_root)
            d = self._detect_dock(self._x, self._y)
            self._clamp()
            self.dock = d
            if d:
                x, y = self._expanded_xy()
                self._apply(x, y)
                self._idle_since = None
            else:
                self._clamp()
                self._apply(self._x, self._y)
            self._save_state()

        def dbl(e):
            if e.widget not in drag_widgets:
                return
            self._toggle_detail()
            return "break"

        for w in drag_widgets:
            w.bind("<Button-1>", press)
            w.bind("<B1-Motion>", move)
            w.bind("<ButtonRelease-1>", release)
            w.bind("<Double-Button-1>", dbl)

        self.root.bind("<Button-3>", lambda e: self._popup(e.x_root, e.y_root))
        self.root.bind("<Escape>", lambda e: self._close_menu())

    def _toggle_detail(self):
        self.detailed = not self.detailed
        self._relayout()
        if self.dock:
            x, y = self._expanded_xy()
            self._apply(x, y)
        self._save_state()
        self.refresh()

    # ------------------------------------------------------------ 自绘菜单
    def _popup(self, x: int, y: int):
        self._close_menu()

        items = [
            ("打开 Clash Verge", self.environment.open_verge),
            None,
            ("切换 精简 / 详细", self._toggle_detail),
            ("关闭贴边收起" if self.auto_hide else "开启贴边收起", self._toggle_auto_hide),
            ("取消点击穿透" if self._click_through else "开启点击穿透", self._toggle_click_through),
            None,
            ("贴到屏幕右侧", lambda: self._snap("right")),
            ("取消贴边", self._undock),
            None,
            ("退出浮窗", self.close),
        ]

        top = tk.Toplevel(self.root)
        top.overrideredirect(True)
        top.attributes("-topmost", True)
        top.configure(bg=MENU_BORDER)
        top.attributes("-alpha", 0.96)
        self._menu_win = top

        inner = tk.Frame(top, bg=MENU_BG)
        inner.pack(fill="both", expand=True, padx=1, pady=1)

        for it in items:
            if it is None:
                tk.Frame(inner, bg=MENU_BORDER, height=1).pack(fill="x", pady=3)
                continue
            label, cmd = it
            row = tk.Label(inner, text=label, bg=MENU_BG, fg=FG,
                           font=(self.font, 9), anchor="w", padx=14, pady=5)
            row.pack(fill="x")

            def enter(e, w=row):
                w.configure(bg=MENU_HL)

            def leave(e, w=row):
                w.configure(bg=MENU_BG)

            def click(e, c=cmd):
                self._close_menu()
                c()
                return "break"

            row.bind("<Enter>", enter)
            row.bind("<Leave>", leave)
            row.bind("<Button-1>", click)
            # 菜单也要能拖动浮窗之外的东西？不需要；点空白关闭即可
            top.bind("<Button-1>", lambda e: self._close_menu(), add="+")

        top.update_idletasks()
        mw, mh = top.winfo_reqwidth(), top.winfo_reqheight()
        left, upper, right, lower = monitor_bounds(x, y)
        px = min(max(left, x), max(left, right - mw - 4))
        py = min(max(upper, y), max(upper, lower - mh - 4))
        ctypes.windll.user32.SetWindowPos(wintypes.HWND(window_handle(top)), HWND_TOPMOST,
                                         px, py, 0, 0, SWP_NOSIZE | SWP_NOACTIVATE)
        round_window(top, 12)
        try:
            top.grab_set()
        except Exception:
            pass

    def _close_menu(self):
        if self._menu_win is not None:
            try:
                self._menu_win.grab_release()
            except Exception:
                pass
            try:
                self._menu_win.destroy()
            except Exception:
                pass
            self._menu_win = None

    # ------------------------------------------------------------ 开关
    def _toggle_auto_hide(self):
        self.auto_hide = not self.auto_hide
        if not self.auto_hide and self.collapsed:
            self._expand()
        self._save_state()

    def _snap(self, side: str):
        self._expand()
        self.dock = side
        x, y = self._expanded_xy()
        self._apply(x, y)
        self._save_state()
        self._idle_since = None

    def _undock(self):
        self._expand()
        self.dock = None
        self._clamp()
        self._apply(self._x, self._y)
        self._save_state()

    def _toggle_click_through(self):
        self._click_through = not self._click_through
        # 开启立即生效；关闭时确保恢复可交互（悬停状态下本来就该可交互）
        self._apply_click_through(self._click_through and not self._hover)

    # ------------------------------------------------------------ 刷新
    def refresh(self):
        try:
            s = self.sampler.snapshot() if self.sampler else {}
            self._render(s)
        except Exception:
            pass
        self.root.after(700, self.refresh)

    def _ext_cells(self, s: dict) -> list[tuple[str, str]]:
        ext = s.get("ext") or {}
        cc = (ext.get("cc") or "").upper()
        ip = ext.get("ip")
        cells = [("出口", f"{_flag(cc)} {ip}".strip() if ip else ("探测中…" if not ext else "未取得"))]

        org = ext.get("asn") or ext.get("isp") or ""
        org = _short_isp(org)
        if self.detailed:
            cells.append(("归属", _ellipsis(org, 18) if org else "-"))

        dcc = (ext.get("dns_cc") or "").upper()
        d_isp = _short_isp(ext.get("dns_isp") or "")
        dip = ext.get("dns_ip")
        if dip:
            if cc and dcc == cc:
                cells.append(("DNS", f"{_flag(dcc)} 同出口地区".strip()))
            elif dcc:
                cells.append(("DNS", f"{_flag(dcc)} {_ellipsis(d_isp or dcc, 12)}".strip()))
            else:
                cells.append(("DNS", _ellipsis(dip, 18)))
        else:
            cells.append(("DNS", "探测中…" if not ext else "未取得"))

        if self.detailed and dip:
            cells.append(("DNS IP", _ellipsis(dip, 18)))

        wok = ext.get("web_ok")
        if wok == 1:
            cells.append(("Web", f"可达 {ext.get('web_ms')}ms"))
        elif wok == 0:
            cells.append(("Web", "不可达"))
        else:
            cells.append(("Web", "探测中…" if not ext else "待测"))

        v6 = (s.get("intl") or {}).get("ipv6_global")
        cells.append(("IPv6", "无全局地址" if not v6 else f"{v6} 个全局地址"))

        if self.detailed and ext.get("city"):
            cells.append(("城市", _ellipsis(ext.get("city"), 18)))
        return cells

    def _int_cells(self, s: dict) -> list[tuple[str, str]]:
        intl = s.get("intl") or {}
        cells: list[tuple[str, str]] = []

        if not intl.get("client_ok"):
            cells.append(("模式", "无客户端"))
        else:
            mode = (intl.get("mode") or "?").upper()
            cells.append(("模式", f"{mode}·{'TUN' if intl.get('tun') else 'SYS'}"))

        cells.append(("节点", _ellipsis(intl.get("node") or "-", 20)))

        d = intl.get("direct_conns") or 0
        p = intl.get("proxy_conns") or 0
        cells.append(("连接", f"{intl.get('conns') or 0} (直{d}/代{p})"))

        cells.append(("吞吐", f"▼{fmt_bps(intl.get('down_bps'))} ▲{fmt_bps(intl.get('up_bps'))}"))

        if self.detailed:
            jit = s.get("jitter")
            cells.append(("抖动", f"{jit} ms" if jit is not None else "-"))
            loss = s.get("loss") or 0.0
            cells.append(("丢包", f"{loss * 100:.1f}%"))
            cells.append(("规则", f"{intl.get('rules') or 0} / {intl.get('nodes') or 0} 节点"))
            cells.append(("网卡", f"TUN {intl.get('tun_count') or 0} · {_ellipsis(intl.get('route_if') or '-', 12)}"))
        return cells

    def _render(self, s: dict):
        v = s.get("verdict") or {}
        level = v.get("level", "ok")
        color = LEVEL_COLOR.get(level, LEVEL_COLOR["ok"])

        self.bar.configure(bg=color)
        self.lbl_time.configure(text=time.strftime("%H:%M:%S"))

        txt = f"{LEVEL_ICON.get(level, '')} {short_label(v.get('code'), level)}".strip()
        if level != "ok" and v.get("code"):
            txt += f" · {v['code']}"
        self.lbl_verdict.configure(text=txt, fg=color)

        ext = self._ext_cells(s)
        intl = self._int_cells(s)

        for i, rr in enumerate(self.rows[: self._visible_rows()]):
            e = ext[i] if i < len(ext) else ("", "")
            n = intl[i] if i < len(intl) else ("", "")
            rr["ek"].configure(text=e[0])
            rr["ev"].configure(text=_fit(e[1]), fg=FG if e[1] else DIM)
            rr["ik"].configure(text=n[0])
            rr["iv"].configure(text=_fit(n[1]), fg=FG if n[1] else DIM)

        # 关键项着色
        if (s.get("intl") or {}).get("client_ok") and (s.get("intl") or {}).get("tun") == 0:
            for rr in self.rows:
                if rr["ik"].cget("text") == "模式":
                    rr["iv"].configure(fg=LEVEL_COLOR["warn"])
        web_ok = (s.get("ext") or {}).get("web_ok")
        for rr in self.rows:
            if rr["ek"].cget("text") == "Web" and web_ok == 0:
                rr["iv"].configure(fg=LEVEL_COLOR["bad"])
            if rr["ek"].cget("text") == "IPv6" and "泄漏" in rr["ev"].cget("text"):
                rr["iv"].configure(fg=LEVEL_COLOR["leak"])

    # ------------------------------------------------------------ 生命周期
    def run(self):
        try:
            self.root.mainloop()
        except KeyboardInterrupt:
            self.close()

    def close(self):
        self._close_menu()
        self._save_state()
        try:
            self.root.destroy()
        except Exception:
            pass


_SHORT_ISP = {
    "akamai": "Akamai", "cloudflare": "Cloudflare", "google": "Google",
    "cogent": "Cogent", "amazon": "AWS", "hkt": "HKT", "pccw": "PCCW",
    "chinanet": "电信", "unicom": "联通", "mobile": "移动",
    "alibaba": "阿里", "tencent": "腾讯",
}


def _short_isp(s: str) -> str:
    if not s:
        return ""
    low = s.lower()
    for k, v in _SHORT_ISP.items():
        if k in low:
            return v
    return s.split(",")[0].split(" ")[0][:14]


def launch(sampler, store=None, alpha: float = 0.92, detailed: bool = False,
           auto_hide: bool = True, interval: float = 1.0):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateEventW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_wchar_p]
    kernel.CreateEventW.restype = ctypes.c_void_p
    kernel.SetEvent.argtypes = [ctypes.c_void_p]
    kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    event = kernel.CreateEventW(None, False, False, r"Local\ClashEnvironmentHud")
    if not event:
        raise ctypes.WinError(ctypes.get_last_error())
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        kernel.SetEvent(event)
        kernel.CloseHandle(event)
        return
    try:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
        sampler.start(interval=interval)
        hud = Hud(sampler, store=store, alpha=alpha, detailed=detailed, auto_hide=auto_hide,
                  activation=(kernel, event))
        hud.run()
    finally:
        kernel.CloseHandle(event)
