"""采集调度：把外部视角、内部观测、判定引擎串起来。

节奏设计（避免相互拖累）：
  内部快车道   1s   —— 走客户端 API，供浮窗刷新
  延迟探针     5s   —— 一次 TCP 握手，算延迟/抖动/丢包
  系统慢车道  20s   —— 启动 PowerShell 采集网卡/DNS/路由
  外部视角    60s   —— 联网探测出口与 DNS 归属（避免被接口限频）

对外只暴露一个 snapshot()，浮窗和 CLI 都读它。
"""
from __future__ import annotations

import threading
import time
from collections import deque

from .. import probe
from .external import ExternalObserver
from .internal import InternalObserver
from .rules import LEVELS, judge
from .store import Store

LAT_TARGET = ("1.1.1.1", 443)


class Sampler:
    def __init__(self, settings, driver_getter=None, store: Store | None = None,
                 ext_interval: float = 60.0, lat_interval: float = 5.0,
                 on_event=None):
        self.s = settings
        self.store = store or Store()
        self.ext_interval = ext_interval
        self.lat_interval = lat_interval
        self.on_event = on_event

        if driver_getter is None:
            from ..drivers import get_driver
            driver_getter = lambda: get_driver()
        self.get_driver = driver_getter

        self.ext = ExternalObserver(settings)
        self.intl = InternalObserver(settings, driver_getter)

        self._lat_ring: deque[int | None] = deque(maxlen=15)
        self._lat_ts = 0.0
        self._ext_ts = 0.0
        self._ext_last: dict = {}
        self._node_prev: str | None = None
        self._node_changed = False

        self._last_event: dict[str, float] = {}
        self._event_gap = 600.0

        # 入库节流：内存里 1 秒一采（浮窗要流畅），数据库每 N 秒一条就够历史分析用了
        gen = (settings.general or {}) if settings else {}
        self.db_interval = float(gen.get("db_interval", 5) or 5)
        self.keep_days = int(gen.get("history_days", 7) or 7)
        self._last_db_ts = 0.0
        self._last_prune = time.monotonic()
        self._last_verdict_key: tuple[str, str] | None = None

        # 启动时顺手清理过期数据，避免库无限增长
        try:
            self.store.prune(self.keep_days)
        except Exception:
            pass

        self.state: dict = {}
        self.lock = threading.Lock()
        self._stop = threading.Event()
        self._ext_now = threading.Event()
        self._thread: threading.Thread | None = None

        # 启动时先把上次的外部视角结果从库里捞出来，浮窗不用等第一次联网探测
        try:
            prev = self.store.latest_external()
            if prev:
                self._ext_last = prev
                self._ext_ts = float(prev.get("ts") or 0)
        except Exception:
            pass

    # ---------------------------------------------------------- 延迟探针
    def _measure_delay(self) -> int | None:
        """优先问内核要真实延迟；客户端不支持时才退回 TCP 握手（TUN 下不准）。"""
        drv = self.get_driver()
        fn = getattr(drv, "node_delay", None)
        if callable(fn):
            try:
                v = fn()
                if v:
                    return int(v)
            except Exception:
                pass
        r = probe.tcp_probe(LAT_TARGET[0], LAT_TARGET[1], timeout=3.0)
        return r.get("ms") if r.get("ok") else None

    def _lat_loop(self):
        """延迟测量单独一个线程，避免阻塞采样。"""
        while not self._stop.is_set():
            try:
                self._lat_ring.append(self._measure_delay())
                self._lat_ts = time.time()
            except Exception:
                self._lat_ring.append(None)
            self._stop.wait(max(2.0, self.lat_interval))

    def _ext_loop(self):
        """外部视角单独一个线程：联网探测慢，不能拖累 1 秒一次的采样。"""
        while not self._stop.is_set():
            self._ext_now.clear()
            started = time.monotonic()
            try:
                ext = self.ext.collect()
                try:
                    self.store.add_external(ext)
                finally:
                    self._ext_last = ext
                    self._ext_ts = ext["ts"]
            except Exception:
                pass
            if started - self._last_prune >= 86400:
                try:
                    self.store.prune(self.keep_days)
                except Exception:
                    pass
                self._last_prune = time.monotonic()
            if not self._stop.is_set():
                self._ext_now.wait(max(1.0, max(10.0, self.ext_interval) - (time.monotonic() - started)))

    def request_external(self):
        self._ext_now.set()

    def _lat_stats(self) -> dict:
        vals = [v for v in self._lat_ring if v is not None]
        total = len(self._lat_ring)
        loss = (1 - len(vals) / total) if total else 0.0
        if not vals:
            return {"latency": None, "jitter": None, "loss": loss}
        jit = 0.0
        if len(vals) > 1:
            jit = sum(abs(vals[i] - vals[i - 1]) for i in range(1, len(vals))) / (len(vals) - 1)
        return {"latency": round(vals[-1]), "jitter": round(jit, 1), "loss": loss}

    # ---------------------------------------------------------- 单次采集
    def tick(self, force_ext: bool = False, force_slow: bool = False) -> dict:
        now = time.time()

        # 延迟由独立线程维护；强制采样时若还没有样本就补一次
        if (force_ext or force_slow) and not self._lat_ring:
            try:
                self._lat_ring.append(self._measure_delay())
                self._lat_ts = time.time()
            except Exception:
                pass

        # 内部
        intl = self.intl.collect(force_slow=force_slow)

        # 节点变化检测（区分"主动切换"与"异常回落"）
        node_now = intl.get("node")
        if self._node_prev is not None and node_now != self._node_prev:
            self._node_changed = True
        self._node_prev = node_now
        intl["_node_changed"] = self._node_changed

        # 外部视角：默认读后台线程的缓存，绝不阻塞采样
        ext = self._ext_last or {}
        if force_ext:
            try:
                ext = self.ext.collect()
                self._ext_last = ext
                self._ext_ts = ext["ts"]
                self.store.add_external(ext)
            except Exception as exc:
                ext = dict(ext)
                ext["probe_error"] = f"{type(exc).__name__}: {exc}"
                ext["probe_ok"] = 0

        # 落库内部采样（节流，避免每秒一行把库撑爆）
        if force_ext or (now - self._last_db_ts) >= self.db_interval:
            try:
                self.store.add_internal(intl)
                self._last_db_ts = now
            except Exception:
                pass

        # 判定只记录「状态变化」，不再每秒写一条同样的结论
        from ..config import load_state
        v = judge(ext, intl, self.s, load_state())
        key = (v.level, v.code)
        if key != self._last_verdict_key:
            try:
                self.store.add_verdict(v.level, v.code, v.msg, str(v.hits)[:800])
            except Exception:
                pass
            self._last_verdict_key = key
            if v.hits:
                self._maybe_event(v)

        lat = self._lat_stats()
        snap = {
            "ts": now,
            "ext": ext,
            "intl": intl,
            "verdict": v.to_dict(),
            "latency": lat["latency"],
            "jitter": lat["jitter"],
            "loss": lat["loss"],
            "ext_age": now - self._ext_ts if self._ext_ts else None,
        }
        with self.lock:
            self.state = snap
        return snap

    # ---------------------------------------------------------- 事件去重
    def _maybe_event(self, v):
        now = time.time()
        last = self._last_event.get(v.code, 0)
        if now - last < self._event_gap:
            return
        self._last_event[v.code] = now
        try:
            self.store.add_event(v.level, v.code, v.msg)
        except Exception:
            pass
        if self.on_event:
            try:
                self.on_event(v.level, v.code, v.msg)
            except Exception:
                pass

    # ---------------------------------------------------------- 线程
    def _loop(self, interval: float):
        while not self._stop.is_set():
            t0 = time.time()
            try:
                self.tick()
            except Exception:
                pass
            dt = max(0.2, interval - (time.time() - t0))
            self._stop.wait(dt)

    def start(self, interval: float = 1.0) -> "Sampler":
        if self._thread and self._thread.is_alive():
            return self
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, args=(interval,), daemon=True)
        self._thread.start()
        threading.Thread(target=self._lat_loop, daemon=True).start()
        threading.Thread(target=self._ext_loop, daemon=True).start()
        return self

    def stop(self):
        self._stop.set()
        self._ext_now.set()

    def snapshot(self) -> dict:
        with self.lock:
            return dict(self.state)


# ---------------------------------------------------------------- 格式化

_UNITS = ["bps", "Kbps", "Mbps", "Gbps"]


def fmt_bps(bps: float | int | None) -> str:
    if bps is None:
        return "-"
    v = float(bps)
    i = 0
    while v >= 1000 and i < len(_UNITS) - 1:
        v /= 1000.0
        i += 1
    if i == 0:
        return f"{int(v)} bps"
    return f"{v:.1f} {_UNITS[i]}"
