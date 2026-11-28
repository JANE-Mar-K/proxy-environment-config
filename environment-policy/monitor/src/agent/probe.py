"""网络探测：出口 IP、国家/ASN、DNS 解析器归属、连通性延迟。

全部走标准库。多个数据源交叉验证，避免单一服务误判。
"""
from __future__ import annotations

import json
import socket
import ssl
import time
import urllib.error
import urllib.request
from typing import Any

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) network-agent/0.1"

_CTX = ssl.create_default_context()


def _opener(proxy: str | None):
    handlers = []
    if proxy:
        handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    else:
        handlers.append(urllib.request.ProxyHandler({}))  # 显式禁用，保证直连
    return urllib.request.build_opener(*handlers)


def fetch(url: str, timeout: int = 10, proxy: str | None = None,
          ua: str | None = None) -> dict[str, Any]:
    """GET 一个 URL，返回 {ok, status, body, ms, error, via}。"""
    t0 = time.perf_counter()
    req = urllib.request.Request(url, headers={"User-Agent": ua or UA, "Accept": "*/*"})
    try:
        with _opener(proxy).open(req, timeout=timeout) as resp:
            raw = resp.read(200_000)
            return {
                "ok": True,
                "status": resp.status,
                "body": raw.decode("utf-8", "replace"),
                "headers": {k.lower(): v for k, v in resp.headers.items()},
                "ms": round((time.perf_counter() - t0) * 1000),
                "via": "proxy" if proxy else "direct",
            }
    except Exception as exc:
        return {
            "ok": False,
            "error": f"{type(exc).__name__}: {exc}",
            "ms": round((time.perf_counter() - t0) * 1000),
            "via": "proxy" if proxy else "direct",
        }


def fetch_json(url: str, timeout: int = 10, proxy: str | None = None,
               ua: str | None = None) -> dict[str, Any]:
    r = fetch(url, timeout=timeout, proxy=proxy, ua=ua)
    if r.get("ok"):
        try:
            r["json"] = json.loads(r["body"])
        except Exception:
            r["ok"] = False
            r["error"] = "响应不是合法 JSON（可能被代理的欢迎页劫持）"
    return r


# ---------------------------------------------------------------- 出口 IP

def _from_ipapi(d: dict) -> dict:
    return {
        "ip": d.get("query"),
        "country": d.get("country"),
        "country_code": d.get("countryCode"),
        "city": d.get("city"),
        "isp": d.get("isp"),
        "org": d.get("org"),
        "asn": d.get("as"),
        "timezone": d.get("timezone"),
    }


def egress_ip(timeout: int = 12, proxy: str | None = None) -> dict[str, Any]:
    """探测当前出口 IP 与归属。优先 ip-api（信息全），用 cloudflare 交叉验证 IP。"""
    result: dict[str, Any] = {"ok": False, "sources": []}

    r1 = fetch_json(
        "http://ip-api.com/json/?fields=status,country,countryCode,city,isp,org,as,query,timezone",
        timeout=timeout, proxy=proxy,
    )
    ip1 = None
    if r1.get("ok") and isinstance(r1.get("json"), dict) and r1["json"].get("status") == "success":
        info = _from_ipapi(r1["json"])
        ip1 = info.get("ip")
        result.update(info)
        result["ok"] = True
        result["ms"] = r1.get("ms")
        result["via"] = r1.get("via")
        result["sources"].append({"name": "ip-api.com", "ip": ip1, "ok": True})

    # 交叉验证：Cloudflare trace 返回它看到的 IP、地区与机房
    r2 = fetch("https://www.cloudflare.com/cdn-cgi/trace", timeout=timeout, proxy=proxy)
    ip2 = None
    loc2 = None
    colo2 = None
    if r2.get("ok"):
        for ln in (r2.get("body") or "").splitlines():
            if ln.startswith("ip="):
                ip2 = ln[3:].strip()
            elif ln.startswith("loc="):
                loc2 = ln[4:].strip()
            elif ln.startswith("colo="):
                colo2 = ln[5:].strip()
    result["sources"].append({"name": "cloudflare.com", "ip": ip2, "ok": bool(ip2)})

    if ip2 and ip1 and ip2 != ip1:
        # 不同出口，多半是分流规则把两个探测域名分到了不同节点
        result["inconsistent"] = True
        result["inconsistent_detail"] = f"ip-api 看到 {ip1}，cloudflare 看到 {ip2}"

    if not result["ok"] and ip2:
        # ip-api 失败（常见于限频）时，用 Cloudflare 的 loc 字段兜底
        result.update({
            "ok": True, "ip": ip2,
            "country_code": loc2,
            "country": None,
            "colo": colo2,
            "country_source": "cloudflare:loc",
        })

    if not result["ok"]:
        result["error"] = r1.get("error") or r2.get("error") or "全部探测源失败"
    return result


# ---------------------------------------------------------------- DNS 泄漏

GEO_COUNTRY = {
    "china": ("China", "CN"), "hong kong": ("Hong Kong", "HK"), "taiwan": ("Taiwan", "TW"),
    "japan": ("Japan", "JP"), "singapore": ("Singapore", "SG"), "korea": ("Korea", "KR"),
    "united states": ("United States", "US"), "usa": ("United States", "US"),
    "germany": ("Germany", "DE"), "united kingdom": ("United Kingdom", "GB"),
    "netherlands": ("Netherlands", "NL"), "russia": ("Russia", "RU"),
    "canada": ("Canada", "CA"), "france": ("France", "FR"), "australia": ("Australia", "AU"),
}


