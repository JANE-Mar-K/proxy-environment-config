"""客户端驱动接口。

上层（观测层、动作层、HUD）只认这个接口，不认任何厂商。
新增一个客户端 = 在 drivers/ 下加一个文件，其它代码一行不改。

能力声明（caps）让上层知道能做什么：
  api          有本地控制接口吗
  nodes_api    能通过接口切换节点吗
  hot_reload   能热重载配置吗
  tun_api      能通过接口开关 TUN 吗
  needs_admin  开 TUN 需要管理员权限吗
  config_dir   配置目录可写吗
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field


@dataclass
class ClientStatus:
    ok: bool = False
    name: str = ""
    label: str = ""
    mode: str | None = None
    tun: bool | None = None
    group: str | None = None
    node: str | None = None
    nodes: int = 0
    rules: int = 0
    conns: int = 0
    direct_conns: int = 0
    proxy_conns: int = 0
    up_total: int = 0
    down_total: int = 0
    version: str | None = None
    error: str | None = None
    extra: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        d = {k: v for k, v in self.__dict__.items() if k != "extra"}
        d.update(self.extra or {})
        return d


class Driver(ABC):
    name: str = "unknown"
    label: str = "未知客户端"
    caps: dict = {
        "api": False, "nodes_api": False, "hot_reload": False,
        "tun_api": False, "needs_admin": False, "config_dir": False,
    }

    # ---------------------------------------------------------- 探测
    @classmethod
    @abstractmethod
    def detect(cls) -> bool:
        """这台机器上是否存在这个客户端。"""

    # ---------------------------------------------------------- 状态
    @abstractmethod
    def status(self) -> ClientStatus:
        """读取客户端运行态。必须快（<200ms），会被 HUD 高频调用。"""

    # ---------------------------------------------------------- 控制（可选）
    def list_groups(self) -> list[dict]:
        return []

    def select_node(self, group: str, node: str) -> tuple[bool, str]:
        return False, "该客户端不支持切换节点"

    def set_tun(self, enable: bool) -> tuple[bool, str]:
        return False, "该客户端不支持接口开关 TUN"

    def config_hash(self) -> str | None:
        return None

    def config_dir(self):
        return None

    def describe(self) -> str:
        caps = [k for k, v in self.caps.items() if v]
        return f"{self.label}（{', '.join(caps) if caps else '仅状态'}）"


class NullDriver(Driver):
    """没有可用客户端时的占位驱动 —— 只观测，不控制。"""

    name = "none"
    label = "无客户端（仅观测）"
    caps = {"api": False, "nodes_api": False, "hot_reload": False,
            "tun_api": False, "needs_admin": False, "config_dir": False}

    @classmethod
    def detect(cls) -> bool:
        return True

    def status(self) -> ClientStatus:
        return ClientStatus(ok=False, name=self.name, label=self.label,
                            error="未检测到代理客户端")
