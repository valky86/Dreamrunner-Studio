"""director_plus — 第三个导演实现。

只做一件事：把 brief + 素材，经「片段台账 × 手法反推 × 配额裁决」写成
可执行的 shots / prompts，再交给现有 ProductionStore / ComfyUI / ScoringEngine。

不修改 backend 下任何既有模块；不新增 production schema 字段。

注意：本包的顶层符号采用**惰性导出**（PEP 562 ``__getattr__``）。这样
``backend.director_plus.energy`` 可以独立导入，不必先把 modelscope 客户端、
研究/手法/编排等与 energy 无关的模块全部加载进来。属性访问语义与 eager
``from .x import y`` 完全一致，只是推迟到第一次访问时发生。
"""
from __future__ import annotations

import importlib
from typing import Any

_LAZY: dict[str, str] = {
    "Intent": ".intent",
    "Constraint": ".intent",
    "extract_intent": ".intent",
    "Quota": ".quota",
    "decide_quota": ".quota",
    "Entry": ".research",
    "Ledger": ".research",
    "build_ledger": ".research",
    "Technique": ".craft",
    "infer_techniques": ".craft",
    "compose_shots": ".compose",
    "DirectorPlus": ".director",
}

__all__ = [
    "Intent", "Constraint", "extract_intent",
    "Quota", "decide_quota",
    "Entry", "Ledger", "build_ledger",
    "Technique", "infer_techniques",
    "compose_shots",
    "DirectorPlus",
]


def __getattr__(name: str) -> Any:
    module_name = _LAZY.get(name)
    if module_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module = importlib.import_module(module_name, __name__)
    value = getattr(module, name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))
