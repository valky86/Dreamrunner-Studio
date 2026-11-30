"""director-plus 两入口的适配层：请求级模式路由、基线→冻结问题、计划→成片镜头。

off     不调用 energy，返回 None，原链路原结果；
shadow  先深拷贝，再分析；不替换 shots / cast / 图槽 / 模板，也不派发视频任务；
assist  产出修订计划与差异，由调用方显式采纳；
active  energy 决定最终结构，下游只读同一份 CanonicalPlan。

两个入口（onepass.run_case / DirectorPlus.plan）共用这里的映射，
差异只体现在显式输入上（例如 onepass 有 energy/curve，DirectorPlus 有 quota/craft）。
"""
from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Sequence

from .capabilities import CapabilityProfile, director_plus_capability, validate_capability
from .candidates import (Candidate, CandidateBudget, duration_variants, story_intervals_for,
                         validate_candidate)
from .compiler_contract import CompiledManifest, compile_plan, execution_manifest
from .constraints import ConstraintSet, check_hard_constraints, from_intent
from .costs import CostModel, missing_annotation_dims
from .problem import (AudioRequirement, BindingRequirement, Problem, ShotSpec, Unit, Variant)
from .solver import SolveConfig, SolveOutcome, Solution, solve
from .targets import freeze_hash
from .types import (CANDIDATE_POOL_VERSION, COST_VERSION, PROJECTION_VERSION, Assessment,
                    Asset, AudioSpan, CanonicalPlan, Constraint, Entity, EventMarker, Feature,
                    GenerationSegment, PlanningUnit, Provenance, ReferenceBinding,
                    ReferenceRequirement, StoryBeat, Target, TargetBand, Timebase, Transition,
                    VisibleShot, canonical_hash, feature_profile, text_hash)
from .validate import validate_solution

MODES = ("off", "shadow", "assist", "active")
TPS = 1000
FPS = (24, 1)

SHOT_SIZES = ("extreme_wide", "wide", "medium", "medium_close", "close", "extreme_close")
_SIZE_WORDS: tuple[tuple[tuple[str, ...], int], ...] = (
    (("extreme wide", "very wide", "establishing"), 0),
    (("wide", "long shot", "full shot", "远景", "全景"), 1),
    (("medium close", "cowboy", "中景"), 3),
    (("close-up", "close up", "close", "近景", "特写"), 4),
    (("extreme close", "macro", "detail", "大特写", "细节"), 5),
    (("medium", "mid shot"), 2),
)
_CAMERA_MOTION = (
    (("locked", "static", "tripod", "fixed", "固定"), 0.03),
    (("slow_push", "slow push", "push-in", "dolly in", "缓慢推"), 0.28),
    (("push", "pull", "dolly", "zoom", "推", "拉"), 0.4),
    (("pan", "tilt", "摇"), 0.45),
    (("track", "follow", "tracking", "跟"), 0.55),
    (("handheld", "手持"), 0.68),
    (("orbit", "crane", "环绕"), 0.75),
    (("whip", "crash", "rapid", "高速"), 0.9),
)


# --------------------------------------------------------------------------- data
@dataclass
class SubShot:
    index: int
    start_s: float
    duration_s: float
    shot_size: str = "medium"
    lens: str = ""
    action: str = ""


@dataclass
class NormalizedShot:
    index: int
    title: str
    duration_s: float
    prompt: str
    camera: str = ""
    template: str = "gen_video"
    refs: list[str] = field(default_factory=list)
    cast: list[str] = field(default_factory=list)
    section: str = ""
    energy: float = 0.45
    speed: float = 1.0
    sub_shots: list[SubShot] = field(default_factory=list)
    dialogue: list[str] = field(default_factory=list)
    start_s: float = 0.0

    @property
    def duration_ticks(self) -> int:
        return int(round(self.duration_s * TPS))


@dataclass
class EnergyRequest:
    request_id: str
    entry: str
    mode: str
    brief: dict[str, Any]
    shots: list[NormalizedShot]
    cast: list[dict[str, Any]] = field(default_factory=list)
    intent: Any = None
    profile_id: str = "neutral"
    allow_experimental: bool = False
    experiment_id: str | None = None
    budget: CandidateBudget = field(default_factory=CandidateBudget)
    solver: SolveConfig = field(default_factory=SolveConfig)
    fallback_policy: str = "stop"
    notes: list[str] = field(default_factory=list)
    artifacts_dir: str | None = None


@dataclass
class EnergyOutcome:
    mode: str
    status: str                      # off / analyzed / proposed / applied / blocked
    report: dict[str, Any]
    plan: CanonicalPlan | None = None
    manifest: CompiledManifest | None = None
    shots: list[dict[str, Any]] | None = None
    blockers: list[str] = field(default_factory=list)
    diff: dict[str, Any] = field(default_factory=dict)
    prepared: Any = None             # Prepared（冻结问题、候选、目标），供产物落盘

    @property
    def applied(self) -> bool:
        return self.status == "applied"


def resolve_mode(config_mode: str | None, request_mode: str | None) -> str:
    """请求级 mode 优先。运行中改全局配置不影响已开始的任务解释方式。"""
    mode = (request_mode or config_mode or "off").strip().lower()
    if mode not in MODES:
        raise ValueError(f"未知 energy mode: {mode!r}（只允许 {MODES}）")
    return mode


