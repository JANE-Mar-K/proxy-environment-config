"""内部观测：从本机看自己。

分快慢两条车道，保证浮窗刷新不被拖慢：
  快车道（每个 tick）：走客户端 API —— 模式、TUN、节点、连接数、上下行速率
  慢车道（每 20s）：走系统采集 —— 网卡、DNS、默认路由、IPv6

慢车道要启动 PowerShell（2~3 秒），所以必须缓存；浮窗只读缓存值。
"""
from __future__ import annotations

import time

from .. import win


class InternalObserver:
    def __init__(self, settings, driver_getter):
        self.s = settings
        self.get_driver = driver_getter
        self._prev_totals: tuple[float, int, int] | None = None
        self._slow: dict = {}
        self._slow_ts = 0.0
        self._slow_ttl = 20.0

    # ---------------------------------------------------------- 快车道
    def fast(self) -> dict:
        drv = self.get_driver()
        st = drv.status()
        now = time.time()

        up_bps = down_bps = 0
        if st.ok and self._prev_totals:
            pts, pu, pd = self._prev_totals
            dt = max(0.2, now - pts)
            du = max(0, st.up_total - pu)
            dd = max(0, st.down_total - pd)
            up_bps = int(du / dt)
            down_bps = int(dd / dt)
        if st.ok:
            self._prev_totals = (now, st.up_total, st.down_total)

        return {
            "ts": now,
            "client": st.name,
            "client_ok": 1 if st.ok else 0,
            "mode": st.mode,
            "tun": None if st.tun is None else (1 if st.tun else 0),
            "group_name": st.group,
            "node": st.node,
            "nodes": st.nodes,
            "rules": st.rules,
            "conns": st.conns,
            "direct_conns": st.direct_conns,
            "proxy_conns": st.proxy_conns,
            "up_bps": up_bps,
            "down_bps": down_bps,
            "up_total": st.up_total,
            "down_total": st.down_total,
        }

    # ---------------------------------------------------------- 慢车道
    def slow(self, force: bool = False) -> dict:
        if not force and (time.time() - self._slow_ts) < self._slow_ttl and self._slow:
            return self._slow

        info = win.collect_system()
        tun = win.find_tun_adapters(info)

        tun_ids = {a.get("id") for a in tun}
        primary = None
        for a in info.get("adapters", []):
            if a.get("id") in tun_ids or not a.get("gateway"):
                continue
            if primary is None or a.get("speed", 0) > primary.get("speed", 0):
                primary = a

        dns_servers: list[str] = []
        for a in info.get("adapters", []):
            for d in win.normalize_dns(a.get("dns") or []):
                if ":" in d:          # 展示只看 IPv4，避免一长串 IPv6 噪音
                    continue
                if d not in dns_servers:
                    dns_servers.append(d)

        v6 = []
        for a in info.get("adapters", []):
            if a.get("id") in tun_ids:
                continue
            for ip in a.get("ipv6", []) or []:
                low = ip.lower()
                if not (low.startswith("fe80") or low.startswith("::1")):
                    v6.append(ip)

        self._slow = {
            "tun_adapters": ",".join(a.get("name") or "" for a in tun),
            "tun_count": len(tun),
            "route_if": (primary or {}).get("name"),
            "dns_servers": ",".join(dns_servers),
            "ipv6_global": len(v6),
            "ipv6_samples": v6[:3],
        }
        self._slow_ts = time.time()
        return self._slow

    # ---------------------------------------------------------- 合并
    def collect(self, force_slow: bool = False) -> dict:
        row = self.fast()
        row.update(self.slow(force=force_slow))
        row["tun_count"] = self._slow.get("tun_count", 0)
        return row

    @property
    def slow_age(self) -> float:
        return time.time() - self._slow_ts if self._slow_ts else 1e9
