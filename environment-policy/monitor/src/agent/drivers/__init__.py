"""驱动注册与自动选择。

上层通过 get_driver() 拿到一个 Driver，永远不知道背后是哪个客户端。
"""
from __future__ import annotations

import time

from .base import ClientStatus, Driver, NullDriver
from .clash_verge import ClashVergeDriver

# 注册表：新增客户端只需在这里加一行
DRIVERS = [ClashVergeDriver]

_cached: Driver | None = None
_cached_ts: float = 0.0
_NULL_RETRY = 8.0     # 「没有客户端」这个结论只信 8 秒，之后重新探测


def candidates() -> list[str]:
    return [d.name for d in DRIVERS]


def get_driver(name: str | None = None, force: bool = False) -> Driver:
    """按名字取驱动；不给名字则自动探测（结果缓存）。

    注意：探测失败（NullDriver）不做永久缓存 —— 客户端可能是刚启动/刚重启，
    一次探测失败不代表一直没有。否则 HUD 会一直显示 NO CLIENT。
    """
    global _cached, _cached_ts
    if name:
        for d in DRIVERS:
            if d.name == name:
                if d is ClashVergeDriver:
                    inst = ClashVergeDriver.create()
                    return inst or NullDriver()
                return d()
        return NullDriver()

    if _cached is not None and not force:
        if not isinstance(_cached, NullDriver):
            return _cached
        if (time.time() - _cached_ts) < _NULL_RETRY:
            return _cached

    for cls in DRIVERS:
        try:
            if cls is ClashVergeDriver:
                inst = ClashVergeDriver.create()
                if inst:
                    _cached, _cached_ts = inst, time.time()
                    return inst
            elif cls.detect():
                _cached, _cached_ts = cls(), time.time()
                return _cached
        except Exception:
            continue
    _cached, _cached_ts = NullDriver(), time.time()
    return _cached


def reset_cache():
    global _cached, _cached_ts
    _cached = None
    _cached_ts = 0.0


def probe_all() -> list[dict]:
    """列出所有驱动的可用性（用于 na drivers）。"""
    out = []
    for cls in DRIVERS:
        try:
            ok = bool(ClashVergeDriver.create()) if cls is ClashVergeDriver else cls.detect()
        except Exception:
            ok = False
        caps = cls.caps
        out.append({
            "name": cls.name,
            "label": cls.label,
            "available": ok,
            "caps": {k: v for k, v in caps.items()},
            "describe": cls.label + "（" + (", ".join(k for k, v in caps.items() if v) or "仅状态") + "）",
        })
    return out