# --------------------------------------------------------------------------- normalize
def _sub_shots_from(shot: Mapping[str, Any], duration: float) -> list[SubShot]:
    raw = shot.get("sub_shots") or shot.get("cuts") or []
    out: list[SubShot] = []
    for index, item in enumerate(raw):
        start = float(item.get("start_s") or 0.0)
        length = float(item.get("duration_s") or 0.0)
        if length <= 0:
            pair = re.findall(r"(\d+(?:\.\d+)?)", str(item.get("timing") or ""))
            if len(pair) >= 2:
                start, end = float(pair[0]), float(pair[1])
                length = max(0.1, end - start)
        if length <= 0:
            length = max(0.1, duration / max(1, len(raw)))
        out.append(SubShot(index=index + 1, start_s=start, duration_s=length,
                           shot_size=str(item.get("shot_size") or ""),
                           lens=str(item.get("lens") or ""),
                           action=str(item.get("action") or item.get("intent") or "")))
    if not out:
        out = [SubShot(1, 0.0, duration, "", "", str(shot.get("intent") or ""))]
    return out


def normalize_director_plus_shots(shots: Sequence[Mapping[str, Any]]) -> list[NormalizedShot]:
    out: list[NormalizedShot] = []
    cursor = 0.0
    for index, shot in enumerate(shots):
        duration = float(shot.get("duration_s") or 5.0)
        generation = shot.get("generation") or {}
        settings = generation.get("settings") or {}
        out.append(NormalizedShot(
            index=index, title=str(shot.get("title") or f"段 {index + 1}"),
            duration_s=duration, prompt=str(settings.get("prompt") or ""),
            camera=str(shot.get("camera") or ""),
            template=str(generation.get("template") or "gen_video"),
            refs=[str(r) for r in (settings.get("refs") or [])],
            cast=[str(c) for c in (shot.get("cast") or [])],
            section=str(shot.get("section") or ""),
            dialogue=[str(d.get("text") if isinstance(d, dict) else d)
                      for d in (shot.get("dialogue") or [])],
            sub_shots=_sub_shots_from(shot, duration), start_s=cursor))
        cursor += duration
    return out


def normalize_onepass_segments(segments: Sequence[Mapping[str, Any]]) -> list[NormalizedShot]:
    out: list[NormalizedShot] = []
    for index, seg in enumerate(segments):
        duration = float(seg.get("duration_s") or 5.0)
        cuts = seg.get("cuts") or []
        subs = [SubShot(index=i + 1, start_s=float(c.get("start_s") or 0.0),
                        duration_s=float(c.get("duration_s") or duration / max(1, len(cuts))),
                        lens=str(c.get("lens") or ""))
                for i, c in enumerate(cuts)] or [SubShot(1, 0.0, duration)]
        # onepass 的每个 cut 只有镜头信息，没有独立文本：整段 prompt 描述全部切点。
        # 因此把“段”作为一个可见镜，切点数单独记账（见 integration_inventory.md）。
        out.append(NormalizedShot(
            index=index, title=str(seg.get("title") or f"段 {index + 1}"),
            duration_s=duration, prompt=str(seg.get("prompt") or ""),
            camera=str(seg.get("camera") or ""),
            template="fl2v" if seg.get("fl2v") else ("r2v" if seg.get("refs") else "gen_video"),
            refs=[str(r) for r in (seg.get("refs") or [])],
            cast=[str(c) for c in (seg.get("cast") or [])],
            section=str(seg.get("section") or ""),
            energy=float(seg.get("energy") or 0.45), speed=float(seg.get("speed") or 1.0),
            dialogue=[str(d.get("text") if isinstance(d, dict) else d)
                      for d in (seg.get("dialogue") or [])],
            sub_shots=subs, start_s=float(seg.get("start_s") or 0.0)))
    return out


# --------------------------------------------------------------------------- estimates
def shot_size_of(text: str) -> str:
    lowered = (text or "").lower()
    for words, rank in _SIZE_WORDS:
        if any(word in lowered for word in words):
            return SHOT_SIZES[rank]
    return "medium"


def camera_motion_of(text: str) -> float:
    lowered = (text or "").lower()
    for words, value in _CAMERA_MOTION:
        if any(word in lowered for word in words):
            return value
    return 0.25


def _camera_type(text: str) -> str:
    lowered = (text or "").lower()
    for name in ("locked", "track", "push", "pull", "pan", "tilt", "orbit", "handheld"):
        if name in lowered:
            return name
    for words, _value in _CAMERA_MOTION:
        if any(word in lowered for word in words):
            return words[0].replace(" ", "_")
    return "locked"


def _size_rank(size: str) -> int:
    return SHOT_SIZES.index(size) if size in SHOT_SIZES else 2


def estimate_profile(shot: NormalizedShot, sub: SubShot | None = None) -> dict[str, Feature]:
    """用结构化字段推导初值。来源与置信度如实标注；推不出的维度保持 unknown。"""
    size = sub.shot_size if (sub and sub.shot_size in SHOT_SIZES) else shot_size_of(
        f"{shot.camera} {shot.title}")
    proximity = _size_rank(size) / (len(SHOT_SIZES) - 1)
    motion = camera_motion_of(f"{shot.camera} {shot.title}")
    tension = max(0.0, min(1.0, float(shot.energy)))
    return feature_profile(
        tension=Feature.known(tension, confidence=0.45, source="baseline:energy"),
        proximity=Feature.known(proximity, confidence=0.6, source=f"structured:shot_size={size}"),
        camera_motion=Feature.known(motion, confidence=0.6, source="structured:camera_text"),
        subject_motion=Feature.unknown("没有主体动作标注；摄影机运动不能代替", source="unannotated"),
        information=Feature.unknown("未统计新增事实数量", source="unannotated"),
        sound_stimulation=Feature.unknown("声音设计未量化", source="unannotated"),
        cut_density=Feature.unknown("依赖全片切点，选定后派生", source="derived_later"),
        speech_occupancy=Feature.unknown("依赖音轨并集，选定后派生", source="derived_later"),
    )


