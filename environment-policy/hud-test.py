"""Exercise the desktop appearance and Windows coordinates with a local mock backend."""
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "monitor" / "src"))
from agent import config

for name in ("hud_style", "hud_environment", "hud"):
    spec = spec_from_file_location("agent." + name, HERE / (name + ".py"))
    module = module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)

from agent.hud import Hud
from agent.hud_style import clamp_window, window_rect
from agent import hud_environment


def mock_request(action, body):
    if action == "/chat":
        assert body["prompt"] == "fixture"
        return {"answer": "A visible test reply."}
    if action == "/whitelist":
        return {"entries": [("DOMAIN", "fixture.invalid")]}
    return {"status": {"mode": "rule", "tun": True, "relay": True, "protected": True, "ready": True},
            "models": {"local": {"local": True, "model": "test-model", "ready": True}}, "default": "local"}


def tick(root, seconds):
    end = monotonic() + seconds
    while monotonic() < end:
        root.update()
        sleep(0.015)


def verify(hud):
    root = hud.root
    pane = hud.environment
    tick(root, 0.25)
    assert pane.chat.winfo_viewable()
    pane.prompt.insert(0, "fixture")
    pane.send()
    tick(root, 0.25)
    assert pane.answer.get("1.0", "end-1c") == "A visible test reply."
    assert pane.answer.winfo_height() == pane.answer.winfo_reqheight()
    assert pane.answer.dlineinfo("1.0")

    hud._toggle_detail()
    root.update()
    assert not pane.chat.winfo_viewable() and not pane.actions.winfo_viewable()
    hud._toggle_detail()
    root.update()
    assert pane.answer.dlineinfo("1.0") and pane.answer.get("1.0", "end-1c") == "A visible test reply."

    left, top, right, bottom = hud._bounds
    hud._apply(left + 150, top + 120)
    hud._popup(left + 165, top + 137)
    menu = hud._menu_win
    root.update()
    placed = clamp_window(left + 165, top + 137, menu.winfo_width(), menu.winfo_height(), hud._bounds)
    assert window_rect(menu)[:2] == placed, window_rect(menu)
    hud._close_menu()

    for open_dialog, attr in ((pane.open_model_settings, "settings_window"),
                              (pane.open_whitelist, "whitelist_window")):
        open_dialog()
        tick(root, 0.2)
        dialog = getattr(pane, attr)
        assert dialog.winfo_viewable() and dialog.overrideredirect()
        dx, dy, _, _ = window_rect(dialog)
        assert (dx, dy) != (left, top)
        dialog.destroy()

    target = hud.header
    assert hud.dock is None
    target.event_generate("<ButtonPress-1>", x=16, y=10, rootx=left + 166, rooty=top + 130)
    target.event_generate("<B1-Motion>", x=16, y=10, rootx=right - max(hud._w - 110, 16), rooty=top + 130)
    target.event_generate("<ButtonRelease-1>", x=16, y=10,
                          rootx=right - max(hud._w - 110, 16), rooty=top + 130)
    assert hud.dock == "right" and hud._x == right - hud._w, (hud.dock, hud._x)

    root.winfo_pointerxy = lambda: (left + 8, bottom - 8)
    hud._wake_until = 0
    tick(root, 1.1)
    assert hud.collapsed
    tx, ty, tr, tb = window_rect(hud._tab)
    assert tr == right and ty > top and tb <= bottom, (tx, ty, tr, tb)
    root.winfo_pointerxy = lambda: ((tx + tr) // 2, (ty + tb) // 2)
    tick(root, 0.3)
    assert not hud.collapsed and pane.answer.dlineinfo("1.0")


if __name__ == "__main__":
    hud_environment._request = mock_request
    with TemporaryDirectory() as folder:
        config.LOG_DIR = Path(folder)
        config.STATE_FILE = Path(folder) / "state.json"
        hud = Hud(None, detailed=True)
        try:
            verify(hud)
        finally:
            hud.close()
    print("Rendered reply, view modes, menu placement, frameless dialogs, drag, and edge-tab recovery verified.")
