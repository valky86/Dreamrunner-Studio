"""纯函数成本、权重与整数化。

J = λ_story·L_story + λ_transition·L_transition + λ_duration·L_duration
    (+ 其它项：首版显式关闭)

只实现规范明确给出定义的三项；曝光、重复、风险、生成成本没有校准数据，
默认权重为 0 并在报告里说明，不写伪精确常数。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Sequence

from .features import interval_loss, scaled_delta_loss, scaled_interval_loss
from .problem import Problem, ShotSpec, Variant
from .targets import BeatFit, story_cost
from .types import COST_VERSION, Target, canonical_hash, numeric

#: 数值尺度：把 0..1 的损失量化到整数，避免浮点在求解器内累积。
DEFAULT_COST_SCALE = 1000

DEFAULT_STORY_SIZE_ORDER = ("extreme_wide", "wide", "medium", "medium_close",
                            "close", "extreme_close")


@dataclass
class CostWeights:
    story: float = 1.0
    transition: float = 0.5
    duration: float = 1.0
    exposure: float = 0.0
    repeat: float = 0.0
    risk: float = 0.0
    #: 一次生成的代价，单位 = 一个"满量程"表达损失（story 项的 1.0）。
    #: 默认 1.0 的含义是：**多花一次生成，至少要换回一个满量程的表达改善才值**。
    #: 这不是货币换算，是"渲染很贵"的保守下界；没有它，段数增加是免费的，
    #: 求解器会把 3 段拆成 8 段来换微小的衔接成本（M0 复核时实测到过）。
    generation: float = 1.0

    def to_dict(self) -> dict[str, float]:
        return {"story": self.story, "transition": self.transition,
                "duration": self.duration, "exposure": self.exposure,
                "repeat": self.repeat, "risk": self.risk,
                "generation": self.generation}

    @property
    def active(self) -> bool:
        return any(v > 0 for v in self.to_dict().values())


@dataclass
class DurationPreference:
    lower_ticks: int
    upper_ticks: int
    scale_ticks: int
    importance: float = 1.0

    def __post_init__(self) -> None:
        if self.scale_ticks <= 0:
            raise ValueError("时长偏好尺度必须为正")
        if self.upper_ticks < self.lower_ticks:
            raise ValueError("时长偏好上界不得小于下界")


@dataclass
class TransitionPolicy:
    """相邻衔接的冻结参数。没有明确偏好时应当不启用，而不是编造。"""
    beta: dict[str, float] = field(default_factory=lambda: {
        "camera_motion": 0.5, "proximity": 0.4, "tension": 0.3})
    delta_bands: dict[str, tuple[float, float]] = field(default_factory=lambda: {
        "camera_motion": (0.0, 0.6), "proximity": (0.0, 0.5), "tension": (0.0, 0.7)})
    scales: dict[str, float] = field(default_factory=lambda: {
        "camera_motion": 1.0, "proximity": 1.0, "tension": 1.0})
    category_cost: dict[tuple[str, str], float] = field(default_factory=dict)
    evidence: str = "未校准的占位参数：只用于相对比较，不构成艺术规则"


@dataclass
class CostModel:
    weights: CostWeights = field(default_factory=CostWeights)
    duration: dict[str, DurationPreference] = field(default_factory=dict)
    transition: TransitionPolicy = field(default_factory=TransitionPolicy)
    scale: int = DEFAULT_COST_SCALE
    unknown_penalty: float = 1.0     # 缺失关键属性时的保守代价，不能为 0
    version: str = COST_VERSION
    notes: list[str] = field(default_factory=list)

    # -- helpers ------------------------------------------------------------
    def quantize(self, value: float) -> int:
        return int(round(max(0.0, float(value)) * self.scale))

    def dequantize(self, value: int) -> float:
        return value / self.scale

    def key(self, problem: Problem, targets: Sequence[Target]) -> str:
        return canonical_hash({
            "version": self.version, "weights": self.weights.to_dict(), "scale": self.scale,
            "duration": {k: [v.lower_ticks, v.upper_ticks, v.scale_ticks, v.importance]
                         for k, v in self.duration.items()},
            "transition": {"beta": self.transition.beta,
                           "bands": self.transition.delta_bands,
                           "scales": self.transition.scales,
                           "category": sorted([list(k), v] for k, v in self.transition.category_cost.items())},
            "unknown_penalty": self.unknown_penalty,
            "targets": [t.to_dict() for t in targets],
            "pool": problem.pool_hash,
        })

    # -- variant cost -------------------------------------------------------
    def variant_cost(self, problem: Problem, variant: Variant,
                     targets: Sequence[Target]) -> tuple[int, dict[str, Any]]:
        """a_jv：剧情表达 + 块时长偏好 + 镜内真实切点的衔接代价。"""
        story_value, fits = story_cost(variant, targets, problem.importance)
        story_term = self.weights.story * story_value

        duration_term = 0.0
        pref = self.duration.get(variant.unit_id)
        if pref and self.weights.duration:
            duration_term = self.weights.duration * pref.importance * scaled_interval_loss(
                variant.duration_ticks, pref.lower_ticks, pref.upper_ticks, pref.scale_ticks)

        internal = 0.0
        internal_pairs: list[dict[str, Any]] = []
        for left, right in zip(variant.shots, variant.shots[1:]):
            cost, detail = self._transition_between(left, right)
            internal += cost
            if detail:
                internal_pairs.append(detail)
        internal_term = self.weights.transition * internal

        total = story_term + duration_term + internal_term
        quantized = self.quantize(total)
        breakdown = {
            "story": round(story_term, 6), "duration": round(duration_term, 6),
            "internal_transition": round(internal_term, 6),
            "unquantized": round(total, 6), "quantized": quantized,
            "quantization_error": round(abs(total * self.scale - quantized) / self.scale, 9),
            "beats": [{"story_id": f.story_id, "mean_loss": round(f.mean_loss, 6),
                       "covered_ticks": f.covered_ticks, "importance": f.importance}
                      for f in fits],
            "internal_pairs": internal_pairs,
        }
        return quantized, breakdown

    # -- adjacency cost -----------------------------------------------------
    def _transition_between(self, left: ShotSpec, right: ShotSpec) -> tuple[float, dict[str, Any] | None]:
        total = 0.0
        detail: dict[str, Any] = {"from": left.id, "to": right.id, "deltas": {}}
        for dim, beta in self.transition.beta.items():
            if beta <= 0:
                continue
            a, b = numeric(left.feature_profile, dim), numeric(right.feature_profile, dim)
            if a is None or b is None:
                continue  # 缺失不按 0 计算；在报告里由 missing 统计呈现
            band = self.transition.delta_bands.get(dim, (0.0, 1.0))
            scale = self.transition.scales.get(dim, 1.0)
            delta = b - a
            total += beta * scaled_delta_loss(delta, band[0], band[1], scale)
            detail["deltas"][dim] = round(delta, 6)
        category = self.transition.category_cost.get((left.shot_size, right.shot_size))
        if category:
            total += category
            detail["category"] = [left.shot_size, right.shot_size, category]
        return total, (detail if detail["deltas"] or "category" in detail else None)

    def transition_cost(self, left_variant: Variant, right_variant: Variant) -> tuple[int, dict[str, Any]]:
        """b_jvw：块间衔接。摄影机停住不等于车辆停住，所以按维度分别比较。"""
        if not left_variant.shots or not right_variant.shots:
            return 0, {}
        cost, detail = self._transition_between(left_variant.shots[-1], right_variant.shots[0])
        value = self.weights.transition * cost
        return self.quantize(value), {"unquantized": round(value, 6), "detail": detail}

    # -- compatibility ------------------------------------------------------
    @staticmethod
    def state_compatible(left: Variant, right: Variant) -> tuple[bool, str]:
        """硬状态兼容：右侧首镜的 requires 必须与左侧末镜传播出的状态一致。"""
        state = dict(left.shots[-1].effects) if left.shots else {}
        for key, value in (right.shots[0].requires if right.shots else {}).items():
            if key not in state:
                return False, f"状态 {key} 未被上一块传播"
            if state[key] != value:
                return False, f"状态 {key}={state[key]} 与要求 {value} 冲突"
        return True, ""


def missing_annotation_dims(problem: Problem, targets: Sequence[Target]) -> dict[str, list[str]]:
    """目标要求 known、但候选未标注的维度（按 unit 汇总）。"""
    out: dict[str, list[str]] = {}
    dims = {t.dimension for t in targets if t.optimization_role == "joint_objective"}
    for unit in problem.units:
        missing = set()
        for variant in unit.variants:
            for shot in variant.shots:
                for dim in dims:
                    if numeric(shot.feature_profile, dim) is None:
                        missing.add(dim)
        if missing:
            out[unit.id] = sorted(missing)
    return out


def quantized_total(bound: int, terms: int, scale: int) -> dict[str, Any]:
    """整数成本报告的误差上界与精确比较说明（规范 §12.6）。"""
    return {"objective_is_integer": True, "cost_scale": scale, "terms": terms,
            "max_quantization_error": round(0.5 * terms / scale, 9),
            "exact_integer_comparison": True,
            "note": "报告通道使用 double 时，|objective|>2^53 不能保证逐个精确；"
                    "本实现把目标限制在可精确表示范围内，并用整数重算核对。"}
