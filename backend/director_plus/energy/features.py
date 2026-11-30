"""属性定义、缺失策略与派生指标。

三条硬规则（对应规范 §6.3/§6.4/§7.5）：
1. unknown 不是 0；not_applicable 必须给理由，且不能由候选自行声明。
2. cut_density / speech_occupancy 依赖全片时间线与相邻选择，首版只在选定时间线上
   计算用于报告，不进入联合目标；目标若声明 joint_objective 会被降级并记录。
3. 时长变体必须重算依赖时长的属性；无法可靠重算时标 unknown，不沿用旧值。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Mapping, Sequence

from .types import (DIMENSIONS, FEATURE_DEFINITION_VERSION, Feature, numeric,
                    profile_to_dict)

#: 与时长无关的语义属性：允许跨变体复用。
DURATION_INVARIANT = ("tension", "proximity", "emotional_intensity")
#: 路径相同、时间改变时应按速度/密度重推的属性。
DURATION_SCALED = ("subject_motion", "camera_motion", "information", "sound_stimulation")
#: 依赖真实时间线/音轨，不能从候选常量复制的属性。
TIMELINE_DERIVED = ("cut_density", "speech_occupancy")


@dataclass(frozen=True)
class FeatureDefinition:
    key: str
    unit: str
    direction: str
    acquisition: str
    duration_policy: str
    version: str = FEATURE_DEFINITION_VERSION

    def to_dict(self) -> dict[str, str]:
        return {"key": self.key, "unit": self.unit, "direction": self.direction,
                "acquisition": self.acquisition, "duration_policy": self.duration_policy,
                "version": self.version}


DEFINITIONS: dict[str, FeatureDefinition] = {
    "tension": FeatureDefinition("tension", "normalized_0_1", "舒缓→紧张",
                                 "语义标注（悬念/冲突/压力），不是观众实测", "duration_invariant"),
    "information": FeatureDefinition("information", "normalized_0_1", "留白→密集揭示",
                                     "必需事实与事件标注，密度随时间推导", "rescale_density"),
    "subject_motion": FeatureDefinition("subject_motion", "normalized_0_1", "静止→剧烈",
                                        "动作设计；与摄影机运动分开", "rescale_speed"),
    "camera_motion": FeatureDefinition("camera_motion", "normalized_0_1", "固定→快速大幅",
                                       "机位类型、路径、速度、幅度", "rescale_speed"),
    "proximity": FeatureDefinition("proximity", "normalized_0_1", "环境→局部",
                                   "构图与景别；景别类别另存", "duration_invariant"),
    "cut_density": FeatureDefinition("cut_density", "cuts_per_second", "少切→多切",
                                     "由真实切点与时间窗口派生", "timeline_derived"),
    "speech_occupancy": FeatureDefinition("speech_occupancy", "normalized_0_1", "无语言→持续语言",
                                          "对白/旁白区间并集", "timeline_derived"),
    "sound_stimulation": FeatureDefinition("sound_stimulation", "normalized_0_1", "稀疏→密集",
                                           "音层设计；真实混音后另测", "rescale_density"),
    "emotional_intensity": FeatureDefinition("emotional_intensity", "normalized_0_1", "克制→强烈",
                                             "可选独立维度，不偷换 tension", "duration_invariant"),
}


def definitions_dict() -> dict[str, dict[str, str]]:
    return {key: item.to_dict() for key, item in DEFINITIONS.items()}


# --------------------------------------------------------------------------- loss
def interval_loss(value: float, lower: float, upper: float) -> float:
    """rho(x,[l,u]) = max(0, l-x, x-u)^2（规范 §7.5）。"""
    return max(0.0, lower - value, value - upper) ** 2


def scaled_interval_loss(value: float, lower: float, upper: float, scale: float) -> float:
    """rho_s(x,[l,u]) = (max(0,l-x,x-u)/s)^2（规范 §12.2.1）。scale 必须 >0 且冻结。"""
    if scale <= 0:
        raise ValueError("scale 必须为正，且在同一请求内冻结")
    return (max(0.0, lower - value, value - upper) / scale) ** 2


def scaled_delta_loss(delta: float, lower: float, upper: float, scale: float) -> float:
    """相邻镜头属性差的目标带损失；用于衔接成本（规范 §12.3）。"""
    return scaled_interval_loss(delta, lower, upper, scale)


# --------------------------------------------------------------------------- derived
def cut_density(cuts: Sequence[int], start: int, end: int, ticks_per_second: int) -> float:
    """窗口 [start,end) 内的真实视觉切点数 / 秒。片头不是切点，右端点不计入。"""
    if end <= start:
        raise ValueError("窗口必须为正长度")
    count = sum(1 for cut in cuts if cut > 0 and start <= cut < end)
    return count * ticks_per_second / (end - start)


def union_occupancy(spans: Iterable[tuple[int, int]], start: int, end: int) -> float:
    """对白/旁白时间并集占窗口比例。重叠语言不重复加时。"""
    if end <= start:
        raise ValueError("窗口必须为正长度")
    clipped = sorted((max(start, a), min(end, b)) for a, b in spans if max(start, a) < min(end, b))
    occupied, right = 0, start
    for a, b in clipped:
        occupied += max(0, b - max(a, right))
        right = max(right, b)
    return occupied / (end - start)


def feature_cut_density(cuts: Sequence[int], start: int, end: int, ticks_per_second: int,
                        *, reference: float | None = None) -> Feature:
    """派生 cut_density。没有冻结参照时用 1 切/秒 作为 1.0 的尺度，并如实标注。"""
    value = cut_density(cuts, start, end, ticks_per_second)
    scale = reference or 1.0
    if scale <= 0:
        return Feature.unknown("cut_density 参照尺度非法", source="derived")
    return Feature.known(min(1.0, value / scale), confidence=1.0,
                         source=f"derived:cuts_in_[{start},{end})/{ticks_per_second}tps")


def feature_speech_occupancy(spans: Iterable[tuple[int, int]], start: int, end: int) -> Feature:
    return Feature.known(min(1.0, union_occupancy(spans, start, end)), confidence=1.0,
                         source=f"derived:union_of_speech_[{start},{end})")


# --------------------------------------------------------------------------- duration
def rescale_for_duration(profile: Mapping[str, Feature], old_ticks: int, new_ticks: int,
                         *, path_preserved: bool = True) -> dict[str, Feature]:
    """为一个新的时长变体重推属性。

    - duration_invariant 直接复用；
    - 路径相同 → 速度/密度按 old/new 比例缩放（同一动作更快，强度更高）；
    - 时间线派生属性（切点密度、语言占用）不得复制：标 unknown，等待真实时间线；
    - 任何维度无法确定时标 unknown 并写理由，绝不填 0。
    """
    if old_ticks <= 0 or new_ticks <= 0:
        raise ValueError("时长必须为正")
    out: dict[str, Feature] = {}
    ratio = old_ticks / new_ticks
    for dim in DIMENSIONS:
        feature = profile.get(dim)
        if feature is None:
            out[dim] = Feature.unknown("该变体未提供该维度标注", source="duration_recompute")
            continue
        if dim in DURATION_INVARIANT:
            out[dim] = feature
        elif dim in TIMELINE_DERIVED:
            out[dim] = Feature.unknown(
                f"{dim} 依赖选定时间线，不能从另一时长变体复制", source="duration_recompute")
        elif dim in DURATION_SCALED:
            if feature.state != "known":
                out[dim] = feature
            elif not path_preserved:
                out[dim] = Feature.unknown(
                    f"{dim}：路径改变后无法按比例重推", source="duration_recompute")
            else:
                out[dim] = Feature.known(max(0.0, min(1.0, feature.value * ratio)),
                                         confidence=feature.confidence,
                                         source=f"{feature.source}+duration_ratio({old_ticks}->{new_ticks})")
        else:  # 未知维度保持未知
            out[dim] = feature
    return out


def missing_policy(profile: Mapping[str, Feature], required: Iterable[str]) -> list[str]:
    """返回目标所必需但缺失 known 值的维度。空列表表示可以进入代价计算。"""
    missing = []
    for dim in required:
        if numeric(profile, dim) is None:
            missing.append(dim)
    return missing


def profile_summary(profile: Mapping[str, Feature]) -> dict[str, Any]:
    data = profile_to_dict(profile)
    known = sum(1 for v in data.values() if v["state"] == "known")
    return {"known": known, "total": len(data), "dimensions": data}