def estimate_speech_ticks(lines: Sequence[str]) -> tuple[int, dict[str, Any]]:
    """文本阶段的上界估计。不是实测；正式生成前应回填 TTS 长度。"""
    text = " ".join(lines)
    chinese = len(re.findall(r"[\u4e00-\u9fff]", text))
    words = len(re.findall(r"[A-Za-z']+", text))
    seconds = chinese / 4.0 + words / 2.6
    upper = max(1.0, seconds * 1.25)
    return int(round(upper * TPS)), {"policy": "upper_bound(chinese/4.0 + words/2.6)*1.25",
                                     "chinese_chars": chinese, "words": words,
                                     "estimate_s": round(seconds, 2), "upper_s": round(upper, 2)}


# --------------------------------------------------------------------------- problem
@dataclass
class Prepared:
    problem: Problem
    plan_units: list[PlanningUnit]
    entities: list[Entity]
    assets: list[Asset]
    story_beats: list[StoryBeat]
    constraints: list[Constraint]
    targets: list[Target]
    audio: list[AudioSpan]
    candidate_report: dict[str, Any]
    notes: list[str] = field(default_factory=list)
    baseline_cost: int = 0


def _slug(name: str) -> str:
    return re.sub(r"[^0-9A-Za-z_]+", "_", name).strip("_") or "x"


def _assets_and_bindings(request: EnergyRequest) -> tuple[list[Entity], list[Asset],
                                                          dict[str, BindingRequirement]]:
    entities: list[Entity] = []
    assets: list[Asset] = []
    bindings: dict[str, BindingRequirement] = {}
    cast_by_name = {str(c.get("name") or ""): c for c in request.cast}
    seen: set[str] = set()
    for shot in request.shots:
        names = list(dict.fromkeys([*shot.cast, *shot.refs]))
        for name in names:
            if not name or name == "Place":
                continue
            entity_id = f"E_{_slug(name)}"
            if entity_id not in seen:
                member = cast_by_name.get(name, {})
                role = str(member.get("role") or "")
                kind = "product" if role in ("product", "item", "vehicle") else "person"
                entities.append(Entity(entity_id, kind, name,
                                       {"description": str(member.get("description") or ""),
                                        "role": role}, "cast"))
                seen.add(entity_id)
            if name in shot.refs:
                asset_id = f"A_{_slug(name)}"
                if not any(a.id == asset_id for a in assets):
                    member = cast_by_name.get(name, {})
                    locator = str(member.get("master") or "") or None
                    content = str(member.get("description") or name)
                    assets.append(Asset(asset_id, "image", [entity_id],
                                        canonical_hash({"cast": content}), locator,
                                        "available" if locator else "unverified",
                                        {"source": "cast.master" if locator else "cast_without_image"}))
                binding_id = f"b_{_slug(name)}"
                if binding_id not in bindings:
                    bindings[binding_id] = BindingRequirement(binding_id, asset_id, entity_id,
                                                              "identity_reference", True, "image")
    return entities, assets, bindings


def _template_for(shot: NormalizedShot, profile: CapabilityProfile) -> str:
    return shot.template if shot.template in {t.id for t in profile.templates} else "gen_video"


def _flag(intent: Any, name: str) -> bool:
    if intent is None:
        return False
    try:
        return bool(getattr(intent, name))
    except Exception:  # noqa: BLE001
        return False


