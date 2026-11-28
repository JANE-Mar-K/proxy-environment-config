"""Compact controls for the local Verge environment."""
from __future__ import annotations

from functools import lru_cache
import http.client
import os
from pathlib import Path
import queue
import sys
import threading
import tkinter as tk
from tkinter import ttk

from .hud_style import ACCENT, BG, BORDER, MUTED, SURFACE, Card, Pill, dialog

MODES = {"rule": "规则", "global": "全局", "direct": "直连"}
NEW_AGGREGATE = "aggregate/new"


@lru_cache(maxsize=1)
def _backend():
    home = Path(os.environ["LOCALAPPDATA"]) / "ClashEnvironment"
    if not (home / "desktop_backend.py").is_file():
        raise ValueError("本机环境组件尚未安装。")
    if str(home) not in sys.path:
        sys.path.append(str(home))
    import desktop_backend
    import desktop_models
    return desktop_backend, desktop_models


def _request(action, body):
    backend, models = _backend()
    if action == "/status":
        choices, default = models.model_options()
        return {"status": backend.snapshot(), "models": choices, "default": default}
    if action == "/chat":
        return backend.chat(body)
    if action == "/settings":
        selected = models.save_model(**body)
        return {"message": "已保存模型设置。", "selected": selected}
    if action == "/whitelist":
        return backend.whitelist()
    if action == "/whitelist/save":
        return backend.save_whitelist(**body)
    return {
        "/egress": backend.egress, "/repair": backend.repair_relay, "/open": backend.open_verge,
    }[action]()


