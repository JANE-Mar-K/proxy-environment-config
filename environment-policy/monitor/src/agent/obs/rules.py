"""判定引擎：纯确定性规则，不用 LLM。

为什么不用 LLM：
  1. 判定条件是可枚举的，规则能 100% 复现，模型会漂移
  2. 巡检是高频的（每 30 秒），调 LLM 既慢又贵
  3. 出问题时能明确告诉你"命中了第几条规则"，而不是"模型觉得有问题"

LLM 只在用户主动问「帮我分析一下最近情况」时才上场，且拿到的是这里产出的结构化事实。
"""
from __future__ import annotations

from dataclasses import dataclass, field

LEVELS = {"leak": 3, "bad": 2, "warn": 1, "ok": 0, "info": 0}


@dataclass
class Verdict:
    level: str = "ok"
    code: str = "ok"
    msg: str = "正常"
    hits: list[dict] = field(default_factory=list)

    @property
    def severity(self) -> int:
        return LEVELS.get(self.level, 0)

    def to_dict(self) -> dict:
        return {"level": self.level, "code": self.code, "msg": self.msg, "hits": self.hits}


RULES_DOC = [
    ("R01", "出口国家不在白名单", "leak"),
    ("R02", "DNS 解析器归属不在白名单（疑似 DNS 泄漏）", "leak"),
    ("R03", "存在全局 IPv6 且未被 TUN 接管", "leak"),
    ("R04", "多个代理虚拟网卡并存", "bad"),
    ("R05", "外部探测连续失败（代理可能已失效）", "bad"),
    ("R06", "无 TUN 网卡但客户端声称已开启代理", "bad"),
    ("R07", "出口 IP 与基线不符（客户端未切换节点）", "warn"),
    ("R08", "两个探测源看到不同出口 IP", "warn"),
    ("R09", "物理网卡仍配置真实 DNS（潜在泄漏路径）", "warn"),
    ("R10", "IPv6 未禁用（路由器下发即会泄漏）", "warn"),
]

# 浮窗等窄界面用的中文短标签 —— 编号单独看不懂，必须带人话
RULES_SHORT = {
    "ok": "正常",
    "off": "代理已关闭",
    "R01": "出口国家异常",
    "R02": "疑似 DNS 泄漏",
    "R03": "IPv6 泄漏",
    "R04": "多个网卡冲突",
    "R05": "代理不可用",
    "R06": "未开启 TUN",
    "R07": "出口 IP 有变化",
    "R08": "探测出口不一致",
    "R09": "网卡 DNS 残留",
    "R10": "IPv6 未禁用",
}


def short_label(code: str | None, level: str = "ok") -> str:
    if level == "ok":
        return RULES_SHORT["ok"]
    return RULES_SHORT.get(code or "", "存在问题")


def judge(ext: dict | None, intl: dict | None, settings, state: dict | None = None) -> Verdict:
    """按规则表判定。返回最高等级 + 全部命中项。"""
    ext = ext or {}
    intl = intl or {}
    state = state or {}
    allowed = [c.upper() for c in ((settings.expect or {}).get("countries") or [])]
    hits: list[dict] = []

    # ---- 前提：代理没开就谈不上"泄漏" ----
    # 你在客户端里把代理关掉是合法操作，agent 只记录，不报警。
    proxy_active = bool(intl.get("client_ok")) and intl.get("tun") == 1
    if not proxy_active:
        if not intl.get("client_ok"):
            why = "代理客户端未运行"
        elif intl.get("tun") == 0:
            why = "代理已关闭（TUN 未接管）"
        else:
            why = "代理未接管流量"
        return Verdict(
            level="info", code="off",
            msg=f"{why}，当前为直连，不做泄漏判定",
            hits=[{"code": "OFF", "msg": why, "level": "info",
                   "fix": "需要代理时在客户端里打开 TUN 模式，或执行 na on"}],
        )

    def add(code: str, msg: str, level: str, fix: str = ""):
        hits.append({"code": code, "msg": msg, "level": level, "fix": fix})

    # ---- 外部视角规则 ----
    cc = (ext.get("cc") or "").upper()
    dcc = (ext.get("dns_cc") or "").upper()
    probe_ok = bool(ext.get("probe_ok"))

    if probe_ok and allowed and cc and cc not in allowed:
        add("R01", f"出口国家 {cc} 不在允许列表 {allowed}", "leak", "切回允许地区的节点")
    if probe_ok and allowed and dcc and dcc not in allowed:
        add("R02", f"DNS 解析器归属 {dcc} 不在允许列表，疑似 DNS 泄漏", "leak",
            "检查 mihomo 的 dns.nameserver 是否仍含国内 DNS")
    if intl.get("ipv6_global") and not intl.get("tun_count"):
        add("R03", f"存在 {intl['ipv6_global']} 个全局 IPv6 且 TUN 未接管", "leak",
            "禁用 IPv6 或让 TUN 接管 inet6")
    if not probe_ok and ext.get("probe_error"):
        add("R05", f"外部探测失败：{ext['probe_error']}", "bad", "检查代理内核是否存活")
    if ext.get("consistent") in (0, False):
        add("R08", "两个探测源看到不同出口 IP（分流可能把探测域名分到了不同节点）", "warn")

    baseline = state.get("baseline_ip")
    node_changed = bool(intl.get("_node_changed"))
    if (probe_ok and baseline and ext.get("ip") and ext["ip"] != baseline
            and not node_changed and not (settings.expect or {}).get("allow_ip_change")):
        add("R07", f"出口 IP 从基线 {baseline} 变为 {ext.get('ip')}", "warn",
            "若为主动切节点，执行 na baseline 更新")

    # ---- 内部观测规则 ----
    tun_count = intl.get("tun_count") or 0
    if tun_count > 1:
        add("R04", f"检测到 {tun_count} 块代理虚拟网卡，会争抢默认路由", "bad",
            "只保留一个客户端运行")
    if intl.get("client_ok") and intl.get("tun") == 0 and tun_count == 0:
        add("R06", "客户端在运行但没有 TUN 网卡（系统代理模式，UDP/WebRTC 会绕过）", "bad",
            "改用 TUN 模式")
    if intl.get("route_if") and intl.get("dns_servers"):
        if intl.get("ipv6_global") == 0 and not tun_count:
            add("R09", "物理网卡仍配置真实 DNS", "warn", "清空物理网卡 DNS")

    if intl.get("ipv6_global") == 0 and (settings.expect or {}).get("_ipv6_warn", True):
        pass  # 由 doctor 统一提示，避免 HUD 噪音

    level = "ok"
    for h in hits:
        if LEVELS.get(h["level"], 0) > LEVELS.get(level, 0):
            level = h["level"]

    if hits:
        top = sorted(hits, key=lambda x: -LEVELS.get(x["level"], 0))[0]
        return Verdict(level=level, code=top["code"], msg=top["msg"], hits=hits)
    return Verdict(level="ok", code="ok", msg="一切正常", hits=[])
