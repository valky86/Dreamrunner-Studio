"""配置骨架。

所有数值都是**未校准的工程起点**：它们只用于相对比较，不是行业标准，
也不是艺术规则。生产默认 mode=off；启用 active 需要显式请求或发布指令。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from .costs import CostModel, CostWeights, DurationPreference, TransitionPolicy
from .candidates import CandidateBudget
from .solver import SolveConfig

DEFAULT_MODE = "off"


@dataclass
class EnergyProfile:
    id: str
    description: str
    weights: CostWeights
    duration_preference: tuple[int, int, int] | None   # lower_s, upper_s, scale_s
    transition_beta: dict[str, float]
    calibration: str = "uncalibrated"
    notes: tuple[str, ...] = ()

    def cost_model(self, duration_ticks: Mapping[str, int] | None = None) -> CostModel:
        duration: dict[str, DurationPreference] = {}
        if self.duration_preference:
            lower_s, upper_s, scale_s = self.duration_preference
            for unit_id, ticks in (duration_ticks or {}).items():
                duration[unit_id] = DurationPreference(int(lower_s * 1000), int(upper_s * 1000),
                                                       int(scale_s * 1000), 1.0)
        return CostModel(weights=self.weights, duration=duration,
                         transition=TransitionPolicy(beta=dict(self.transition_beta)),
                         notes=list(self.notes))


PROFILES: dict[str, EnergyProfile] = {
    "neutral": EnergyProfile(
        "neutral", "以明确需求与可行性为主；不预设峰值位置或技法数量",
        CostWeights(story=1.0, transition=0.5, duration=1.0),
        None, {"camera_motion": 0.5, "proximity": 0.4, "tension": 0.3},
        notes=("权重未校准：只用于同一请求内的相对比较",)),
    "quiet_drama": EnergyProfile(
        "quiet_drama", "克制与留白；长镜与静默高潮合法",
        CostWeights(story=1.0, transition=0.35, duration=1.0),
        (4.0, 10.0, 4.0), {"camera_motion": 0.4, "proximity": 0.5, "tension": 0.3},
        notes=("不得把 tension 偷换成所有情绪强度",)),
    "action": EnergyProfile(
        "action", "动作清楚优先；允许固定机位拍高速主体",
        CostWeights(story=1.0, transition=0.8, duration=1.0),
        (2.0, 6.0, 2.0), {"camera_motion": 0.6, "proximity": 0.5, "tension": 0.4},
        notes=("不强制快切；主体运动与摄影机运动分开",)),
    "dialogue": EnergyProfile(
        "dialogue", "语句完整优先；语言占用只做报告",
        CostWeights(story=1.0, transition=0.4, duration=1.0),
        (3.0, 10.0, 4.0), {"camera_motion": 0.4, "proximity": 0.3, "tension": 0.3},
        notes=("不得为了时长截尾或删词",)),
    "process": EnergyProfile(
        "process", "步骤覆盖优先；步骤数不等于镜数",
        CostWeights(story=1.0, transition=0.3, duration=1.0),
        (2.0, 8.0, 3.0), {"camera_motion": 0.4, "proximity": 0.4, "tension": 0.2}),
    "product": EnergyProfile(
        "product", "产品实体、品牌揭示与 packshot 分开约束",
        CostWeights(story=1.0, transition=0.4, duration=1.0),
        (3.0, 8.0, 3.0), {"camera_motion": 0.4, "proximity": 0.4, "tension": 0.2},
        notes=("出现产品不自动等于 FL2V",)),
}


@dataclass
class EnergyConfig:
    mode: str = DEFAULT_MODE
    profile_id: str = "neutral"
    candidate_budget: CandidateBudget = field(default_factory=CandidateBudget)
    solver: SolveConfig = field(default_factory=SolveConfig)
    fallback_policy: str = "stop"
    artifact_namespace: str = "energy"
    allow_experimental: bool = False
    determinism: dict[str, Any] = field(default_factory=lambda: {"seed": 0, "workers": 1})

    def profile(self) -> EnergyProfile:
        return PROFILES.get(self.profile_id, PROFILES["neutral"])

    def to_dict(self) -> dict[str, Any]:
        return {"mode": self.mode, "profile_id": self.profile_id,
                "candidate_budget": self.candidate_budget.to_dict(),
                "solver": self.solver.to_dict(), "fallback_policy": self.fallback_policy,
                "artifact_namespace": self.artifact_namespace,
                "allow_experimental": self.allow_experimental,
                "determinism": dict(self.determinism),
                "calibration": self.profile().calibration}


def from_config(config: Mapping[str, Any] | None) -> EnergyConfig:
    """从 config.json 读取 energy 段；缺省为 off + neutral。"""
    data = dict((config or {}).get("energy") or {})
    budget = CandidateBudget(**(data.get("candidate_budget") or {}))
    solver = SolveConfig(**(data.get("solver") or {}))
    mode = str(data.get("mode") or DEFAULT_MODE).lower()
    if mode not in ("off", "shadow", "assist", "active"):
        raise ValueError(f"配置里的 energy.mode 非法：{mode!r}")
    return EnergyConfig(mode=mode, profile_id=str(data.get("profile_id") or "neutral"),
                        candidate_budget=budget, solver=solver,
                        fallback_policy=str(data.get("fallback_policy") or "stop"),
                        artifact_namespace=str(data.get("artifact_namespace") or "energy"),
                        allow_experimental=bool(data.get("allow_experimental")),
                        determinism=dict(data.get("determinism") or {"seed": 0, "workers": 1}))


def load_config(path: str | Path) -> EnergyConfig:
    file = Path(path)
    if not file.is_file():
        return EnergyConfig()
    return from_config(json.loads(file.read_text(encoding="utf-8")))