def prepare(request: EnergyRequest, *, capability: CapabilityProfile | None = None,
            cost_model: CostModel | None = None) -> Prepared:
    """把基线镜头冻结成 Problem。不做 active 写入，也不调用 LLM。"""
    profile = capability or director_plus_capability()
    notes = list(request.notes)
    issues = validate_capability(profile)
    if issues:
        notes.append("能力档案自检：" + "；".join(issues[:4]))
    timebase = Timebase(TPS, *FPS)
    total_ticks = sum(shot.duration_ticks for shot in request.shots)
    requested = int(round(float(request.brief.get("duration_s") or total_ticks / TPS) * TPS))

    entities, assets, bindings = _assets_and_bindings(request)
    constraint_set: ConstraintSet = from_intent(request.intent) if request.intent is not None else ConstraintSet()
    targets: list[Target] = []
    story_beats: list[StoryBeat] = []
    plan_units: list[PlanningUnit] = []
    units: list[Unit] = []
    audio_requirements: list[AudioRequirement] = []
    audio_spans: list[AudioSpan] = []
    rejected: list[dict[str, str]] = []
    cursor = 0
    variant_total = 0

    for index, shot in enumerate(request.shots):
        unit_id = f"U{index + 1}"
        story_id = f"B{index + 1}"
        template_id = _template_for(shot, profile)
        sub_shots = shot.sub_shots or [SubShot(1, 0.0, shot.duration_s)]
        # 可见镜：DirectorPlus 的 sub_shot 有独立动作文本；onepass 没有，退化为整段一镜
        has_text = any(s.action.strip() for s in sub_shots)
        visible = sub_shots if has_text else [
            SubShot(1, 0.0, shot.duration_s,
                    sub_shots[0].shot_size if sub_shots else "", 
                    sub_shots[0].lens if sub_shots else "", shot.prompt or shot.title)]
        specs: list[ShotSpec] = []
        events: list[str] = []
        for sub_index, sub in enumerate(visible):
            duration_ticks = max(1, int(round(sub.duration_s * TPS)))
            event_id = f"{story_id}:beat{sub_index + 1}"
            events.append(event_id)
            description = (sub.action or shot.prompt or shot.title).strip()
            specs.append(ShotSpec(
                id=f"s{sub_index + 1}", duration_ticks=duration_ticks, description=description,
                allowed_templates=(template_id,),
                binding_ids=tuple(f"b_{_slug(n)}" for n in dict.fromkeys(shot.refs) if n and n != "Place"),
                on_screen_entities=tuple(f"E_{_slug(n)}" for n in dict.fromkeys(shot.cast) if n and n != "Place"),
                covered_event_ids=(event_id,),
                event_markers=(EventMarker(event_id, 0, description[:80] or "declared"),),
                story_ids=(story_id,),
                shot_size=sub.shot_size if sub.shot_size in SHOT_SIZES else shot_size_of(
                    f"{shot.camera} {shot.title}"),
                camera_type=_camera_type(shot.camera),
                camera_motion=camera_motion_of(shot.camera),
                feature_profile=estimate_profile(shot, sub),
                source="baseline",
            ))
        story_beats.append(StoryBeat(story_id, index, shot.title, events, 1.0,
                                     intent=shot.section, source="baseline:segment"))
        unit_total = sum(spec.duration_ticks for spec in specs)
        intervals = story_intervals_for(unit_id, specs, (story_id,))
        base_variant = Variant(f"{unit_id}-baseline", unit_id, f"C{index + 1}-baseline",
                               tuple(specs), intervals, 0, "baseline",
                               f"{CANDIDATE_POOL_VERSION}:baseline")
        candidate = Candidate(f"C{index + 1}-baseline", unit_id, (story_id,), tuple(specs),
                              "保留现用版拍法", "baseline", tuple(events))
        for issue in validate_candidate(candidate, {story_id: events}):
            rejected.append({"candidate": candidate.id, "issue": issue})
        legal = [d for d in range(int(0.5 * TPS),
                                  max(int(0.5 * TPS) + 1, int(min(9.5, unit_total / TPS) * TPS)) + 1,
                                  int(0.1 * TPS))]
        if not legal:
            legal = [max(1, unit_total // max(1, len(specs)))]
        variants: list[Variant] = [base_variant]
        for variant_index, durations in enumerate(
                duration_variants(specs, unit_total, legal,
                                  budget=max(1, request.budget.variant_budget))):
            if durations == tuple(s.duration_ticks for s in specs):
                continue
            variants.append(Variant(
                f"{unit_id}-r{variant_index + 1}", unit_id, f"C{index + 1}-retime{variant_index + 1}",
                tuple(s.clone_with_duration(d) for s, d in zip(specs, durations)),
                story_intervals_for(unit_id, tuple(s.clone_with_duration(d) for s, d in zip(specs, durations)), (story_id,)),
                0, "retime", f"{CANDIDATE_POOL_VERSION}:r{variant_index + 1}"))
        variants = variants[: max(1, request.budget.variant_budget)]
        variant_total += len(variants)
        units.append(Unit(unit_id, (story_id,), tuple(variants), shot.title))
        plan_units.append(PlanningUnit(unit_id, [story_id], cursor, cursor + unit_total,
                                       list(base_variant.story_intervals)))
        targets.extend(_targets_for(story_id, specs))
        for line_index, line in enumerate(shot.dialogue):
            if not line.strip():
                continue
            ticks, meta = estimate_speech_ticks([line])
            audio_id = f"A{index + 1}-{line_index + 1}"
            if ticks > unit_total:
                notes.append(f"{audio_id}: 估计台词 {meta['upper_s']}s 超过本段 "
                             f"{unit_total / TPS:.2f}s；需要新计划或改台词，不能截尾")
            audio_requirements.append(AudioRequirement(
                audio_id, "dialogue", cursor, ticks, "external_mux",
                text_original=line, duration_evidence="estimated"))
            audio_spans.append(AudioSpan(
                id=audio_id, track_id="dialogue", kind="dialogue", speaker_entity_id=None,
                text_original=line, text_hash=text_hash(line), source_asset_id=None,
                sample_rate=None, sample_count=None, duration_evidence="estimated",
                measured_duration_ticks=None,
                estimated_duration_interval={"lower_ticks": int(ticks / 1.25),
                                             "upper_ticks": ticks, "policy": meta["policy"]},
                anchor={"kind": "scene_start", "offset_ticks": 0},
                start_ticks=cursor, end_ticks=cursor + ticks,
                cross_shot_policy="allowed", cross_generation_policy="external_mux",
                overlap_policy="speech_overlaps_forbidden"))
        cursor += unit_total

    if cursor != requested:
        notes.append(f"块时长合计 {cursor} ticks ≠ 请求 {requested} ticks："
                     f"保留原始请求与差值，由硬条件检查报告，不把残差塞给最后一镜")

    model = cost_model or CostModel()
    # 段成本到目标值的换算：1 次生成按 weights.generation 个成本单位计价，
    # 再乘量化尺度，才能和已量化的变体成本（×1000）同尺度比较。
    segment_multiplier = float(model.weights.generation) * model.scale

    problem = Problem(
        problem_id=f"{request.request_id}-frozen",
        timebase=timebase, duration_ticks=cursor, requested_duration_ticks=requested,
        units=tuple(units), templates={t.id: t for t in profile.templates},
        capability_profile_id=profile.id, bindings=bindings,
        audio=tuple(audio_requirements), initial_state={},
        no_dialogue=_flag(request.intent, "no_dialogue"),
        no_speech=_flag(request.intent, "no_speech"), external_audio_mux=True,
        template_order=tuple(t.id for t in profile.templates),
        importance={beat.id: beat.importance for beat in story_beats},
        segment_cost_multiplier=segment_multiplier,
        target_hash=freeze_hash(targets),
        constraint_hash=canonical_hash(constraint_set.to_list()),
        notes=notes,
        metadata={"required_event_ids": sorted({e for b in story_beats for e in b.required_event_ids}),
                  "entry": request.entry, "mode": request.mode},
    )
    prepared = Prepared(problem, plan_units, entities, assets, story_beats,
                        constraint_set.items, targets, audio_spans,
                        {"candidates": len(units), "variants": variant_total,
                         "rejected": rejected,
                         "diversity": "ok" if all(len(u.variants) > 1 for u in units) else "limited"},
                        notes)
    _price_variants(prepared, model, request)
    return prepared


def _targets_for(story_id: str, specs: Sequence[ShotSpec]) -> list[Target]:
    """以基线表达为锚的目标：tension / camera_motion / proximity。

    来源标为 baseline_assumption：它约束“不要因为重排而偏离现用版意图”，
    不是用户明确要求，也不是审美结论。
    """
    out: list[Target] = []
    for dim, band in (("tension", 0.15), ("camera_motion", 0.2), ("proximity", 0.2)):
        values = [f.value for s in specs for f in [s.feature_profile.get(dim)]
                  if f is not None and f.state == "known"]
        if not values:
            continue
        center = sum(values) / len(values)
        out.append(Target(id=f"T_{story_id}_{dim}", scope_id=story_id, dimension=dim,
                          coordinate_system="story_local",
                          bands=[TargetBand(0.0, 1.0, max(0.0, center - band),
                                            min(1.0, center + band), 1.0)],
                          source="baseline_assumption",
                          rationale=f"以 baseline 的 {dim} 为锚，允许 ±{band}；"
                                    f"来源是现用版计划字段，不是用户要求",
                          optimization_role="joint_objective"))
    return out


def _price_variants(prepared: Prepared, model: CostModel, request: EnergyRequest) -> None:
    problem = prepared.problem
    for unit in problem.units:
        for variant in unit.variants:
            value, _breakdown = model.variant_cost(problem, variant, prepared.targets)
            variant.cost = value
        baseline = next(v for v in unit.variants if v.source == "baseline")
        prepared.baseline_cost += baseline.cost
    transitions: dict[tuple[str, str], int] = {}
    incompatible: list[dict[str, str]] = []
    for left, right in zip(problem.units, problem.units[1:]):
        for lv in left.variants:
            for rv in right.variants:
                value, _ = model.transition_cost(lv, rv)
                ok, reason = CostModel.state_compatible(lv, rv)
                if not ok:
                    incompatible.append({"edge": f"{lv.id}->{rv.id}", "reason": reason})
                    transitions[(lv.id, rv.id)] = 10 ** 6
                elif value:
                    transitions[(lv.id, rv.id)] = value
    problem.transition_costs = transitions
    prepared.candidate_report["incompatible_edges"] = incompatible[:20]
    prepared.notes.append(
        f"成本版本 {model.version}；权重 {model.weights.to_dict()}；"
        f"目标 {len(prepared.targets)} 条（baseline_assumption）")


# --------------------------------------------------------------------------- plan
def build_plan(request: EnergyRequest, prepared: Prepared, outcome: SolveOutcome,
               profile: CapabilityProfile, *, plan_id: str | None = None) -> CanonicalPlan:
    solution = outcome.solution
    if solution is None:
        raise ValueError("没有可行解，不能构建 CanonicalPlan")
    shots: list[VisibleShot] = []
    for placed in solution.shots:
        segment_id = next((g.id for g in solution.segments if placed.id in g.shot_ids), "")
        shot = placed.shot
        shots.append(VisibleShot(
            id=placed.id, unit_id=placed.unit_id, candidate_id=placed.candidate_id,
            variant_id=placed.variant_id, story_ids=list(shot.story_ids),
            start_ticks=placed.start_ticks, end_ticks=placed.end_ticks,
            description=shot.description, purpose_tags=list(shot.purpose_tags),
            covered_event_ids=list(shot.covered_event_ids),
            event_markers=list(shot.event_markers),
            on_screen_entities=list(shot.on_screen_entities),
            entry_state={}, exit_state={},
            shot_size=shot.shot_size,
            camera_spec={"type": shot.camera_type,
                         "motion_intensity": float(shot.camera_motion or 0.0)},
            feature_profile=shot.feature_profile,
            identity_constraints=[],
            reference_requirements=[
                ReferenceRequirement(prepared.problem.bindings[b].asset_id,
                                     prepared.problem.bindings[b].entity_id,
                                     prepared.problem.bindings[b].role, True, "v1")
                for b in shot.binding_ids if b in prepared.problem.bindings],
            audio_ids=[a.id for a in prepared.audio
                       if a.start_ticks < placed.end_ticks and placed.start_ticks < a.end_ticks],
            generation_segment_id=segment_id,
            editable_fields=["description.surface_wording"],
        ))
    segments: list[GenerationSegment] = []
    for group in solution.segments:
        template = profile.template(group.template_id)
        segments.append(GenerationSegment(
            id=group.id, start_ticks=group.start_ticks, end_ticks=group.end_ticks,
            visible_shot_ids=list(group.shot_ids), template_id=group.template_id,
            capability_profile_id=profile.id, resolution=dict(template.resolution),
            reference_bindings=[
                ReferenceBinding(prepared.problem.bindings[b].asset_id,
                                 prepared.problem.bindings[b].entity_id, slot,
                                 prepared.problem.bindings[b].role, True, "v1")
                for b, slot in group.bindings.items() if b in prepared.problem.bindings],
            reference_policy="explicit" if group.bindings else "none",
            audio_strategy="external_mux" if any(
                a.kind in ("dialogue", "voiceover") for a in prepared.audio) else "silent"))
    transitions = [Transition(f"X{i + 1}", left.id, right.id, right.start_ticks)
                   for i, (left, right) in enumerate(zip(shots, shots[1:]))]
    assessments: list[Assessment] = []
    assessments.extend(validate_solution(prepared.problem, solution))
    assessments.extend(check_hard_constraints(
        prepared.constraints, duration_ticks=prepared.problem.duration_ticks,
        requested_duration_ticks=prepared.problem.requested_duration_ticks,
        ticks_per_second=TPS, visible_shot_count=len(shots),
        generation_segment_count=len(segments), shots=list(shots),
        audio_spans=prepared.audio,
        covered_event_ids={e for s in shots for e in s.covered_event_ids},
        brand_reveal_ticks=_brand_ticks(prepared),
        required_event_ids=prepared.problem.metadata.get("required_event_ids", [])))
    # 段声称用参考图承载身份，就必须真的有图：没有 locator 的资产不能算 pass。
    asset_index = {a.id: a for a in prepared.assets}
    unknown, imageless = [], []
    for segment in segments:
        for binding in segment.reference_bindings:
            asset = asset_index.get(binding.asset_id)
            if asset is None:
                unknown.append(f"{segment.id}:{binding.asset_id}")
            elif not asset.locator:
                imageless.append(f"{segment.id}:{binding.asset_id}")
    if unknown or imageless:
        assessments.append(Assessment(
            "V12_REFERENCE_AVAILABILITY", "execution",
            "fail" if unknown else "unverified",
            ("未知资产 " + "、".join(unknown[:4]) + "；" if unknown else "") +
            ("无图资产 " + "、".join(imageless[:4]) if imageless else "") +
            "——参考图未落到实际文件，r2v/fl2v 身份不可保证",
            "补参考图或改用 gen_video"))
    plan = CanonicalPlan(
        plan_id=plan_id or f"{request.request_id}-plan", request_id=request.request_id,
        mode=request.mode, timebase=prepared.problem.timebase,
        requested_duration_ticks=prepared.problem.requested_duration_ticks,
        duration_ticks=prepared.problem.duration_ticks,
        entities=prepared.entities, assets=prepared.assets,
        capability_profiles=[profile], story_beats=prepared.story_beats,
        planning_units=prepared.plan_units, chosen_variants=solution.chosen_variants,
        visible_shots=shots, generation_segments=segments,
        audio_spans=prepared.audio, transitions=transitions,
        constraints=prepared.constraints, targets=prepared.targets,
        solver_result=outcome.result, assessments=assessments,
        provenance=Provenance(
            request_snapshot={"request_id": request.request_id, "entry": request.entry,
                              "mode": request.mode, "brief": request.brief,
                              "shots": [{"index": s.index, "title": s.title,
                                         "duration_s": s.duration_s,
                                         "template": s.template,
                                         "sub_shots": len(s.sub_shots)} for s in request.shots]},
            input_hashes={"request": "", "targets": freeze_hash(prepared.targets),
                          "capabilities": canonical_hash([profile.to_dict()]),
                          "candidate_pool": prepared.problem.pool_hash,
                          "constraints": prepared.problem.constraint_hash},
            feature_definition_version="energy-features/1",
            target_version="energy-targets/1",
            candidate_pool_version=CANDIDATE_POOL_VERSION, cost_version=COST_VERSION,
            hash_projection_version=PROJECTION_VERSION, notes=list(prepared.notes)),
        revision=1, comparison_group_id=None, is_synthetic=False,
        label=f"{request.entry}/{request.profile_id}",
        execution_manifest={"state": "uncompiled", "render_admission": "blocked",
                            "blockers": ["not_compiled"], "payloads": []})
    plan.provenance.input_hashes["request"] = canonical_hash(plan.provenance.request_snapshot)
    return plan


def _merge_assessments(plan: CanonicalPlan, manifest: Any) -> None:
    """把编译层证据并回计划，按 check_id 去重（计划层证据已作为 prior 传入编译）。"""
    known = {a.check_id for a in plan.assessments}
    for item in manifest.assessments:
        if item.check_id not in known:
            plan.assessments.append(item)
            known.add(item.check_id)


def capability_conservatism(prepared: Prepared,
                            profile: CapabilityProfile) -> dict[str, Any]:
    """解释"为什么计划的段数会比基线多"。

    基线的每个 shot 段内其实还写着若干切点（onepass 的 `sub_shots`），
    那依赖"模型按时间码在段内换画面"这个能力——本仓库把它标成 unverified。
    于是求解器只在单镜段内搜索，基线那种"一段多镜"的解就不在可行域里，
    计划自然会被拆成更多段、更多次生成。这是保守策略的代价，不是优化收益，
    必须显式告诉调用方，否则会被误读成 energy 让片子变好了。
    """
    multi = sum(1 for unit in prepared.problem.units
                if any(len(v.shots) > 1 for v in unit.variants))
    supported = any(t.internal_cuts.status == "supported" for t in profile.templates)
    return {
        "multi_shot_units": multi,
        "internal_cuts_declared": sorted({t.internal_cuts.status for t in profile.templates}),
        "merging_allowed": supported,
        "explanation": ("" if not multi or supported else
                        "基线段落依赖段内切点（unverified），energy 只在单镜段内搜索；"
                        "因此段数会多于基线，这是保守策略的代价，不是质量收益"),
    }


def _brand_ticks(prepared: Prepared) -> int | None:
    for unit in prepared.problem.units:
        for variant in unit.variants:
            for spec in variant.shots:
                if any(tag in ("brand_reveal", "packshot") for tag in spec.purpose_tags):
                    return 0
    return None


def production_shots_from_plan(plan: CanonicalPlan, request: EnergyRequest,
                               manifest: CompiledManifest | None = None) -> list[dict[str, Any]]:
    """把 CanonicalPlan 编译成 ProductionStore 兼容的 shots[]（一段一次生成）。

    字段面必须与 `backend/production.py` 的 `SHOT_FIELDS` 完全一致，否则
    `replace_plan` 会抛 `Unknown shot fields`：
    · **不写 start_s**：store 不接受它，时间由 shots 顺序与 duration_s 决定；
    · `id` 用小写 `s<n>`，才可能被 `_new_shot` 的"按原 id 重规划"分支保留；
    · `dialogue` 必须是 `[{speaker, line, note}]`，写成字符串会直接抛异常；
    · refs 取 Asset.locator（cast.master 的真实路径），不用 asset_id 反推。
    """
    payloads = {p["segment_id"]: p for p in (manifest.payloads() if manifest else [])}
    original_by_index = {shot.index: shot for shot in request.shots}
    assets = {a.id: a for a in plan.assets}
    tps = plan.timebase.ticks_per_second
    out: list[dict[str, Any]] = []
    for index, segment in enumerate(plan.generation_segments):
        shots = plan.shots(segment.visible_shot_ids)
        payload = payloads.get(segment.id, {})
        duration = round(segment.duration_ticks / tps, 3)
        subs, sub_cursor = [], 0
        for sub_index, shot in enumerate(shots):
            subs.append({
                "cut": sub_index + 1,
                "start_s": round(sub_cursor / tps, 3),
                "end_s": round((sub_cursor + shot.duration_ticks) / tps, 3),
                "timing": f"{sub_cursor / tps:.2f}s - {(sub_cursor + shot.duration_ticks) / tps:.2f}s",
                "lens": shot.camera_spec.get("type", ""),
                "shot_size": shot.shot_size,
                "action": shot.description[:400],
            })
            sub_cursor += shot.duration_ticks
        casts = [e.name for e in plan.entities
                 if e.id in {x for s in shots for x in s.on_screen_entities}]
        bound = [b.asset_id for b in segment.reference_bindings]
        refs = [locator for locator in (assets[a].locator if a in assets else None for a in bound)
                if locator]
        spans = [span for span in plan.audio_spans
                 if span.kind == "dialogue" and span.id in
                 {a for s in shots for a in s.audio_ids}]
        entity_names = {e.id: e.name for e in plan.entities}
        dialogue = [{"speaker": entity_names.get(span.speaker_entity_id, "") or "",
                     "line": span.text_original, "note": ""}
                    for span in spans if span.text_original]
        audio_slice = None
        if spans:
            span = spans[0]
            if segment.start_ticks <= span.start_ticks and span.end_ticks <= segment.end_ticks:
                audio_slice = [round((span.start_ticks - segment.start_ticks) / tps, 3),
                               round((span.end_ticks - segment.start_ticks) / tps, 3)]
        base = original_by_index.get(index)
        first = shots[0] if shots else None
        out.append({
            "id": f"s{index + 1}",
            "title": base.title if base else (first.description[:40] if first else f"段 {index + 1}"),
            "section": base.section if base else "",
            "intent": first.description[:160] if first else "",
            "camera": first.camera_spec.get("type", "") if first else "locked",
            "cast": casts,
            "dialogue": dialogue,
            "sound": True,
            "speed": 1.0,
            "notes": f"energy:{plan.plan_id} r{plan.revision} {plan.protected_hash[:14]}"
                     f" / {segment.id}",
            "duration_s": duration,
            "audio_slice": audio_slice,
            "sub_shots": subs,
            "transition": {"type": "cut", "duration_s": 0.0},
            "generation": {
                "template": segment.template_id,
                "settings": {
                    "prompt": payload.get("prompt") or (first.description if first else ""),
                    "refs": refs,
                    **({"width": segment.resolution.get("width"),
                        "height": segment.resolution.get("height")}
                       if segment.resolution else {}),
                },
            },
        })
    return out


def diff_plans(baseline: Sequence[NormalizedShot], shots: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    before = [(round(s.duration_s, 2), len(s.sub_shots)) for s in baseline]
    after = [(round(float(s.get("duration_s") or 0), 2), len(s.get("sub_shots") or []))
             for s in shots]
    return {
        "segments_before": len(before), "segments_after": len(after),
        "duration_before": round(sum(d for d, _ in before), 2),
        "duration_after": round(sum(d for d, _ in after), 2),
        "visible_shots_before": sum(n for _, n in before),
        "visible_shots_after": sum(n for _, n in after),
        "changed_segments": sum(1 for a, b in zip(before, after) if a != b),
        "rows": [{"before": a, "after": b} for a, b in zip(before, after)],
        "note": "只比较结构与时长；演员、台词、模板的改动会单独被骨架检查拒绝",
    }


# --------------------------------------------------------------------------- run
def run(request: EnergyRequest, *, capability: CapabilityProfile | None = None,
        cost_model: CostModel | None = None,
        progress: Callable[[str], None] | None = None) -> EnergyOutcome:
    say = progress or (lambda _m: None)
    mode = request.mode
    if mode == "off":
        return EnergyOutcome(mode, "off", {"mode": "off", "energy_called": False,
                                           "note": "off 不调用 energy，原链路原结果"})
    # shadow/assist 一律在深拷贝上工作：不得 pop、追加或复用生产对象
    isolated = copy.deepcopy(request) if mode in ("shadow", "assist") else request
    snapshot = copy.deepcopy(isolated.shots)
    profile = capability or director_plus_capability()
    prepared = prepare(isolated, capability=profile, cost_model=cost_model)
    if prepared.candidate_report["rejected"]:
        say(f"[energy] 候选被剔除 {len(prepared.candidate_report['rejected'])} 条")
    outcome = solve(prepared.problem, isolated.solver)
    status = outcome.result.business_status
    report: dict[str, Any] = {
        "mode": mode, "entry": isolated.entry, "business_status": status,
        "raw_status": outcome.result.raw_status, "backend": outcome.result.backend,
        "objective": outcome.result.objective_value,
        "scope": outcome.result.scope, "solver": outcome.result.to_dict(),
        "candidate_report": prepared.candidate_report,
        "annotations_missing": missing_annotation_dims(prepared.problem, prepared.targets),
        "baseline_cost": prepared.baseline_cost,
        "capability_conservatism": capability_conservatism(prepared, profile),
        "notes": prepared.notes, "shadow_isolated": mode == "shadow",
    }
    if outcome.solution is None:
        report["reason"] = outcome.diagnostics.get("reason") or status
        report["production_effect"] = "none" if mode == "shadow" else "blocked"
        return EnergyOutcome(mode, "analyzed" if mode == "shadow" else "blocked",
                             report, blockers=[status], prepared=prepared)

    plan = build_plan(isolated, prepared, outcome, profile)
    manifest = compile_plan(plan, profile, allow_experimental=isolated.allow_experimental,
                            prior_assessments=list(plan.assessments))
    plan.execution_manifest = execution_manifest(manifest)
    _merge_assessments(plan, manifest)
    shots = production_shots_from_plan(plan, isolated, manifest)
    report["plan_id"] = plan.plan_id
    report["protected_hash"] = plan.protected_hash
    report["compiled"] = manifest.to_dict()
    report["diff"] = diff_plans(snapshot, shots)
    report["selected_cost"] = outcome.result.objective_value

    if mode == "shadow":
        report["production_effect"] = "none"
        report["note"] = "shadow 只分析：未替换 shots / cast / 图槽 / 模板，也未派发视频任务"
        return EnergyOutcome(mode, "analyzed", report, plan=plan, manifest=manifest,
                             prepared=prepared)

    if mode == "assist":
        report["note"] = "assist 产出修订计划与差异，需显式采纳后才落库"
        return EnergyOutcome(mode, "proposed", report, plan=plan, manifest=manifest,
                             shots=shots, diff=report["diff"],
                             blockers=list(manifest.blockers), prepared=prepared)

    # active
    if outcome.result.business_status == "FEASIBILITY_ONLY":
        # 没有任何艺术成本项时，求解器只能在可行域里按字典序挑一个解。
        # 那不是"更优"，让它去改生产结构等于用平局规则冒充决策。
        report["note"] = ("active 拒绝改结构：当前目标为空（FEASIBILITY_ONLY）。"
                          "目标带来自 baseline_assumption 时偏差恒为 0，"
                          "此时任何分段都同样\"最优\"，改结构没有依据。"
                          "需要真实标注目标后才允许 energy 决定结构。")
        report["production_effect"] = "blocked"
        report["objective_basis"] = "none"
        return EnergyOutcome(mode, "blocked", report, plan=plan, manifest=manifest,
                             blockers=list(manifest.blockers) + ["NO_OBJECTIVE_TO_OPTIMIZE"],
                             prepared=prepared)
    baseline_segments = len(isolated.shots)
    if (len(plan.generation_segments) > baseline_segments
            and not isolated.allow_experimental):
        # 段数上涨 = 生成次数上涨 = 直接的钱。只有"表达确实更好"才值，
        # 而"避开未核验能力"不构成涨价理由——那是保守策略，该由人来决定。
        report["note"] = (
            f"active 拒绝改结构：段数 {baseline_segments} → "
            f"{len(plan.generation_segments)}（生成次数同比增加）。"
            f"原因：{report['capability_conservatism']['explanation'] or '更强的分段约束'}"
            f"。要接受更多生成次数，请显式设置 allow_experimental。")
        report["production_effect"] = "blocked"
        report["generation_count_guard"] = {
            "baseline_segments": baseline_segments,
            "planned_segments": len(plan.generation_segments),
        }
        return EnergyOutcome(mode, "blocked", report, plan=plan, manifest=manifest,
                             blockers=list(manifest.blockers) + ["GENERATION_COUNT_INCREASE"],
                             prepared=prepared)
    if manifest.render_admission != "allowed":
        report["note"] = "active 未准入：计划已生成，但存在阻断项；默认不继续派发自动生成"
        fallback = None
        if isolated.fallback_policy == "baseline_validated":
            fallback = _baseline_outcome(isolated, prepared, profile, report)
        if fallback is not None:
            return fallback
        return EnergyOutcome(mode, "blocked", report, plan=plan, manifest=manifest,
                             blockers=list(manifest.blockers), prepared=prepared)
    report["note"] = "active：energy 决定最终结构，下游读取同一 CanonicalPlan"
    return EnergyOutcome(mode, "applied", report, plan=plan, manifest=manifest, shots=shots,
                         prepared=prepared)


def _baseline_outcome(request: EnergyRequest, prepared: Prepared, profile: CapabilityProfile,
                      report: dict[str, Any]) -> EnergyOutcome | None:
    """显式允许回退时，只用基线变体重解，并通过同一硬约束与准入验证。"""
    units = tuple(Unit(u.id, u.story_ids,
                       tuple(v for v in u.variants if v.source == "baseline") or u.variants)
                  for u in prepared.problem.units)
    baseline_problem = Problem(**{**prepared.problem.__dict__, "units": units,
                                  "transition_costs": {}})
    fallback = solve(baseline_problem, request.solver)
    if fallback.solution is None:
        return None
    plan = build_plan(request, prepared, fallback, profile, plan_id="fallback-baseline")
    manifest = compile_plan(plan, profile, allow_experimental=request.allow_experimental,
                            prior_assessments=list(plan.assessments))
    plan.execution_manifest = execution_manifest(manifest)
    _merge_assessments(plan, manifest)
    report["fallback"] = {"source": "baseline", "plan_id": plan.plan_id,
                         "business_status": fallback.result.business_status,
                         "render_admission": manifest.render_admission,
                         "reason": "active 计划未准入，按已授权策略回退到基线"}
    if manifest.render_admission != "allowed":
        return EnergyOutcome(request.mode, "blocked", report, plan=plan,
                             manifest=manifest, blockers=list(manifest.blockers))
    shots = production_shots_from_plan(plan, request, manifest)
    # 回退输出不得称为 energy 成功
    return EnergyOutcome(request.mode, "applied", report, plan=plan, manifest=manifest,
                         shots=shots, blockers=[])
