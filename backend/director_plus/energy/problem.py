"""冻结问题模型（内部表示）。

对外契约是 CanonicalPlan；求解器读的是这里的 FrozenProblem。
两者之间由 pipeline 负责映射，求解器不接触 ProductionStore、不联网。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Sequence

from .features import rescale_for_duration
from .types import (CANDIDATE_POOL_VERSION, COST_VERSION, EventMarker, Feature,
                    StoryInterval, TemplateSpec, Timebase, canonical_hash,
                    feature_profile, profile_to_dict)


@dataclass
class ShotSpec:
    """一个潜在可见镜头的常量定义（起点在变体上下文中确定）。"""
    id: str
    duration_ticks: int
    description: str
    allowed_templates: tuple[str, ...] | None = None
    binding_ids: tuple[str, ...] = ()
    on_screen_entities: tuple[str, ...] = ()
    requires: dict[str, str] = field(default_factory=dict)
    effects: dict[str, str] = field(default_factory=dict)
    purpose_tags: tuple[str, ...] = ()
    shot_size: str = "medium"
    camera_type: str = "locked"
    camera_motion: float | None = None
    covered_event_ids: tuple[str, ...] = ()
    event_markers: tuple[EventMarker, ...] = ()
    story_ids: tuple[str, ...] = ()
    feature_profile: dict[str, Feature] = field(default_factory=dict)
    identity_constraints: tuple[str, ...] = ()
    editable_fields: tuple[str, ...] = ("description.surface_wording",)
    source: str = "baseline"

    def __post_init__(self) -> None:
        if self.duration_ticks <= 0:
            raise ValueError(f"{self.id}: 镜头时长必须为正")
        if self.feature_profile is None:
            self.feature_profile = provide_profile()

    def template_allowed(self, template_id: str) -> bool:
        return self.allowed_templates is None or template_id in self.allowed_templates

    def clone_with_duration(self, duration_ticks: int) -> "ShotSpec":
        profile = rescale_for_duration(self.feature_profile, self.duration_ticks, duration_ticks)
        return ShotSpec(
            id=self.id, duration_ticks=duration_ticks, description=self.description,
            allowed_templates=self.allowed_templates, binding_ids=self.binding_ids,
            on_screen_entities=self.on_screen_entities, requires=dict(self.requires),
            effects=dict(self.effects), purpose_tags=self.purpose_tags,
            shot_size=self.shot_size, camera_type=self.camera_type,
            camera_motion=self.camera_motion, covered_event_ids=self.covered_event_ids,
            event_markers=self.event_markers, story_ids=self.story_ids,
            feature_profile=profile, identity_constraints=self.identity_constraints,
            editable_fields=self.editable_fields, source=f"{self.source}+retime",
        )


def provide_profile() -> dict[str, Feature]:
    return feature_profile()


@dataclass
class Variant:
    id: str
    unit_id: str
    candidate_id: str
    shots: tuple[ShotSpec, ...]
    story_intervals: tuple[StoryInterval, ...]
    cost: int = 0
    source: str = "baseline"
    feature_profile_version: str = CANDIDATE_POOL_VERSION
    label: str = ""

    @property
    def duration_ticks(self) -> int:
        return sum(shot.duration_ticks for shot in self.shots)

    @property
    def shot_count(self) -> int:
        return len(self.shots)

    def offsets(self) -> list[int]:
        out, cursor = [], 0
        for shot in self.shots:
            out.append(cursor)
            cursor += shot.duration_ticks
        return out

    def to_summary(self) -> dict[str, Any]:
        return {"variant_id": self.id, "candidate_id": self.candidate_id,
                "unit_id": self.unit_id, "duration_ticks": self.duration_ticks,
                "shot_count": self.shot_count, "cost": self.cost, "source": self.source}


@dataclass
class Unit:
    id: str
    story_ids: tuple[str, ...]
    variants: tuple[Variant, ...]
    label: str = ""

    def variant(self, variant_id: str) -> Variant:
        for item in self.variants:
            if item.id == variant_id:
                return item
        raise KeyError(variant_id)


@dataclass(frozen=True)
class BindingRequirement:
    id: str
    asset_id: str
    entity_id: str | None
    role: str
    required: bool = True
    asset_type: str = "image"


@dataclass
class AudioRequirement:
    id: str
    kind: str
    start_ticks: int
    duration_ticks: int
    strategy: str
    speaker_entity_id: str | None = None
    text_original: str | None = None
    allow_same_speaker_overlap: bool = False
    duration_evidence: str = "estimated"
    source_asset_id: str | None = None
    lip_sync_required: bool = False

    @property
    def end_ticks(self) -> int:
        return self.start_ticks + self.duration_ticks


@dataclass
class Problem:
    """冻结的有限问题。字段与规范 §11 的符号一一对应。"""
    problem_id: str
    timebase: Timebase
    duration_ticks: int
    requested_duration_ticks: int
    units: tuple[Unit, ...]
    templates: dict[str, TemplateSpec]
    capability_profile_id: str
    bindings: dict[str, BindingRequirement] = field(default_factory=dict)
    audio: tuple[AudioRequirement, ...] = ()
    initial_state: dict[str, str] = field(default_factory=dict)
    forbidden_adjacent: tuple[tuple[str, str], ...] = ()
    transition_costs: dict[tuple[str, str], int] = field(default_factory=dict)
    max_segments: int | None = None
    no_dialogue: bool = False
    no_speech: bool = False
    external_audio_mux: bool = False
    template_order: tuple[str, ...] = ()
    importance: dict[str, float] = field(default_factory=dict)
    #: 段成本到目标值的换算：模板里的 segment_cost 用"生成次数"这类自然单位声明，
    #: 这里乘上它才和已量化的变体成本同尺度。默认 1.0 = 不做换算（fixture 用）。
    segment_cost_multiplier: float = 1.0
    target_hash: str = ""
    constraint_hash: str = ""
    version: str = COST_VERSION
    notes: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    # -- derived ------------------------------------------------------------
    @property
    def story_ids(self) -> list[str]:
        seen: list[str] = []
        for unit in self.units:
            for story in unit.story_ids:
                if story not in seen:
                    seen.append(story)
        return seen

    def required_events(self) -> set[str]:
        return {e for unit in self.units for variant in unit.variants[:1]
                for shot in variant.shots for e in shot.covered_event_ids}

    def template(self, template_id: str) -> TemplateSpec:
        if template_id not in self.templates:
            raise KeyError(template_id)
        return self.templates[template_id]

    def segment_cost(self, template_id: str) -> int:
        """一个生成段在目标函数里的整数成本（两个后端必须用同一份）。"""
        template = self.template(template_id)
        return int(round(template.segment_cost * self.segment_cost_multiplier))

    def templates_in_order(self) -> list[TemplateSpec]:
        if self.template_order:
            return [self.templates[t] for t in self.template_order if t in self.templates]
        return list(self.templates.values())

    @property
    def pool_hash(self) -> str:
        return canonical_hash(self.to_snapshot())

    def to_snapshot(self) -> dict[str, Any]:
        return {
            "problem_id": self.problem_id, "timebase": self.timebase.to_dict(),
            "duration_ticks": self.duration_ticks,
            "requested_duration_ticks": self.requested_duration_ticks,
            "capability_profile_id": self.capability_profile_id,
            "units": [{"id": u.id, "story_ids": list(u.story_ids),
                       "variants": [{"id": v.id, "candidate_id": v.candidate_id,
                                     "duration_ticks": v.duration_ticks,
                                     "cost": v.cost,
                                     "shots": [{"id": s.id, "duration_ticks": s.duration_ticks,
                                                "templates": list(s.allowed_templates or []),
                                                "bindings": list(s.binding_ids),
                                                "events": list(s.covered_event_ids),
                                                "profile": profile_to_dict(s.feature_profile)}
                                               for s in v.shots],
                                     "story_intervals": [i.to_dict() for i in v.story_intervals]}
                                    for v in u.variants]} for u in self.units],
            "templates": {k: {"min": t.minimum_ticks, "max": t.maximum_ticks,
                              "step": t.step_ticks, "allowed": list(t.allowed_durations_ticks),
                              "internal_cuts": t.internal_cuts.status,
                              "audio": t.audio_generation.status,
                              "slots": [s.to_dict() for s in t.slots]}
                          for k, t in self.templates.items()},
            "bindings": {k: {"asset_id": v.asset_id, "entity_id": v.entity_id,
                             "role": v.role, "required": v.required, "type": v.asset_type}
                         for k, v in self.bindings.items()},
            "audio": [{"id": a.id, "kind": a.kind, "start": a.start_ticks,
                       "duration": a.duration_ticks, "strategy": a.strategy,
                       "speaker": a.speaker_entity_id} for a in self.audio],
            "initial_state": dict(self.initial_state),
            "forbidden_adjacent": [list(p) for p in self.forbidden_adjacent],
            "max_segments": self.max_segments,
            "flags": {"no_dialogue": self.no_dialogue, "no_speech": self.no_speech,
                      "external_audio_mux": self.external_audio_mux},
            "importance": dict(self.importance), "version": self.version,
            "segment_cost_multiplier": self.segment_cost_multiplier,
        }

    # -- validation ---------------------------------------------------------
    def validate_structure(self) -> list[str]:
        issues: list[str] = []
        if not self.units:
            issues.append("没有规划块")
        if self.duration_ticks <= 0:
            issues.append("总时长必须为正")
        seen_units: set[str] = set()
        for unit in self.units:
            if unit.id in seen_units:
                issues.append(f"重复规划块 {unit.id}")
            seen_units.add(unit.id)
            if not unit.variants:
                issues.append(f"{unit.id}: 没有候选变体（PREPARATION_FAILED）")
            unit_durations = {v.duration_ticks for v in unit.variants}
            if len(unit_durations) > 1:
                issues.append(f"{unit.id}: 同一块的变体总长不同 {sorted(unit_durations)}；"
                              f"联合模型允许，但必须由全局 T 消化差异")
            seen_variants: set[str] = set()
            for variant in unit.variants:
                if variant.id in seen_variants:
                    issues.append(f"{unit.id}: 重复变体 {variant.id}")
                seen_variants.add(variant.id)
                if not variant.shots:
                    issues.append(f"{variant.id}: 空变体")
                total = 0
                for shot in variant.shots:
                    if shot.allowed_templates:
                        missing = [t for t in shot.allowed_templates if t not in self.templates]
                        if missing:
                            issues.append(f"{shot.id}: 引用了不存在的模板 {missing}")
                    if shot.binding_ids:
                        missing = [b for b in shot.binding_ids if b not in self.bindings]
                        if missing:
                            issues.append(f"{shot.id}: 引用了不存在的绑定 {missing}")
                    total += shot.duration_ticks
                if variant.story_intervals:
                    cursor = 0
                    ids: list[str] = []
                    for interval in variant.story_intervals:
                        if interval.start_offset_ticks != cursor:
                            issues.append(f"{variant.id}: story 区间有缺口或重叠")
                        cursor = interval.end_offset_ticks
                        ids.append(interval.story_id)
                    if cursor != total:
                        issues.append(f"{variant.id}: story 区间总长 {cursor} ≠ 变体总长 {total}")
                    if ids != list(unit.story_ids):
                        issues.append(f"{variant.id}: story 区间顺序与单元不一致")
                elif len(unit.story_ids) > 1:
                    issues.append(f"{variant.id}: 多剧情单元变体缺少 story_intervals")
        for audio in self.audio:
            if audio.duration_ticks <= 0:
                issues.append(f"{audio.id}: 音轨时长为非正")
            if audio.start_ticks < 0 or audio.end_ticks > self.duration_ticks:
                issues.append(f"{audio.id}: 音轨越出全片时间线")
            if audio.strategy not in ("native", "external_mux"):
                issues.append(f"{audio.id}: 未知音频策略 {audio.strategy}")
            if audio.strategy == "external_mux" and not self.external_audio_mux:
                issues.append(f"{audio.id}: 声明外部混音，但能力未核验")
        return issues

    def empty_pool(self) -> bool:
        return any(not unit.variants for unit in self.units)

    # -- shared prechecks（两个后端必须用同一份，否则会各说各话） --------------
    def audio_issues(self) -> list[str]:
        """全片音轨的硬性问题。返回空表示可进入分段求解。"""
        issues: list[str] = []
        spans = list(self.audio)
        for index, span in enumerate(spans):
            if span.duration_ticks <= 0:
                issues.append(f"{span.id}: 时长非正")
            if span.start_ticks < 0 or span.end_ticks > self.duration_ticks:
                issues.append(f"{span.id}: 越出全片时间线")
            if self.no_dialogue and span.kind == "dialogue":
                issues.append(f"{span.id}: 用户禁止对白")
            if self.no_speech and span.kind in ("dialogue", "voiceover"):
                issues.append(f"{span.id}: 用户禁止任何语言")
            if span.strategy == "external_mux" and not self.external_audio_mux:
                issues.append(f"{span.id}: 外部混音能力未核验")
            if span.strategy not in ("native", "external_mux"):
                issues.append(f"{span.id}: 未知音频策略 {span.strategy}")
            if not span.allow_same_speaker_overlap and span.speaker_entity_id:
                for earlier in spans[:index]:
                    if earlier.speaker_entity_id != span.speaker_entity_id:
                        continue
                    if max(span.start_ticks, earlier.start_ticks) < min(span.end_ticks, earlier.end_ticks):
                        issues.append(f"{span.id}: 与 {earlier.id} 同一说话人重叠")
        return issues


def advance_state(variant: "Variant", state: Mapping[str, str]) -> dict[str, str] | None:
    """按镜头顺序推进持久世界状态；某镜的 requires 不满足则返回 None。

    缺失的状态键**沿用**，不清空（规范的不变量之一）。
    """
    current = dict(state)
    for shot in variant.shots:
        for key, value in shot.requires.items():
            if current.get(key, _MISSING) != value:
                return None
        current.update(shot.effects)
    return current


class _Missing:
    def __repr__(self) -> str:  # pragma: no cover
        return "<missing>"


_MISSING = _Missing()


def story_cover(units: Sequence[Unit], duration_ticks: int) -> list[StoryInterval]:
    """按块内镜头时长比例把剧情单元铺满一块（占位实现，供适配层改写）。"""
    return []
