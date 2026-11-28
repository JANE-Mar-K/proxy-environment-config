"""观测层（Observability）。

设计原则：
  1. 不依赖 LLM —— 判定全部是确定性规则，能复现、能解释、零成本
  2. 双流分离 —— external（外部视角）与 internal（内部观测）各自独立存储
  3. 不依赖具体客户端 —— 内部观测通过 drivers 接口获取，换客户端只换驱动
"""
from .store import Store
from .rules import Verdict, judge

__all__ = ["Store", "Verdict", "judge"]
