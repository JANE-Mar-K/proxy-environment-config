"""Clash Verge Rev 驱动。

通过 mihomo 的 REST API 读取状态与控制。这是 Windows 上目前最成熟的方式：
有常驻服务、TUN 免提权、开机自启。
"""
from __future__ import annotations

import json
from pathlib import Path

from .. import clashapi
from .base import ClientStatus, Driver

# 「默认出口」策略组的优先级（按名字特征匹配）
_PRIMARY_HINTS = ["漏网之鱼", "MATCH", "宝可梦", "节点选择", "PROXY", "代理选择", "选择", "AI"]


def _pick_primary(groups: list[dict]) -> tuple[str | None, str | None]:
    """从策略组里挑出最能代表当前出口的那一个。"""
    if not groups:
        return None, None
    for hint in _PRIMARY_HINTS:
        for g in groups:
            if hint.lower() in (g.get("name") or "").lower():
                return g.get("name"), g.get("now")
    selectors = [g for g in groups if (g.get("type") or "").lower() == "select"]
    if selectors:
        best = max(selectors, key=lambda g: g.get("count") or 0)
        return best.get("name"), best.get("now")
    g = groups[0]
    return g.get("name"), g.get("now")


class ClashVergeDriver(Driver):
    name = "clash-verge"
    label = "Clash Verge Rev"
    caps = {
        "api": True, "nodes_api": True, "hot_reload": True,
        "tun_api": True, "needs_admin": False, "config_dir": True,
    }

    def __init__(self, api: clashapi.ClashAPI, note: str = ""):
        self.api = api
        self.note = note
        self._groups_cache: list[dict] = []

    # ---------------------------------------------------------- 探测
    @classmethod
    def detect(cls) -> bool:
        from ..config import load_settings
        api, _ = clashapi.detect(load_settings())
        return api is not None

    @classmethod
    def create(cls) -> "ClashVergeDriver | None":
        from ..config import load_settings
        api, note = clashapi.detect(load_settings())
        if not api:
            return None
        return cls(api, note)

    # ---------------------------------------------------------- 状态
    def status(self) -> ClientStatus:
        st = ClientStatus(name=self.name, label=self.label)
        ok, ver = self.api.version()
        if not ok:
            st.error = str(ver)[:160]
            return st

        st.ok = True
        st.version = (ver or {}).get("version") if isinstance(ver, dict) else str(ver)

        ok, cfg = self.api.configs()
        if ok and isinstance(cfg, dict):
            st.mode = cfg.get("mode")
            tun = cfg.get("tun") or {}
            st.tun = bool(tun.get("enable"))

        ok, pr = self.api.proxies()
        if ok and isinstance(pr, dict):
            proxies = pr.get("proxies") or {}
            groups = []
            nodes = 0
            for name, p in proxies.items():
                if p.get("type") in ("Selector", "URLTest", "Fallback", "LoadBalance", "Relay"):
                    groups.append({"name": name, "type": p.get("type"),
                                   "now": p.get("now"), "count": len(p.get("all") or [])})
                else:
                    nodes += 1
            self._groups_cache = groups
            st.nodes = nodes
            # 主策略组：挑最能代表"默认出口"的那个
            st.group, st.node = _pick_primary(groups)
            self._last_node = st.node

        ok, ru = self.api.rules()
        if ok and isinstance(ru, dict):
            st.rules = len(ru.get("rules") or [])

        ok, cn = self.api._req("/connections", timeout=3.0)
        if ok and isinstance(cn, dict):
            conns = cn.get("connections") or []
            st.conns = len(conns)
            st.up_total = int(cn.get("uploadTotal") or 0)
            st.down_total = int(cn.get("downloadTotal") or 0)
            # 统计当前连接里有多少是直连的 —— 白名单重构后这个比例应该很小
            direct = 0
            for c in conns:
                chains = c.get("chains") or []
                if any(str(x).upper() == "DIRECT" for x in chains):
                    direct += 1
            st.direct_conns = direct
            st.proxy_conns = max(0, st.conns - direct)

        return st

    # ---------------------------------------------------------- 控制
    def list_groups(self) -> list[dict]:
        if not self._groups_cache:
            self.status()
        return self._groups_cache

    def select_node(self, group: str, node: str) -> tuple[bool, str]:
        ok, resp = self.api.select(group, node)
        return ok, "已切换" if ok else str(resp)[:160]

    def set_tun(self, enable: bool) -> tuple[bool, str]:
        """委托给 verge.set_tun —— 那里带「接口卡住就重启客户端」的兜底。"""
        from .. import verge
        return verge.set_tun(enable)

    def set_mode(self, mode: str) -> tuple[bool, str]:
        ok, resp = self.api.set_mode(mode)
        return ok, mode if ok else str(resp)[:160]

    def node_delay(self) -> int | None:
        """当前节点的真实往返延迟（走内核测，不受 TUN 本地应答影响）。"""
        name = getattr(self, "_last_node", None)
        if not name:
            self.status()
            name = getattr(self, "_last_node", None)
        if not name:
            return None
        return self.api.delay(name)

    def config_hash(self) -> str | None:
        import hashlib
        d = self.config_dir()
        if not d:
            return None
        p = d / "profiles.yaml"
        try:
            return hashlib.sha256(p.read_bytes()).hexdigest()[:16]
        except Exception:
            return None

    def config_dir(self) -> Path | None:
        from ..verge import find_app_dir
        return find_app_dir()
