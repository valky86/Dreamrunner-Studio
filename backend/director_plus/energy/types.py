"""版本化类型、时间基准、CanonicalPlan 与保护哈希。

本模块只做数据与纯函数，不联网、不派发生成、不读写 ProductionStore。
所有对外契约字段名与 `ENERGY_DIRECTOR_PLUS_HANDOFF_v1_0/schemas/energy-plan.schema.json`
一一对应；本文件不复制 Schema 文件，测试会用交接包 Schema 做字段面核对。
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any, Iterable, Mapping

SCHEMA_VERSION = "energy-canonical-plan/1.0"
FEATURE_DEFINITION_VERSION = "energy-features/1"
TARGET_VERSION = "energy-targets/1"
COST_VERSION = "energy-cost/1"
PROJECTION_VERSION = "energy-protected/1"
COMPILER_VERSION = "energy-compiler/1"
CANDIDATE_POOL_VERSION = "energy-candidates/1"

DIMENSIONS: tuple[str, ...] = (
    "tension", "information", "subject_motion", "camera_motion",
    "proximity", "cut_density", "speech_occupancy", "sound_stimulation",
    "emotional_intensity",
)
OPTIONAL_DIMENSIONS = ("emotional_intensity",)

#: 业务状态：与规范 §13.2 一一对应，不允许合并成一个 passed=True。
BUSINESS_STATUSES: tuple[str, ...] = (
    "PREPARATION_FAILED", "CAPABILITY_UNSUPPORTED", "CAPABILITY_UNVERIFIED",
    "TIME_PRECISION_UNSUPPORTED", "FEASIBLE_NOT_PROVEN_OPTIMAL", "FEASIBILITY_ONLY",
    "PROVEN_OPTIMAL_IN_FROZEN_POOL", "GAP_LIMIT_SATISFIED", "INFEASIBLE_IN_FROZEN_POOL",
    "SEARCH_INCOMPLETE", "MODEL_INVALID", "VALIDATION_FAILED",
)

VERDICTS: tuple[str, ...] = ("pass", "fail", "not_applicable", "unverified", "unsupported")


# --------------------------------------------------------------------------- hash
def canonical_json(value: Any) -> str:
    """稳定序列化：排序键、紧凑分隔、拒绝 NaN、保留 Unicode。"""
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False)


def canonical_hash(value: Any) -> str:
    return "sha256:" + hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def text_hash(text: str | None) -> str | None:
    if text is None:
        return None
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------- time
@dataclass(frozen=True)
class Timebase:
    """整数时间基准。帧率 P/Q 表示每秒 P/Q 帧时，一个帧长 = tps*Q/P ticks。"""
    ticks_per_second: int = 1000
    fps_numerator: int = 24
    fps_denominator: int = 1

    def __post_init__(self) -> None:
        if self.ticks_per_second <= 0 or self.fps_numerator <= 0 or self.fps_denominator <= 0:
            raise ValueError("timebase 三个分量都必须为正")

    @property
    def frame_ticks(self) -> Fraction:
        return Fraction(self.ticks_per_second * self.fps_denominator, self.fps_numerator)

    @property
    def frame_is_integral(self) -> bool:
        return self.frame_ticks.denominator == 1

    def to_dict(self) -> dict[str, int]:
        return {"ticks_per_second": self.ticks_per_second,
                "fps_numerator": self.fps_numerator,
                "fps_denominator": self.fps_denominator}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Timebase":
        return cls(int(data["ticks_per_second"]), int(data["fps_numerator"]),
                   int(data["fps_denominator"]))

    def seconds(self, ticks: int) -> Fraction:
        return Fraction(ticks, self.ticks_per_second)

    def ticks(self, seconds: float | Fraction) -> int:
        return int(round(Fraction(seconds) * self.ticks_per_second))

    def is_frame_aligned(self, ticks: int) -> bool:
        """只在帧长可整除时给出确定结论；否则调用方必须按 unverified 处理。"""
        if not self.frame_is_integral:
            return False
        return ticks % int(self.frame_ticks) == 0


def seconds_to_ticks(seconds: float | None, tps: int = 1000) -> tuple[int, float]:
    """秒 → ticks，并返回取整误差（秒）。不静默隐藏误差，由调用方决定是否在容差内。"""
    if seconds is None:
        return 0, 0.0
    exact = Fraction(str(seconds)) * tps
    ticks = int(round(exact))
    return ticks, float(abs(Fraction(ticks) - exact) / tps)


# --------------------------------------------------------------------------- feature
@dataclass(frozen=True)
class Feature:
    """known / unknown / not_applicable 三态。unknown 不得携带 0 值。"""
    state: str
    value: float | None = None
    confidence: float | None = None
    source: str = "director_inference"
    reason: str = ""
    definition_version: str = FEATURE_DEFINITION_VERSION
    unit: str = "normalized_0_1"

    def __post_init__(self) -> None:
        if self.state not in ("known", "unknown", "not_applicable"):
            raise ValueError(f"非法 Feature.state: {self.state!r}")
        if self.state == "known":
            if self.value is None or not (0.0 <= float(self.value) <= 1.0):
                raise ValueError("known Feature 必须有 0..1 的 value")
            if self.confidence is None or not (0.0 <= float(self.confidence) <= 1.0):
                raise ValueError("known Feature 必须有 0..1 的 confidence")
        else:
            if self.value is not None:
                raise ValueError("unknown/not_applicable 特征不得携带数值（未知不等于 0）")
            if not self.reason:
                raise ValueError("unknown/not_applicable 必须给出 reason")

    @classmethod
    def known(cls, value: float, *, confidence: float = 0.5, source: str = "director_inference",
              definition_version: str = FEATURE_DEFINITION_VERSION) -> "Feature":
        return cls("known", float(value), float(confidence), source=source,
                   definition_version=definition_version)

    @classmethod
    def unknown(cls, reason: str, *, source: str = "director_inference") -> "Feature":
        return cls("unknown", None, None, source=source, reason=reason)

    @classmethod
    def not_applicable(cls, reason: str, *, source: str = "director_inference") -> "Feature":
        return cls("not_applicable", None, None, source=source, reason=reason)

    def to_dict(self) -> dict[str, Any]:
        if self.state == "known":
            return {"state": "known", "value": round(float(self.value), 6),
                    "confidence": round(float(self.confidence), 6), "source": self.source,
                    "definition_version": self.definition_version, "unit": self.unit}
        return {"state": self.state, "reason": self.reason, "source": self.source,
                "definition_version": self.definition_version, "unit": self.unit}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Feature":
        if data["state"] == "known":
            return cls("known", float(data["value"]), float(data["confidence"]),
                       source=data["source"], definition_version=data["definition_version"],
                       unit=data.get("unit", "normalized_0_1"))
        return cls(data["state"], None, None, source=data["source"],
                   reason=data["reason"], definition_version=data["definition_version"],
                   unit=data.get("unit", "normalized_0_1"))


def feature_profile(**features: Feature) -> dict[str, Feature]:
    """补全八个必需维度：未提供的维度标 unknown（有理由），可选维度缺省不出现。"""
    out: dict[str, Feature] = {}
    for dim in DIMENSIONS:
        if dim in features:
            out[dim] = features[dim]
        elif dim in OPTIONAL_DIMENSIONS:
            continue
        else:
            out[dim] = Feature.unknown("未标注：该维度没有可用证据", source="unannotated")
    return out


def profile_to_dict(profile: Mapping[str, Feature]) -> dict[str, Any]:
    return {key: value.to_dict() for key, value in profile.items()}


def profile_from_dict(data: Mapping[str, Any]) -> dict[str, Feature]:
    return {key: Feature.from_dict(value) for key, value in data.items()}


def numeric(profile: Mapping[str, Feature], dim: str) -> float | None:
    """读取数值；unknown / not_applicable 一律返回 None —— 不允许被当作 0。"""
    feature = profile.get(dim)
    if feature is None or feature.state != "known":
        return None
    return float(feature.value)


# --------------------------------------------------------------------------- registries
@dataclass
class Entity:
    id: str
    kind: str
    name: str
    identity_facts: dict[str, Any] = field(default_factory=dict)
    source: str = "director_inference"

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "kind": self.kind, "name": self.name,
                "identity_facts": dict(self.identity_facts), "source": self.source}


@dataclass
class Asset:
    id: str
    kind: str
    entity_ids: list[str] = field(default_factory=list)
    content_hash: str = ""
    locator: str | None = None
    availability: str = "unverified"
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.kind not in ("image", "audio", "video", "other"):
            raise ValueError(f"非法 Asset.kind: {self.kind!r}")
        if self.availability not in ("available", "missing", "unverified", "synthetic_fixture"):
            raise ValueError(f"非法 Asset.availability: {self.availability!r}")

    def content_identity(self) -> dict[str, Any]:
        """内容身份与临时下载地址分开：locator 不进入内容身份。"""
        return {"id": self.id, "kind": self.kind, "entity_ids": list(self.entity_ids),
                "content_hash": self.content_hash, "availability": self.availability,
                "metadata": dict(self.metadata)}

    def to_dict(self) -> dict[str, Any]:
        return {**self.content_identity(), "locator": self.locator}


@dataclass
class Slot:
    """一个物理参考图槽位。

    规范 Schema 只允许单 ``role``；``roles`` 是内部扩展，用来表达「同一物理槽
    可以接受多个角色」（交接包小实例里的 ``{"id":"only_slot","roles":[...]}``）。
    它不是规范字段，**不写入** ``to_dict()``，因此不会污染 CanonicalPlan。
    """
    id: str
    role: str
    allowed_asset_types: list[str] = field(default_factory=lambda: ["image"])
    required: bool = False
    roles: tuple[str, ...] = ()

    def accepted_roles(self) -> tuple[str, ...]:
        return tuple(self.roles) if self.roles else (self.role,)

    def accepts(self, role: str, asset_type: str) -> bool:
        return role in self.accepted_roles() and asset_type in self.allowed_asset_types

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "role": self.role,
                "allowed_asset_types": list(self.allowed_asset_types),
                "required": bool(self.required)}


@dataclass
class CapabilityFlag:
    status: str
    evidence: str

    def __post_init__(self) -> None:
        if self.status not in ("supported", "unsupported", "unverified"):
            raise ValueError(f"非法能力状态: {self.status!r}")

    def to_dict(self) -> dict[str, Any]:
        return {"status": self.status, "evidence": self.evidence}


@dataclass
class TemplateSpec:
    """一个生成模板的时长域与能力。合法长度 = min + k*step（k≥0 且不超 max），
    若 allowed_durations_ticks 非空则还必须属于该集合。"""
    id: str
    minimum_ticks: int
    maximum_ticks: int
    step_ticks: int = 1
    allowed_durations_ticks: list[int] = field(default_factory=list)
    internal_cuts: CapabilityFlag = field(
        default_factory=lambda: CapabilityFlag("unverified", "未核验"))
    reference_layout: str = "unordered_reference_set"
    reference_capacity: int = 0
    slots: list[Slot] = field(default_factory=list)
    resolution: dict[str, Any] = field(default_factory=lambda: {"width": 1280, "height": 704})
    segment_cost: int = 0
    audio_generation: CapabilityFlag = field(
        default_factory=lambda: CapabilityFlag("unverified", "未核验"))

    def __post_init__(self) -> None:
        if self.minimum_ticks <= 0 or self.maximum_ticks < self.minimum_ticks:
            raise ValueError("模板时长域非法")
        if self.step_ticks <= 0:
            raise ValueError("模板步长必须为正")
        if self.reference_layout not in ("unordered_reference_set", "role_bound_slots"):
            raise ValueError("非法 reference_layout")

    def duration_allowed(self, length: int) -> bool:
        if not (self.minimum_ticks <= length <= self.maximum_ticks):
            return False
        if (length - self.minimum_ticks) % self.step_ticks:
            return False
        if self.allowed_durations_ticks and length not in self.allowed_durations_ticks:
            return False
        return True

    def legal_durations(self, lo: int = 0, hi: int | None = None) -> list[int]:
        hi = self.maximum_ticks if hi is None else min(hi, self.maximum_ticks)
        start = max(lo, self.minimum_ticks)
        found = [d for d in range(start, hi + 1)
                 if self.duration_allowed(d) and d % self.step_ticks == self.minimum_ticks % self.step_ticks]
        if self.allowed_durations_ticks:
            found = [d for d in found if d in self.allowed_durations_ticks]
        return found

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "minimum_ticks": self.minimum_ticks,
                "maximum_ticks": self.maximum_ticks, "step_ticks": self.step_ticks,
                "allowed_durations_ticks": list(self.allowed_durations_ticks),
                "internal_cuts": self.internal_cuts.to_dict(),
                "reference_layout": self.reference_layout,
                "reference_capacity": self.reference_capacity,
                "slots": [slot.to_dict() for slot in self.slots]}


@dataclass
class CapabilityProfile:
    id: str
    scope: str
    production_allowed: bool
    provider: str
    model: str
    adapter_version: str
    evidence: str
    templates: list[TemplateSpec]
    features: dict[str, CapabilityFlag] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.scope not in ("production_verified", "experimental", "synthetic_test_only"):
            raise ValueError(f"非法能力 scope: {self.scope!r}")

    def template(self, template_id: str) -> TemplateSpec:
        for item in self.templates:
            if item.id == template_id:
                return item
        raise KeyError(template_id)

    def flag(self, name: str) -> CapabilityFlag:
        return self.features.get(name, CapabilityFlag("unverified", "未在能力档案中声明"))

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "scope": self.scope,
                "production_allowed": bool(self.production_allowed),
                "provider": self.provider, "model": self.model,
                "adapter_version": self.adapter_version, "evidence": self.evidence,
                "templates": [t.to_dict() for t in self.templates],
                "features": {k: v.to_dict() for k, v in self.features.items()}}


# --------------------------------------------------------------------------- story
@dataclass
class StoryBeat:
    id: str
    order: int
    title: str
    required_event_ids: list[str] = field(default_factory=list)
    importance: float = 1.0
    # 以下为内部账本，不写入 CanonicalPlan
    intent: str = ""
    source: str = "director_inference"

    def __post_init__(self) -> None:
        if self.importance < 0:
            raise ValueError("importance 不得为负")

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "order": self.order, "title": self.title,
                "required_event_ids": list(self.required_event_ids),
                "importance": float(self.importance)}


@dataclass
class StoryInterval:
    story_id: str
    start_offset_ticks: int
    end_offset_ticks: int

    def __post_init__(self) -> None:
        if self.start_offset_ticks < 0 or self.end_offset_ticks <= self.start_offset_ticks:
            raise ValueError("story 区间必须为正长度且起点非负")

    def to_dict(self) -> dict[str, Any]:
        return {"story_id": self.story_id, "start_offset_ticks": self.start_offset_ticks,
                "end_offset_ticks": self.end_offset_ticks}


@dataclass
class PlanningUnit:
    id: str
    story_ids: list[str]
    start_ticks: int
    end_ticks: int
    story_intervals: list[StoryInterval]

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "story_ids": list(self.story_ids),
                "start_ticks": self.start_ticks, "end_ticks": self.end_ticks,
                "story_intervals": [i.to_dict() for i in self.story_intervals]}


# --------------------------------------------------------------------------- plan pieces
@dataclass
class EventMarker:
    event_id: str
    offset_ticks: int
    content_evidence: str

    def to_dict(self) -> dict[str, Any]:
        return {"event_id": self.event_id, "offset_ticks": self.offset_ticks,
                "content_evidence": self.content_evidence}


@dataclass
class ReferenceRequirement:
    asset_id: str
    entity_id: str | None
    role: str
    required: bool = True
    transform_version: str = "v1"

    def to_dict(self) -> dict[str, Any]:
        return {"asset_id": self.asset_id, "entity_id": self.entity_id, "role": self.role,
                "required": bool(self.required), "transform_version": self.transform_version}


@dataclass
class ReferenceBinding:
    asset_id: str
    entity_id: str | None
    slot_id: str
    role: str
    required: bool = True
    transform_version: str = "v1"

    def to_dict(self) -> dict[str, Any]:
        return {"asset_id": self.asset_id, "entity_id": self.entity_id, "slot_id": self.slot_id,
                "role": self.role, "required": bool(self.required),
                "transform_version": self.transform_version}


@dataclass
class VisibleShot:
    id: str
    unit_id: str
    candidate_id: str
    variant_id: str
    story_ids: list[str]
    start_ticks: int
    end_ticks: int
    description: str
    purpose_tags: list[str] = field(default_factory=list)
    covered_event_ids: list[str] = field(default_factory=list)
    event_markers: list[EventMarker] = field(default_factory=list)
    on_screen_entities: list[str] = field(default_factory=list)
    entry_state: dict[str, Any] = field(default_factory=dict)
    exit_state: dict[str, Any] = field(default_factory=dict)
    shot_size: str = "medium"
    camera_spec: dict[str, Any] = field(default_factory=lambda: {"type": "locked", "motion_intensity": 0.0})
    feature_profile: dict[str, Feature] = field(default_factory=dict)
    feature_keyframes: list[dict[str, Any]] = field(default_factory=list)
    identity_constraints: list[str] = field(default_factory=list)
    reference_requirements: list[ReferenceRequirement] = field(default_factory=list)
    audio_ids: list[str] = field(default_factory=list)
    generation_segment_id: str = ""
    editable_fields: list[str] = field(default_factory=lambda: ["description.surface_wording"])

    @property
    def duration_ticks(self) -> int:
        return self.end_ticks - self.start_ticks

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id, "unit_id": self.unit_id, "candidate_id": self.candidate_id,
            "variant_id": self.variant_id, "story_ids": list(self.story_ids),
            "start_ticks": self.start_ticks, "end_ticks": self.end_ticks,
            "description": self.description, "purpose_tags": list(self.purpose_tags),
            "covered_event_ids": list(self.covered_event_ids),
            "event_markers": [m.to_dict() for m in self.event_markers],
            "on_screen_entities": list(self.on_screen_entities),
            "entry_state": dict(self.entry_state), "exit_state": dict(self.exit_state),
            "shot_size": self.shot_size, "camera_spec": dict(self.camera_spec),
            "feature_profile": profile_to_dict(self.feature_profile),
            "feature_keyframes": [dict(k) for k in self.feature_keyframes],
            "identity_constraints": list(self.identity_constraints),
            "reference_requirements": [r.to_dict() for r in self.reference_requirements],
            "audio_ids": list(self.audio_ids),
            "generation_segment_id": self.generation_segment_id,
            "editable_fields": list(self.editable_fields),
        }


@dataclass
class GenerationSegment:
    id: str
    start_ticks: int
    end_ticks: int
    visible_shot_ids: list[str]
    template_id: str
    capability_profile_id: str
    resolution: dict[str, Any]
    reference_bindings: list[ReferenceBinding] = field(default_factory=list)
    reference_policy: str = "explicit"
    audio_strategy: str = "silent"
    compiler_version: str | None = None
    compiled_payload_hash: str | None = None

    def __post_init__(self) -> None:
        if self.reference_policy not in ("explicit", "none", "text_anchor"):
            raise ValueError("非法 reference_policy")
        if self.audio_strategy not in ("silent", "native", "external_mux"):
            raise ValueError("非法 audio_strategy")

    @property
    def duration_ticks(self) -> int:
        return self.end_ticks - self.start_ticks

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "start_ticks": self.start_ticks, "end_ticks": self.end_ticks,
                "visible_shot_ids": list(self.visible_shot_ids), "template_id": self.template_id,
                "capability_profile_id": self.capability_profile_id,
                "resolution": dict(self.resolution),
                "reference_bindings": [b.to_dict() for b in self.reference_bindings],
                "reference_policy": self.reference_policy,
                "audio_strategy": self.audio_strategy,
                "compiler_version": self.compiler_version,
                "compiled_payload_hash": self.compiled_payload_hash}


@dataclass
class AudioSpan:
    id: str
    track_id: str
    kind: str
    speaker_entity_id: str | None
    text_original: str | None
    text_hash: str | None
    source_asset_id: str | None
    sample_rate: int | None
    sample_count: int | None
    duration_evidence: str
    measured_duration_ticks: int | None
    estimated_duration_interval: dict[str, Any] | None
    anchor: dict[str, Any]
    start_ticks: int
    end_ticks: int
    cross_shot_policy: str = "allowed"
    cross_generation_policy: str = "external_mux"
    native_segment_id: str | None = None
    overlap_policy: str = "speech_overlaps_forbidden"
    lip_sync_required: bool = False

    def __post_init__(self) -> None:
        if self.kind not in ("dialogue", "voiceover", "music", "ambience", "effect"):
            raise ValueError(f"非法 AudioSpan.kind: {self.kind!r}")
        if self.duration_evidence not in ("measured", "estimated", "native_generation_pending",
                                          "synthetic_fixture"):
            raise ValueError(f"非法 duration_evidence: {self.duration_evidence!r}")
        if self.cross_shot_policy not in ("allowed", "forbidden"):
            raise ValueError("非法 cross_shot_policy")
        if self.cross_generation_policy not in ("external_mux", "single_native_segment",
                                                "verified_extension"):
            raise ValueError("非法 cross_generation_policy")

    @property
    def duration_ticks(self) -> int:
        return self.end_ticks - self.start_ticks

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "track_id": self.track_id, "kind": self.kind,
                "speaker_entity_id": self.speaker_entity_id,
                "text_original": self.text_original, "text_hash": self.text_hash,
                "source_asset_id": self.source_asset_id, "sample_rate": self.sample_rate,
                "sample_count": self.sample_count,
                "duration_evidence": self.duration_evidence,
                "measured_duration_ticks": self.measured_duration_ticks,
                "estimated_duration_interval": self.estimated_duration_interval,
                "anchor": dict(self.anchor), "start_ticks": self.start_ticks,
                "end_ticks": self.end_ticks, "cross_shot_policy": self.cross_shot_policy,
                "cross_generation_policy": self.cross_generation_policy,
                "native_segment_id": self.native_segment_id,
                "overlap_policy": self.overlap_policy,
                "lip_sync_required": bool(self.lip_sync_required)}


@dataclass
class Transition:
    id: str
    from_shot_id: str
    to_shot_id: str
    at_ticks: int
    kind: str = "hard_cut"
    overlap_ticks: int = 0
    inserted_ticks: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "from_shot_id": self.from_shot_id,
                "to_shot_id": self.to_shot_id, "kind": self.kind,
                "at_ticks": self.at_ticks, "overlap_ticks": self.overlap_ticks,
                "inserted_ticks": self.inserted_ticks}


@dataclass
class Constraint:
    id: str
    kind: str
    scope: str
    predicate: str
    value: Any
    source: str
    quote: str | None
    rationale: str
    relaxable: bool
    priority: int = 100
    evidence_status: str = "user_stated"

    def __post_init__(self) -> None:
        if self.kind not in ("hard", "soft", "assumption"):
            raise ValueError(f"非法 Constraint.kind: {self.kind!r}")
        if self.kind == "hard" and self.source.startswith("director_inference") and self.relaxable:
            raise ValueError("推测不得自动升级为用户硬要求后又可放宽")

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "kind": self.kind, "scope": self.scope,
                "predicate": self.predicate, "value": self.value, "source": self.source,
                "quote": self.quote, "rationale": self.rationale,
                "relaxable": bool(self.relaxable), "priority": int(self.priority),
                "evidence_status": self.evidence_status}


@dataclass
class TargetBand:
    start: float
    end: float
    lower: float
    upper: float
    weight: float = 1.0

    def __post_init__(self) -> None:
        if not (0.0 <= self.start < self.end):
            raise ValueError("目标 band 必须 start<end")
        if not (0.0 <= self.lower <= self.upper):
            raise ValueError("目标 band 必须 lower<=upper")

    def to_dict(self) -> dict[str, Any]:
        return {"start": self.start, "end": self.end, "lower": self.lower,
                "upper": self.upper, "weight": self.weight}


@dataclass
class Target:
    id: str
    scope_id: str
    dimension: str
    coordinate_system: str
    bands: list[TargetBand]
    source: str = "director_inference"
    rationale: str = ""
    definition_version: str = TARGET_VERSION
    optimization_role: str = "joint_objective"
    anchor_event_id: str | None = None
    interpolation: str = "piecewise_constant"

    def __post_init__(self) -> None:
        if self.dimension not in DIMENSIONS:
            raise ValueError(f"非法目标维度: {self.dimension!r}")
        if self.coordinate_system not in ("story_local", "unit_local", "absolute_time", "event_anchor"):
            raise ValueError(f"非法坐标: {self.coordinate_system!r}")
        if self.optimization_role not in ("joint_objective", "constraint", "report_only", "reranking"):
            raise ValueError("非法 optimization_role")
        if self.interpolation != "piecewise_constant":
            raise ValueError("首版只支持 piecewise_constant，线性曲线须先扩契约")
        if not self.bands:
            raise ValueError("Target 至少一个 band")

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "scope_id": self.scope_id, "dimension": self.dimension,
                "coordinate_system": self.coordinate_system,
                "anchor_event_id": self.anchor_event_id,
                "bands": [b.to_dict() for b in self.bands],
                "interpolation": self.interpolation, "source": self.source,
                "rationale": self.rationale, "definition_version": self.definition_version,
                "optimization_role": self.optimization_role}

    def band_at(self, progress: float) -> TargetBand | None:
        for band in self.bands:
            if band.start <= progress < band.end:
                return band
        return self.bands[-1] if progress >= self.bands[-1].end else None


@dataclass
class SolverResult:
    backend: str
    raw_status: str | None
    business_status: str
    objective_value: int | None
    best_objective_bound: float | None
    absolute_gap: float | None
    relative_gap: float | None
    scope: str
    solver_version: str | None = None
    configuration: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.business_status not in BUSINESS_STATUSES:
            raise ValueError(f"非法业务状态: {self.business_status!r}")

    def to_dict(self) -> dict[str, Any]:
        return {"backend": self.backend, "raw_status": self.raw_status,
                "business_status": self.business_status,
                "objective_value": self.objective_value,
                "best_objective_bound": self.best_objective_bound,
                "absolute_gap": self.absolute_gap, "relative_gap": self.relative_gap,
                "scope": self.scope, "solver_version": self.solver_version,
                "configuration": dict(self.configuration)}


@dataclass
class Assessment:
    check_id: str
    layer: str
    verdict: str
    evidence: str
    action: str | None = None

    def __post_init__(self) -> None:
        if self.layer not in ("plan", "execution", "compiled", "film"):
            raise ValueError(f"非法验收层: {self.layer!r}")
        if self.verdict not in VERDICTS:
            raise ValueError(f"非法 verdict: {self.verdict!r}")

    def to_dict(self) -> dict[str, Any]:
        return {"check_id": self.check_id, "layer": self.layer,
                "verdict": self.verdict, "evidence": self.evidence, "action": self.action}


@dataclass
class Provenance:
    request_snapshot: dict[str, Any]
    input_hashes: dict[str, str]
    feature_definition_version: str = FEATURE_DEFINITION_VERSION
    target_version: str = TARGET_VERSION
    candidate_pool_version: str = CANDIDATE_POOL_VERSION
    cost_version: str = COST_VERSION
    hash_projection_version: str = PROJECTION_VERSION
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"request_snapshot": dict(self.request_snapshot),
                "input_hashes": dict(self.input_hashes),
                "feature_definition_version": self.feature_definition_version,
                "target_version": self.target_version,
                "candidate_pool_version": self.candidate_pool_version,
                "cost_version": self.cost_version,
                "hash_projection_version": self.hash_projection_version,
                "notes": list(self.notes)}


# --------------------------------------------------------------------------- plan
_PROTECTED_FIELDS = (
    "schema_version", "plan_id", "revision", "comparison_group_id", "mode", "is_synthetic",
    "request_id", "timebase", "requested_duration_ticks", "duration_ticks", "entities",
    "assets", "capability_profiles", "story_beats", "planning_units", "chosen_variants",
    "visible_shots", "generation_segments", "audio_spans", "transitions", "constraints",
    "targets",
)


def protected_projection(plan: Mapping[str, Any]) -> dict[str, Any]:
    """与交接包 contract_check.py 相同的显式白名单投影。

    排除：protected_hash 自身、execution_manifest、编译后 payload hash、运行日志、
    评估结果、临时 URL、展示性说明。editable_fields 属于冻结权限，保留在投影内。
    """
    result = {key: json.loads(json.dumps(plan[key], ensure_ascii=False))
              for key in _PROTECTED_FIELDS}
    for asset in result["assets"]:
        asset.pop("locator", None)
    for shot in result["visible_shots"]:
        shot.pop("description", None)
    for segment in result["generation_segments"]:
        segment.pop("compiler_version", None)
        segment.pop("compiled_payload_hash", None)
    result["frozen_versions"] = {
        key: json.loads(json.dumps(plan["provenance"][key], ensure_ascii=False))
        for key in ("input_hashes", "feature_definition_version", "target_version",
                    "candidate_pool_version", "cost_version", "hash_projection_version")
    }
    return result


@dataclass
class CanonicalPlan:
    plan_id: str
    request_id: str
    mode: str
    timebase: Timebase
    requested_duration_ticks: int
    duration_ticks: int
    entities: list[Entity]
    assets: list[Asset]
    capability_profiles: list[CapabilityProfile]
    story_beats: list[StoryBeat]
    planning_units: list[PlanningUnit]
    chosen_variants: list[dict[str, Any]]
    visible_shots: list[VisibleShot]
    generation_segments: list[GenerationSegment]
    audio_spans: list[AudioSpan]
    transitions: list[Transition]
    constraints: list[Constraint]
    targets: list[Target]
    solver_result: SolverResult
    assessments: list[Assessment]
    provenance: Provenance
    revision: int = 1
    comparison_group_id: str | None = None
    is_synthetic: bool = False
    label: str = "energy plan"
    execution_manifest: dict[str, Any] = field(
        default_factory=lambda: {"state": "uncompiled", "render_admission": "blocked",
                                 "blockers": ["not_compiled"], "payloads": []})

    def __post_init__(self) -> None:
        if self.mode not in ("off", "shadow", "assist", "active"):
            raise ValueError(f"非法 mode: {self.mode!r}")
        if self.duration_ticks <= 0:
            raise ValueError("duration_ticks 必须为正")

    @property
    def protected_hash(self) -> str:
        return canonical_hash(protected_projection(self.to_dict(include_hash=False)))

    def to_dict(self, *, include_hash: bool = True) -> dict[str, Any]:
        data: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION, "plan_id": self.plan_id,
            "revision": self.revision, "comparison_group_id": self.comparison_group_id,
            "mode": self.mode, "request_id": self.request_id,
            "is_synthetic": bool(self.is_synthetic), "label": self.label,
            "timebase": self.timebase.to_dict(),
            "requested_duration_ticks": self.requested_duration_ticks,
            "duration_ticks": self.duration_ticks,
            "entities": [e.to_dict() for e in self.entities],
            "assets": [a.to_dict() for a in self.assets],
            "capability_profiles": [c.to_dict() for c in self.capability_profiles],
            "story_beats": [s.to_dict() for s in self.story_beats],
            "planning_units": [u.to_dict() for u in self.planning_units],
            "chosen_variants": [dict(v) for v in self.chosen_variants],
            "visible_shots": [s.to_dict() for s in self.visible_shots],
            "generation_segments": [s.to_dict() for s in self.generation_segments],
            "audio_spans": [a.to_dict() for a in self.audio_spans],
            "transitions": [t.to_dict() for t in self.transitions],
            "constraints": [c.to_dict() for c in self.constraints],
            "targets": [t.to_dict() for t in self.targets],
            "solver_result": self.solver_result.to_dict(),
            "assessments": [a.to_dict() for a in self.assessments],
            "provenance": self.provenance.to_dict(),
            "execution_manifest": json.loads(json.dumps(self.execution_manifest, ensure_ascii=False)),
        }
        data["protected_hash"] = self.protected_hash if include_hash else None
        return data

    def shots(self, ids: Iterable[str]) -> list[VisibleShot]:
        index = {shot.id: shot for shot in self.visible_shots}
        return [index[i] for i in ids]


def index_by_id(items: Iterable[Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for item in items:
        key = item["id"] if isinstance(item, Mapping) else item.id
        if key in out:
            raise ValueError(f"重复 ID: {key}")
        out[key] = item
    return out
