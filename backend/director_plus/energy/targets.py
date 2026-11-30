"""多维目标、坐标映射与冻结。

首版实现的坐标：
- story_local：在规划块内由 story_intervals 明确定义分母，按分段常量积分；
- unit_local：规划块内相对进度；
- absolute_time：直接对 ticks 采样；
- event_anchor：以候选给出的事件偏移为原点。

cut_density / speech_occupancy 依赖全局时间线，首版只允许 report_only / reranking；
声明为 joint_objective 时会被降级并在报告中记录（规范 §7.5、SCHEMA_GUIDE §3）。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Sequence

from .features import interval_loss
from .types import (TARGET_VERSION, Target, TargetBand, canonical_hash, numeric)

TIMELINE_DERIVED_DIMENSIONS = ("cut_density", "speech_occupancy")


def effective_role(target: Target) -> tuple[str, str | None]:
    """返回 (实际 optimization_role, 降级理由)。"""
    if target.dimension in TIMELINE_DERIVED_DIMENSIONS and target.optimization_role == "joint_objective":
        return "report_only", (f"{target.dimension} 依赖相邻选择与全片时间线，"
                               f"未实现精确占用编码前不能进入联合目标")
    return target.optimization_role, None


def freeze_hash(targets: Sequence[Target]) -> str:
    return canonical_hash([t.to_dict() for t in targets])


@dataclass
class BeatFit:
    story_id: str
    importance: float
    covered_ticks: int
    weighted_loss: float

    @property
    def mean_loss(self) -> float:
        return self.weighted_loss / self.covered_ticks if self.covered_ticks else 0.0


def _band_loss(value: float, band: TargetBand) -> float:
    return interval_loss(value, band.lower, band.upper)


def _bands_in_range(target: Target, lo: float, hi: float) -> list[tuple[TargetBand, float]]:
    """返回与 [lo,hi) 进度区间相交的 band 及其重叠比例（0..1）。"""
    out: list[tuple[TargetBand, float]] = []
    if hi <= lo:
        return out
    for band in target.bands:
        a, b = max(lo, band.start), min(hi, band.end)
        if b > a:
            out.append((band, (b - a) / (hi - lo)))
    return out


def shot_story_loss(shot: Any, shot_start: int, interval_start: int, interval_end: int,
                    target: Target) -> tuple[float, int]:
    """一个镜头在某个 story 区间内的加权损失与覆盖 ticks。

    ``shot_start`` 是镜头在**变体内**的起点偏移（ShotSpec 自身不带绝对时间）。
    镜头属性在镜内视为常量；band 为分段常量，因此积分等于按重叠时长加权求和。
    """
    value = numeric(shot.feature_profile, target.dimension)
    if value is None:
        return 0.0, 0  # 由调用方按缺失策略处理，不计分也不假装为 0 分
    span = interval_end - interval_start
    if span <= 0:
        return 0.0, 0
    shot_end = shot_start + shot.duration_ticks
    a, b = max(shot_start, interval_start), min(shot_end, interval_end)
    if b <= a:
        return 0.0, 0
    lo = (a - interval_start) / span
    hi = (b - interval_start) / span
    total = 0.0
    for band, share in _bands_in_range(target, lo, hi):
        total += (b - a) * share * _band_loss(value, band) * band.weight
    return total, b - a


def beat_fits(variant: Any, targets: Iterable[Target],
              importance: Mapping[str, float]) -> list[BeatFit]:
    """按 StoryBeat 计算平均目标偏离。每个 beat 先用自身区间归一，再加权汇总。"""
    fits: dict[str, BeatFit] = {}
    by_story: dict[str, list[tuple[int, int]]] = {}
    for interval in variant.story_intervals:
        by_story.setdefault(interval.story_id, []).append(
            (interval.start_offset_ticks, interval.end_offset_ticks))
    offsets = list(variant.offsets())
    for target in targets:
        role, _ = effective_role(target)
        if role != "joint_objective":
            continue
        if target.coordinate_system not in ("story_local", "unit_local"):
            continue  # 其它坐标在成本层单独处理
        for story_id, intervals in by_story.items():
            if target.coordinate_system == "story_local" and target.scope_id != story_id:
                continue
            if target.coordinate_system == "unit_local" and target.scope_id != variant.unit_id:
                continue
            for (a, b) in intervals:
                for shot, offset in zip(variant.shots, offsets):
                    loss, ticks = shot_story_loss(shot, offset, a, b, target)
                    if not ticks:
                        continue
                    fit = fits.setdefault(story_id, BeatFit(story_id, float(importance.get(story_id, 1.0)), 0, 0.0))
                    fit.covered_ticks += ticks
                    fit.weighted_loss += loss
    return [fits[key] for key in fits]


def story_cost(variant: Any, targets: Sequence[Target],
               importance: Mapping[str, float]) -> tuple[float, list[BeatFit]]:
    """L_story = Σ_b w_b * avg_fit_b / Σ_b w_b（只在已定义项的 beat 上归一）。"""
    fits = beat_fits(variant, targets, importance)
    denominator = sum(fit.importance for fit in fits)
    if denominator <= 0:
        return 0.0, fits
    return sum(fit.importance * fit.mean_loss for fit in fits) / denominator, fits


def target_curve(target: Target, samples: int = 11) -> list[dict[str, Any]]:
    """给报告用的目标曲线采样，不参与求解。"""
    out = []
    for index in range(samples):
        progress = index / max(1, samples - 1)
        band = target.band_at(progress)
        if band is None:
            continue
        out.append({"progress": round(progress, 4), "lower": band.lower, "upper": band.upper})
    return out


def validate_targets(targets: Sequence[Target], story_ids: Iterable[str],
                     unit_ids: Iterable[str]) -> list[str]:
    """语义校验：坐标、锚点、覆盖、区间先后。返回问题列表。"""
    stories, units = set(story_ids), set(unit_ids)
    issues: list[str] = []
    for target in targets:
        if target.coordinate_system in ("story_local", "event_anchor"):
            if target.scope_id not in stories:
                issues.append(f"{target.id}: 未知 story scope {target.scope_id}")
        elif target.coordinate_system == "unit_local":
            if target.scope_id not in units:
                issues.append(f"{target.id}: 未知 unit scope {target.scope_id}")
        if target.coordinate_system == "event_anchor" and not target.anchor_event_id:
            issues.append(f"{target.id}: event_anchor 缺少 anchor_event_id")
        previous = 0.0
        for band in target.bands:
            if band.start < previous:
                issues.append(f"{target.id}: band 重叠或乱序")
            if band.lower > band.upper:
                issues.append(f"{target.id}: lower>upper")
            previous = band.end
        if target.bands[-1].end > 1.0000001 and target.coordinate_system in ("story_local", "unit_local"):
            issues.append(f"{target.id}: story_local/unit_local 进度不得超过 1")
    return issues


def targets_in_units(targets: Sequence[Target]) -> dict[str, list[Target]]:
    out: dict[str, list[Target]] = {}
    for target in targets:
        role, _ = effective_role(target)
        if role == "joint_objective" and target.coordinate_system in ("story_local", "unit_local"):
            out.setdefault(target.scope_id, []).append(target)
    return out
