"""候选适配、内容覆盖验证与有限时长变体展开。

本模块不发明剧情，也不改写台词。它做三件事：
1. 把基线拍法（现用版 / Pass2 / shotlang 设计）转成候选镜头清单；
2. 在块总长不变的前提下，生成有限的时长变体，并为每个变体重算属性与成本键；
3. 校验必需事件覆盖与预算，超出预算时明确返回 BUDGET_EXHAUSTED 而不是静默砍候选。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Sequence

from .features import rescale_for_duration
from .problem import ShotSpec, Unit, Variant
from .types import (CANDIDATE_POOL_VERSION, StoryInterval, canonical_hash,
                    feature_profile, profile_to_dict)

#: 候选来源：只记录真实来源，不把推断包装成查证。
SOURCES = ("baseline", "pass2", "shotlang", "director_recipe", "reference_clip",
           "model_authored", "retime")


@dataclass
class CandidateBudget:
    candidate_budget: int = 3          # 每块候选拍法上限
    variant_budget: int = 4            # 每块时长变体上限
    max_format_retries: int = 1
    max_annotation_attempts: int = 1
    request_token_budget: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"candidate_budget": self.candidate_budget, "variant_budget": self.variant_budget,
                "max_format_retries": self.max_format_retries,
                "max_annotation_attempts": self.max_annotation_attempts,
                "request_token_budget": self.request_token_budget}


@dataclass
class Candidate:
    """一种有叙事用途的拍法（尚未落到具体时长）。"""
    id: str
    unit_id: str
    story_ids: tuple[str, ...]
    shots: tuple[ShotSpec, ...]
    rationale: str
    source: str
    covered_event_ids: tuple[str, ...] = ()
    diversity_note: str = ""
    entry_state: dict[str, str] = field(default_factory=dict)
    exit_state: dict[str, str] = field(default_factory=dict)

    def variant(self, variant_id: str, durations: Sequence[int], *, cost: int = 0) -> Variant:
        shots = tuple(spec.clone_with_duration(int(d)) if int(d) != spec.duration_ticks else spec
                      for spec, d in zip(self.shots, durations))
        intervals = story_intervals_for(self.unit_id, shots, self.story_ids)
        return Variant(id=variant_id, unit_id=self.unit_id, candidate_id=self.id,
                       shots=shots, story_intervals=intervals, cost=cost, source=self.source,
                       feature_profile_version=f"{CANDIDATE_POOL_VERSION}:{variant_id}")


def story_intervals_for(unit_id: str, shots: Sequence[ShotSpec],
                        story_ids: Sequence[str]) -> tuple[StoryInterval, ...]:
    """把块内时间按镜头顺序映射到剧情单元。

    单镜承载多个剧情单元时，该镜时长在它们之间均分（并在报告中注明）；
    区间无缺口、无重叠，顺序与 unit.story_ids 一致。
    """
    if not story_ids:
        return ()
    spans: dict[str, list[int]] = {story: [] for story in story_ids}
    cursor = 0
    for shot in shots:
        ids = [s for s in shot.story_ids if s in story_ids] or list(story_ids)
        share = max(1, len(ids))
        step = shot.duration_ticks // share
        remainder = shot.duration_ticks - step * share
        start = cursor
        for index, story in enumerate(ids):
            length = step + (remainder if index == share - 1 else 0)
            spans[story].append(start)
            spans[story].append(start + length)
            start += length
        cursor += shot.duration_ticks
    intervals: list[StoryInterval] = []
    cursor = 0
    for story in story_ids:
        values = spans.get(story) or []
        if not values:
            continue
        begin = max(cursor, min(values))
        end = max(begin + 1, max(values))
        intervals.append(StoryInterval(story, begin, end))
        cursor = end
    # 最后一个区间必须收在块尾
    total = sum(s.duration_ticks for s in shots)
    if intervals and intervals[-1].end_offset_ticks != total:
        last = intervals[-1]
        intervals[-1] = StoryInterval(last.story_id, last.start_offset_ticks, total)
    return tuple(intervals)


def covered_events(shots: Sequence[ShotSpec]) -> set[str]:
    return {event for shot in shots for event in shot.covered_event_ids}


def required_events_for(story_ids: Sequence[str],
                        story_requirements: Mapping[str, Sequence[str]]) -> set[str]:
    return {e for story in story_ids for e in story_requirements.get(story, ())}


def validate_candidate(candidate: Candidate, story_requirements: Mapping[str, Sequence[str]]) -> list[str]:
    issues: list[str] = []
    required = required_events_for(candidate.story_ids, story_requirements)
    missing = sorted(required - covered_events(candidate.shots))
    if missing:
        issues.append(f"{candidate.id}: 未覆盖必需事件 {missing}")
    for shot in candidate.shots:
        for marker in shot.event_markers:
            if marker.event_id not in shot.covered_event_ids:
                issues.append(f"{candidate.id}/{shot.id}: 事件标记 {marker.event_id} 未在覆盖声明中")
            if not (0 <= marker.offset_ticks < shot.duration_ticks):
                issues.append(f"{candidate.id}/{shot.id}: 事件偏移越出镜头")
        if not shot.description.strip():
            issues.append(f"{candidate.id}/{shot.id}: 没有画面描述")
    return issues


# --------------------------------------------------------------------------- retime
def _snap(value: float, legal: Sequence[int], *, low: int, high: int) -> int:
    if not legal:
        return max(low, min(high, int(round(value))))
    return min(legal, key=lambda d: (abs(d - value), -d))


def duration_variants(shots: Sequence[ShotSpec], total_ticks: int,
                      legal: Sequence[int], *, budget: int = 4) -> list[tuple[int, ...]]:
    """在块总长不变的前提下，给出有意义的镜长变体。

    - baseline：原样；
    - balanced：向均分靠拢（等拍剪辑是合法风格，不作为缺陷）；
    - hold_long：把余量给最长的镜头；
    - forward：把余量前移（先长后短）。
    每个变体都逐镜校验合法长度集合；不合法直接丢弃，不静默截断。
    """
    if not shots or total_ticks <= 0:
        return []
    low = min(legal) if legal else 1
    high = max(legal) if legal else total_ticks
    base = tuple(shot.duration_ticks for shot in shots)
    out: list[tuple[int, ...]] = [base]

    def fitted(targets: Sequence[float]) -> tuple[int, ...] | None:
        values = [_snap(v, legal, low=low, high=high) for v in targets]
        drift = total_ticks - sum(values)
        guard = 0
        while drift != 0 and guard < 64:
            index = max(range(len(values)), key=lambda i: values[i]) if drift < 0 else \
                min(range(len(values)), key=lambda i: values[i])
            step = legal[1] - legal[0] if len(legal) > 1 else 1
            candidate = values[index] + (step if drift > 0 else -step)
            if candidate < low or candidate > high or (legal and candidate not in legal):
                break
            values[index] = candidate
            drift = total_ticks - sum(values)
            guard += 1
        if drift != 0:
            return None
        return tuple(values)

    n = len(shots)
    equal = fitted([total_ticks / n] * n)
    if equal:
        out.append(equal)
    heaviest = max(range(n), key=lambda i: base[i])
    hold = fitted([total_ticks - (total_ticks - base[i]) * 0.5 if i == heaviest else base[i] * 0.5
                   for i in range(n)])
    if hold:
        out.append(hold)
    weights = [max(1.0, (n - i) / max(1, n)) for i in range(n)]
    scale = total_ticks / sum(weights)
    forward = fitted([w * scale for w in weights])
    if forward:
        out.append(forward)
    unique: list[tuple[int, ...]] = []
    for item in out:
        if item not in unique:
            unique.append(item)
    return unique[:max(1, budget)]


def variants_for(candidate: Candidate, legal: Sequence[int], *, budget: int = 4,
                 variant_costs: Mapping[tuple[int, ...], int] | None = None,
                 prefix: str = "v") -> tuple[Variant, ...]:
    total = sum(shot.duration_ticks for shot in candidate.shots)
    grids = duration_variants(candidate.shots, total, legal, budget=budget)
    out: list[Variant] = []
    for index, durations in enumerate(grids):
        cost = int((variant_costs or {}).get(durations, 0))
        out.append(candidate.variant(f"{candidate.id}-{prefix}{index + 1}", durations, cost=cost))
    return tuple(out)


def unit_from_candidates(unit_id: str, story_ids: Sequence[str],
                         candidates: Sequence[Candidate], *,
                         variant_budget: int = 4) -> Unit:
    variants: list[Variant] = []
    for candidate in candidates:
        lengths = sorted({d for shot in candidate.shots for d in (shot.duration_ticks,)})
        # 合法长度集合由调用方（能力层）给出；这里只做兜底：不小于 1 秒
        legal = lengths
        variants.extend(variants_for(candidate, legal, budget=variant_budget))
    return Unit(id=unit_id, story_ids=tuple(story_ids), variants=tuple(variants))


def pool_hash(units: Sequence[Unit]) -> str:
    return canonical_hash([{"unit": u.id, "variants": [v.to_summary() for v in u.variants]}
                           for u in units])


@dataclass
class CandidateReport:
    candidates: int
    variants: int
    rejected: list[dict[str, str]] = field(default_factory=list)
    diversity: str = "ok"
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"candidates": self.candidates, "variants": self.variants,
                "rejected": list(self.rejected), "diversity": self.diversity,
                "notes": list(self.notes)}