def _geo_to_country(geo: str | None) -> tuple[str | None, str | None]:
    """把 edns 返回的 'China - Chinanet' 这类字符串拆成 (国家名, 两字母代码)。"""
    if not geo:
        return None, None
    head = geo.split("-")[0].strip().lower()
    hit = GEO_COUNTRY.get(head)
    if hit:
        return hit
    return geo.split("-")[0].strip() or None, None


def geolocate_ip(ip: str, timeout: int = 10, proxy: str | None = None) -> dict[str, Any]:
    """查一个 IP 的归属（用于确认 DNS 解析器位置）。"""
    r = fetch_json(
        f"http://ip-api.com/json/{ip}?fields=status,country,countryCode,city,isp,org,as",
        timeout=timeout, proxy=proxy,
    )
    if r.get("ok") and isinstance(r.get("json"), dict) and r["json"].get("status") == "success":
        j = r["json"]
        return {"ok": True, "country": j.get("country"), "country_code": j.get("countryCode"),
                "city": j.get("city"), "isp": j.get("isp"), "asn": j.get("as")}
    return {"ok": False, "error": r.get("error")}


def dns_resolver(timeout: int = 12, proxy: str | None = None) -> dict[str, Any]:
    """查询「解析器自己」的 IP 与归属。

    原理：请求 edns.ip-api.com，它返回的是它看到的上游 DNS 解析器地址，
    而不是本机地址 —— 这是判断 DNS 是否泄漏最直接的方法。
    该接口只给 'geo' 字符串（如 "China - Chinanet"），因此拿到 IP 后再反查一次归属。
    """
    out: dict[str, Any] = {"ok": False}
    for url in ("http://edns.ip-api.com/json", "https://edns.ip-api.com/json"):
        r = fetch_json(url, timeout=timeout, proxy=proxy)
        if not r.get("ok"):
            out.setdefault("errors", []).append(f"{url}: {r.get('error')}")
            continue
        j = r.get("json") or {}
        dns = j.get("dns") or {}
        ip = dns.get("ip")
        if not ip:
            out.setdefault("errors", []).append(f"{url}: 响应无 dns 字段")
            continue

        geo_name, geo_code = _geo_to_country(dns.get("geo"))
        out.update({
            "ok": True,
            "resolver_ip": ip,
            "geo": dns.get("geo"),
            "country": geo_name,
            "country_code": geo_code,
            "ms": r.get("ms"),
        })
        # 反查解析器 IP，拿到可靠的国家代码与运营商
        gl = geolocate_ip(ip, timeout=timeout, proxy=proxy)
        if gl.get("ok"):
            out["country"] = gl.get("country") or out.get("country")
            out["country_code"] = gl.get("country_code") or out.get("country_code")
            out["city"] = gl.get("city")
            out["isp"] = gl.get("isp")
            out["asn"] = gl.get("asn")
        return out
    out.setdefault("error", "DNS 解析器探测失败")
    return out


def fake_ip_active(domains: list[str] | None = None) -> dict[str, Any]:
    """判断本机 DNS 是否被 fake-ip 接管。

    方法：解析几个境外域名，看返回的是否落在 198.18.0.0/15（mihomo 默认 fake-ip 段）。
    这个判断完全本地完成，不产生任何网络请求。
    """
    domains = domains or ["www.google.com", "www.wikipedia.org", "api.openai.com"]
    hits, samples = 0, []
    for d in domains:
        try:
            infos = socket.getaddrinfo(d, 443, proto=socket.IPPROTO_TCP)
            ips = sorted({i[4][0] for i in infos})
            samples.append({"domain": d, "ips": ips})
            if any(ip.startswith("198.18.") or ip.startswith("198.19.") for ip in ips):
                hits += 1
        except Exception as exc:
            samples.append({"domain": d, "error": f"{type(exc).__name__}"})
    return {
        "ok": True,
        "fake_ip": hits > 0,
        "hits": hits,
        "total": len(domains),
        "samples": samples,
    }


# ---------------------------------------------------------------- 连通性

def tcp_probe(host: str, port: int = 443, timeout: float = 5.0) -> dict[str, Any]:
    t0 = time.perf_counter()
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return {"ok": True, "ms": round((time.perf_counter() - t0) * 1000), "target": f"{host}:{port}"}
    except Exception as exc:
        return {
            "ok": False,
            "error": f"{type(exc).__name__}: {exc}",
            "ms": round((time.perf_counter() - t0) * 1000),
            "target": f"{host}:{port}",
        }


def dns_latency(domain: str = "www.google.com", timeout: float = 5.0) -> dict[str, Any]:
    t0 = time.perf_counter()
    try:
        socket.setdefaulttimeout(timeout)
        socket.gethostbyname(domain)
        return {"ok": True, "ms": round((time.perf_counter() - t0) * 1000), "domain": domain}
    except Exception as exc:
        return {"ok": False, "error": type(exc).__name__, "domain": domain}


# ---------------------------------------------------------------- 组合

PROBE_TARGETS = [("1.1.1.1", 443), ("8.8.8.8", 443), ("1.1.1.1", 53)]


def full_probe(settings, proxy: str | None = None) -> dict[str, Any]:
    """一次完整采样，watch 循环也用这个。"""
    egress = egress_ip(timeout=settings.timeout, proxy=proxy)
    return {
        "ts": time.time(),
        "egress": egress,
        "dns_resolver": dns_resolver(timeout=settings.timeout, proxy=proxy),
        "tcp": [tcp_probe(h, p) for h, p in PROBE_TARGETS],
        "dns_latency": dns_latency(timeout=settings.timeout),
    }
