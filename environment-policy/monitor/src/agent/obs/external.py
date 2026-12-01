"""外部视角观测：从互联网看我们是谁。

这一层完全独立于客户端 —— 哪怕你把所有代理软件都卸了，它照样能工作。
也正因如此，它可信：客户端只会说"我很好"，而外部视角告诉你"外面实际看到什么"。

三层探测（都可降级）：
  1. 出口 IP 与归属（ip-api）
  2. 出口 IP 交叉验证（Cloudflare trace）
  3. DNS 解析器归属（edns.ip-api → 反查归属）
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import time

from .. import probe


class ExternalObserver:
    def __init__(self, settings):
        self.s = settings
        self.last_ts = 0.0
        self.last: dict = {}

    def collect(self, force: bool = False) -> dict:
        with ThreadPoolExecutor(max_workers=3) as pool:
            egress = pool.submit(probe.egress_ip, timeout=self.s.timeout)
            dns = pool.submit(probe.dns_resolver, timeout=self.s.timeout)
            web = pool.submit(self._web_check)
            e, d, w = egress.result(), dns.result(), web.result()

        row = {
            "ts": time.time(),
            "ip": e.get("ip"),
            "country": e.get("country"),
            "cc": (e.get("country_code") or None),
            "city": e.get("city"),
            "isp": e.get("isp"),
            "asn": e.get("asn"),
            "latency_ms": e.get("ms"),
            "probe_ok": 1 if e.get("ok") else 0,
            "probe_error": (e.get("error") or None),
            "dns_ip": d.get("resolver_ip"),
            "dns_country": d.get("country"),
            "dns_cc": (d.get("country_code") or None),
            "dns_isp": d.get("isp"),
            "consistent": 0 if e.get("inconsistent") else 1,
            "web_ok": 1 if w.get("ok") else 0,
            "web_ms": w.get("ms"),
            "web_status": w.get("status"),
        }
        self.last = row
        self.last_ts = row["ts"]
        return row

    def _web_check(self) -> dict:
        """Web 可达性：拉一个 204 空响应，验证「网页能不能真的打开」。"""
        try:
            r = probe.fetch("http://www.gstatic.com/generate_204",
                            timeout=max(5, min(12, self.s.timeout)))
            ok = bool(r.get("ok")) and r.get("status") in (200, 204)
            return {"ok": ok, "ms": r.get("ms"), "status": r.get("status")}
        except Exception as exc:
            return {"ok": False, "error": str(exc)[:80]}

    @property
    def age(self) -> float:
        return time.time() - self.last_ts if self.last_ts else 1e9