class EnvironmentPane:
    def __init__(self, parent, monitor, *, bg, fg, muted, font):
        self.monitor = monitor
        self.detailed = None
        self.pending = set()
        self.queue = queue.SimpleQueue()
        self.models = {}
        self.options = {}
        self.default = None
        self.preferred = None
        self.settings_window = None
        self.whitelist_window = None
        self.frame = tk.Frame(parent, bg=bg)
        self.frame.pack(fill="x", before=monitor, pady=(0, 8))

        status = tk.Frame(self.frame, bg=bg, highlightbackground=BORDER, highlightthickness=1)
        status.pack(fill="x")
        self.summary = tk.Label(status, text="环境状态读取中…", bg=bg, fg=muted, font=font, anchor="w")
        self.summary.pack(fill="x", padx=8, pady=(5, 4))
        self.status_detail = tk.Frame(status, bg=bg)
        self.detail_status = tk.Label(self.status_detail, bg=bg, fg=muted, font=font,
                                      anchor="w", justify="left")
        self.detail_status.pack(fill="x")
        self.message = tk.Label(self.status_detail, bg=bg, fg=fg, font=font, anchor="w",
                                 justify="left", wraplength=460, height=2, text=" ")
        self.message.pack(fill="x", pady=(2, 0))
        self.actions = actions = tk.Frame(self.frame, bg=bg)
        for index, (title, command) in enumerate((
            ("直连白名单", self.open_whitelist),
            ("模型设置", self.open_model_settings),
            ("检测出口", lambda: self._run("/egress", {})),
            ("检查 Chrome 转发", lambda: self._run("/repair", {})),
            ("刷新状态", self.refresh),
            ("打开 Verge", lambda: self._run("/open", {})),
        )):
            actions.columnconfigure(index % 3, weight=1)
            Pill(actions, title, command, font=font).grid(
                row=index // 3, column=index % 3, sticky="ew", padx=(0, 5), pady=(0, 5),
            )

        self.chat = tk.Frame(parent, bg=bg)
        ask = tk.Frame(self.chat, bg=bg)
        ask.pack(fill="x")
        self.model = ttk.Combobox(ask, state="readonly", width=18, font=font)
        self.model.pack(side="left")
        self.model.bind("<<ComboboxSelected>>", lambda _event: setattr(self, "preferred", self.models.get(self.model.get())))
        self.prompt = ttk.Entry(ask, font=font)
        self.prompt.pack(side="left", padx=4, fill="x", expand=True)
        self.prompt.bind("<Return>", lambda _event: self.send())
        self.ask = Pill(ask, "提问", self.send, state="disabled", primary=True, font=font)
        self.ask.pack(side="right")
        answer_card = Card(self.chat)
        answer_card.pack(fill="x", pady=(6, 0))
        answer_row = answer_card.content
        scroll = ttk.Scrollbar(answer_row)
        self.answer = tk.Text(answer_row, height=5, width=1, wrap="word", font=font,
                              bg=SURFACE, fg=fg, relief="flat", borderwidth=0, padx=9, pady=7,
                              selectbackground=BORDER, highlightthickness=0,
                              state="disabled", yscrollcommand=scroll.set)
        scroll.config(command=self.answer.yview)
        scroll.pack(side="right", fill="y")
        self.answer.pack(side="left", fill="both", expand=True)
        answer_card.fit(self.answer.winfo_reqheight())
        self._show_answer("Agent 的回答会显示在这里。")

        self.frame.after(1, self.refresh)
        self.frame.after(100, self._drain)
        self.frame.after(5000, self._tick)

    def set_detailed(self, value):
        if self.detailed == value:
            return
        self.detailed = value
        if value:
            self.status_detail.pack(fill="x", padx=8, pady=(0, 6))
            self.actions.pack(fill="x", pady=(6, 0))
            self.chat.pack(fill="x", after=self.monitor, pady=(8, 0))
        else:
            self.status_detail.pack_forget()
            self.actions.pack_forget()
            self.chat.pack_forget()

    def refresh(self):
        self._run("/status")

    def open_verge(self):
        self._run("/open", {})

    def _tick(self):
        self.refresh()
        self.frame.after(5000, self._tick)

    def send(self):
        prompt = self.prompt.get().strip()
        model = self.models.get(self.model.get())
        if prompt and model and "/chat" not in self.pending:
            self._show_answer("模型正在响应…")
            self.ask.configure(state="disabled")
            self._run("/chat", {"model": model, "prompt": prompt})

    def _run(self, path, body=None):
        if path in self.pending:
            return
        self.pending.add(path)

        def worker():
            try:
                result = _request(path, body)
            except (OSError, ValueError, TypeError, ImportError, KeyError, http.client.HTTPException) as error:
                message = str(error) if isinstance(error, ValueError) else "本机环境组件暂时不可用。"
                result = {"error": message}
            self.queue.put((path, result))

        threading.Thread(target=worker, daemon=True).start()

    def _show_answer(self, value):
        self.answer.configure(state="normal")
        self.answer.delete("1.0", "end")
        self.answer.insert("1.0", value)
        self.answer.yview_moveto(0)
        self.answer.configure(state="disabled")

    def _drain(self):
        while not self.queue.empty():
            path, data = self.queue.get_nowait()
            self.pending.discard(path)
            if path == "/status":
                self._show_status(data)
            elif path == "/chat":
                self._show_answer(data.get("answer") or data.get("error", "模型没有返回回答。"))
            elif path == "/settings":
                if getattr(self, "settings_window", None) and self.settings_window.winfo_exists():
                    if data.get("error"):
                        self.settings_message.set(data["error"])
                        self.settings_save.configure(state="normal")
                    else:
                        self.settings_window.destroy()
                if data.get("selected"):
                    self.preferred = data["selected"]
                    self.message.configure(text=data["message"])
                    self.refresh()
            elif path in {"/whitelist", "/whitelist/save"}:
                if self.whitelist_window is not None and self.whitelist_window.winfo_exists():
                    self._whitelist_result(path, data)
                if path == "/whitelist/save" and not data.get("error"):
                    self.message.configure(text=data["message"])
                    self.refresh()
            else:
                value = data.get("error") or data.get("message")
                if data.get("ip"):
                    value = f"Chrome 路径出口 {data['ip']} · {data.get('location', '?')}"
                self.message.configure(text=value or "操作完成。")
                if path == "/repair":
                    self.refresh()
            self.ask.configure(state="normal" if self.models and "/chat" not in self.pending else "disabled")
        self.frame.after(100, self._drain)

    def _show_status(self, data):
        s = data.get("status", {})
        if not s:
            self.summary.configure(text="环境组件未就绪")
            self.detail_status.configure(text=data.get("error", "暂无状态"))
            self.models = {}
            self.model.configure(values=[])
            self.model.set("")
            return
        mode = MODES.get(s.get("mode"), "未知")
        tun = "开启" if s.get("tun") else "未确认"
        rules = "已加载" if s.get("ready") else "待激活"
        relay = "就绪" if s.get("relay") and s.get("protected") else "未就绪"
        managed = "已写入" if s.get("chrome_policy") else "未安装"
        self.summary.configure(text=f"{mode} · TUN {tun} · Chrome 转发{relay}")
        self.detail_status.configure(text=f"白名单 {rules}   Chrome 代理策略 {managed}")
        self.options = data.get("models", {})
        self.default = data.get("default")
        self.models = {
            self._model_label(name, model): name
            for name, model in self.options.items() if model.get("ready")
        }
        self.model.configure(values=list(self.models))
        choice = self.preferred or self.default
        self.model.set(next(
            (label for label, name in self.models.items() if name == choice),
            next(iter(self.models), ""),
        ))

    @staticmethod
    def _model_label(name, entry):
        if entry["local"]:
            return f"{entry['model']} · 本地"
        if entry.get("aggregate"):
            return f"{entry['model']} · {entry['base'].removeprefix('https://')}"
        provider = {
            "ds-chat": "DeepSeek", "ds-r1": "DeepSeek 推理", "qwen-plus": "通义千问",
            "glm-4": "智谱", "kimi": "Kimi",
        }.get(name, name)
        return f"{provider} · 云端"

    def open_model_settings(self):
        if self.settings_window is not None and self.settings_window.winfo_exists():
            self.settings_window.lift()
            return
        window, form = dialog(self.frame, "Agent 模型设置")
        self.settings_window = window
        options = dict(self.options)
        options[NEW_AGGREGATE] = {"local": False, "aggregate": True, "model": "", "base": ""}
        labels = {"新增聚合 API": NEW_AGGREGATE}
        labels.update({
            self._model_label(name, entry) + (" · 待配置" if not entry["ready"] else ""): name
            for name, entry in self.options.items()
        })
        pick = ttk.Combobox(form, values=list(labels), state="readonly", width=38)
        base_url = ttk.Entry(form, width=40)
        model_id = ttk.Entry(form, width=40)
        api_key = ttk.Entry(form, width=40, show="●")
        default = tk.BooleanVar(window)
        clear_key = tk.BooleanVar(window)
        for label, widget in (("模型", pick), ("HTTPS API 地址", base_url), ("模型 ID", model_id), ("API Key", api_key)):
            ttk.Label(form, text=label, style="Form.TLabel").pack(anchor="w", pady=(3, 3))
            widget.pack(fill="x", pady=(0, 6))
        clear = ttk.Checkbutton(form, text="移除浮窗保存的 API Key", variable=clear_key)
        clear.pack(anchor="w", pady=(6, 0))
        ttk.Checkbutton(form, text="设为浮窗默认模型", variable=default).pack(anchor="w")
        self.settings_message = tk.StringVar(window)
        ttk.Label(form, textvariable=self.settings_message, wraplength=330).pack(anchor="w", pady=7)

        def update(_event=None):
            name = labels[pick.get()]
            entry = options[name]
            local = entry["local"]
            for field, value, editable in (
                (base_url, entry.get("base", ""), entry.get("aggregate")),
                (model_id, entry["model"], not local),
                (api_key, "", not local),
            ):
                field.configure(state="normal")
                field.delete(0, "end")
                field.insert(0, value)
                if not editable:
                    field.configure(state="readonly")
            clear.configure(state="disabled" if local or name == NEW_AGGREGATE else "normal")
            clear_key.set(False)
            default.set(name == self.default)
            self.settings_message.set(
                "本地模型由 Ollama 提供。" if local else
                "Key 由 Windows 加密保存。同一 API 地址可共用，留空沿用已有 Key。"
            )

        def save():
            self.settings_save.configure(state="disabled")
            self._run("/settings", {
                "name": labels[pick.get()], "model_id": model_id.get().strip(),
                "key": api_key.get().strip(), "make_default": default.get(), "clear_key": clear_key.get(),
                "base_url": base_url.get().strip(),
            })

        self.settings_save = Pill(form, "保存并选择", save, primary=True)
        self.settings_save.pack(side="right")
        Pill(form, "取消", window.destroy).pack(side="right", padx=6)
        selected = self.models.get(self.model.get()) or self.default
        pick.set(next((label for label, name in labels.items() if name == selected), next(iter(labels))))
        pick.bind("<<ComboboxSelected>>", update)
        update()

    def interaction_open(self):
        return any(window is not None and window.winfo_exists()
                   for window in (self.settings_window, self.whitelist_window))

    def open_whitelist(self):
        if self.whitelist_window is not None and self.whitelist_window.winfo_exists():
            self.whitelist_window.lift()
            return
        window, form = dialog(self.frame, "本机直连白名单")
        self.whitelist_window = window
        ttk.Label(form, text="本机所有订阅共用，仅在规则模式放行。",
                  foreground=MUTED).pack(anchor="w", pady=(0, 12))
        kinds = {"完整域名": "DOMAIN", "域名后缀": "DOMAIN-SUFFIX", "单个 IP": "IP"}
        names = {value: key for key, value in kinds.items()}
        names.update({"IP-CIDR": "单个 IP", "IP-CIDR6": "单个 IP"})
        self._rows = []
        self._base_rows = []
        line = tk.Frame(form, bg=BG)
        line.pack(fill="x", pady=(0, 8))
        kind = ttk.Combobox(line, values=list(kinds), width=11, state="readonly")
        kind.current(0)
        kind.pack(side="left")
        target = ttk.Entry(line, width=29)
        target.pack(side="left", fill="x", expand=True, padx=7)
        body = tk.Frame(form, bg=BG)
        body.pack(fill="both", expand=True)
        tree = ttk.Treeview(body, columns=("kind", "target"), show="headings", selectmode="browse", height=9)
        tree.heading("kind", text="类型")
        tree.heading("target", text="地址")
        tree.column("kind", width=100, stretch=False)
        tree.column("target", width=340)
        scroll = ttk.Scrollbar(body, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        footer = tk.Frame(form, bg=BG)
        footer.pack(fill="x", pady=(10, 0))
        status = tk.StringVar(window, "正在读取白名单…")
        ttk.Label(form, textvariable=status, wraplength=500, foreground=ACCENT).pack(anchor="w", pady=(8, 0))

        def redraw(select=None):
            tree.delete(*tree.get_children())
            for index, (code, value) in enumerate(self._rows):
                display = value.split("/", 1)[0] if code.startswith("IP-") else value
                tree.insert("", "end", iid=str(index), values=(names[code], display))
            if select is not None:
                tree.selection_set(str(select))
                tree.see(str(select))

        def edit(update=False):
            chosen = tree.selection()
            if update and not chosen:
                status.set("请先选中一条规则。")
                return
            try:
                backend, _ = _backend()
                entry = backend.global_whitelist.normalize(kinds[kind.get()], target.get())
            except (KeyError, ValueError) as error:
                status.set(str(error))
                return
            index = int(chosen[0]) if update else len(self._rows)
            if entry in self._rows and self._rows.index(entry) != index:
                status.set("这条规则已经在列表里。")
                return
            self._rows[index:index + int(update)] = [entry]
            redraw(index)
            status.set("待保存")

        def select_row(_event=None):
            selection = tree.selection()
            if selection:
                code, value = self._rows[int(selection[0])]
                kind.set(names[code])
                target.delete(0, "end")
                target.insert(0, value.split("/", 1)[0] if code.startswith("IP-") else value)

        def remove():
            selection = tree.selection()
            if selection:
                self._rows.pop(int(selection[0]))
                redraw()
                status.set("待保存")

        def save():
            disabled(True)
            status.set("正在应用…")
            self._run("/whitelist/save", {"entries": self._rows.copy(), "base": self._base_rows})

        add = Pill(line, "添加", edit)
        add.pack(side="left")
        change = Pill(footer, "更新所选", lambda: edit(True))
        change.pack(side="left", padx=(0, 6))
        delete = Pill(footer, "移除所选", remove)
        delete.pack(side="left")
        apply = Pill(footer, "保存并应用", save, primary=True)
        apply.pack(side="right")

        def disabled(value):
            for button in (add, change, delete, apply):
                button.configure(state="disabled" if value else "normal")

        def received(path, data):
            error = data.get("error")
            status.set(error or data.get("message") or " ")
            if not error:
                self._base_rows = [tuple(row) for row in data["entries"]]
                self._rows = self._base_rows.copy()
                redraw()
            disabled(bool(error and path == "/whitelist"))

        self._whitelist_result = received
        tree.bind("<<TreeviewSelect>>", select_row)
        disabled(True)
        self._run("/whitelist")
