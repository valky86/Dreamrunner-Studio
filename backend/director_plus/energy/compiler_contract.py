"""CanonicalPlan → 生成 payload 的保真编译与骨架一致性检查。

单向依赖：冻结骨架 → protected_hash → payload_body → payload_hash → manifest。
payload 可以携带 protected_hash，但 payload_hash 不反向进入保护投影。

编译器只做“按已选镜头组织文本”，不新增镜头、不改时长、不改人物、不换模板。
任何需要改变结构的请求都必须返回 PlanChangeProposal，由规划层产生新 revision。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Sequence

from .capabilities import CapabilityProfile, required_capability_verdict
from .types import (Assessment, COMPILER_VERSION, CanonicalPlan, canonical_hash,
                    protected_projection, text_hash)

PROMPT_HEADERS = ("subject_definitions:", "detailed_description:",
                  "integrated_multimodal_description:")
SOUND_HEADERS = ("overall_soundscape:", "non_diegetic_music:")


@dataclass
class CompiledSegment:
    segment_id: str
    template_id: str
    duration_s: float
    duration_ticks: int
    prompt: str
    refs: list[str]
    width: int
    height: int
    shot_ids: list[str]
    cuts_s: list[float]
    audio_strategy: str
    reference_bindings: list[dict[str, Any]] = field(default_factory=list)
    payload_hash: str = ""

    def payload_body(self, protected_hash: str) -> dict[str, Any]:
        return {
            "segment_id": self.segment_id,
            "template": self.template_id,
            "duration_s": self.duration_s,
            "duration_ticks": self.duration_ticks,
            "prompt": self.prompt,
            "refs": list(self.refs),
            "width": self.width, "height": self.height,
            "shot_ids": list(self.shot_ids),
            "cuts_s": list(self.cuts_s),
            "audio_strategy": self.audio_strategy,
            "reference_bindings": list(self.reference_bindings),
            "protected_hash": protected_hash,
            "compiler_version": COMPILER_VERSION,
        }


@dataclass
class CompiledManifest:
    plan_id: str
    revision: int
    protected_hash: str
    segments: list[CompiledSegment]
    assessments: list[Assessment]
    render_admission: str
    blockers: list[str]
    advisories: list[str] = field(default_factory=list)
    compiler_version: str = COMPILER_VERSION
    state: str = "compiled"

    def payloads(self) -> list[dict[str, Any]]:
        return [segment.payload_body(self.protected_hash) for segment in self.segments]

    def to_dict(self) -> dict[str, Any]:
        return {
            "compiler_version": self.compiler_version,
            "plan_id": self.plan_id, "revision": self.revision,
            "protected_hash": self.protected_hash,
            "state": self.state, "render_admission": self.render_admission,
            "blockers": list(self.blockers), "advisories": list(self.advisories),
            "segments": [{"segment_id": s.segment_id, "template_id": s.template_id,
                          "duration_s": s.duration_s, "payload_hash": s.payload_hash,
                          "shot_ids": list(s.shot_ids), "cuts_s": list(s.cuts_s)}
                         for s in self.segments],
            "payloads": [{"segment_id": s.segment_id, "payload_hash": s.payload_hash}
                         for s in self.segments],
        }


# --------------------------------------------------------------------------- text
def split_prompt(text: str) -> tuple[str, str, str]:
    """把项目现有提示词拆成 (前缀, 画面正文, 声音段)。没有已知结构时前缀/声音为空。"""
    body = text or ""
    prefix = ""
    for header in PROMPT_HEADERS:
        index = body.find(header)
        if index >= 0:
            prefix = body[: index + len(header)]
            body = body[index + len(header):]
            break
    sound_index = min([body.find(h) for h in SOUND_HEADERS if body.find(h) >= 0] or [len(body)])
    suffix = body[sound_index:].strip()
    body = body[:sound_index].strip()
    return prefix.strip(), body, suffix


def compose_prompt(shots: Sequence[Any], plan: CanonicalPlan) -> tuple[str, list[float]]:
    """按所选镜头顺序组织段内文本；每镜正文原样保留，只加真实切点时间码。"""
    if not shots:
        return "", []
    prefix, body, suffix = split_prompt(shots[0].description)
    parts = [body.strip()]
    cuts: list[float] = []
    offset = 0
    tps = plan.timebase.ticks_per_second
    for shot in shots[1:]:
        offset += shots[shots.index(shot) - 1].duration_ticks
        seconds = offset / tps
        cuts.append(round(seconds, 3))
        _, next_body, _ = split_prompt(shot.description)
        parts.append(f"At {seconds:05.2f}s, the camera cuts to: {next_body.strip()}")
    text = " ".join(part for part in parts if part)
    if prefix:
        text = f"{prefix}\n{text}"
    if suffix:
        text = f"{text}\n\n{suffix}"
    return text, cuts


def _tokens(text: str) -> set[str]:
    return {token.lower() for token in re.findall(r"[A-Za-z][A-Za-z0-9'\-]{2,}", text or "")}


_SUBJECT_DEF = re.compile(r"<\s*subject\s*(\d+)\s*>\s*[:：=]\s*([^\n;；]+)", re.IGNORECASE)


def subject_definitions(text: str) -> dict[str, str]:
    """解析提示词里的 ``<Subject N>: 描述`` 定义行。

    director-plus 的人名从不直接出现在画面正文里，身份靠 ``<Subject N>`` 标签 +
    定义行承载。把它们解析出来，身份保真才可能被真正验证，而不是永远 unverified。
    """
    return {f"<subject {number}>": body.strip().lower()
            for number, body in _SUBJECT_DEF.findall(text or "")}


def semantic_check(plan: CanonicalPlan, segment_prompts: Mapping[str, str]) -> list[str]:
    """身份与台词保真：名字、型号、锁定台词必须可追溯到编译文本。

    身份的三种合法载体（任一成立即可）：
      1. 文本里直接出现实体名；
      2. 该实体绑定的资产出现在本段的图槽里（R2V/FL2V 靠参考图承载身份）；
      3. 文本里出现 ``<Subject N>`` 标签，且其定义行提到该实体。
    这只证明"可追溯"，不证明"模型真的画对了"。
    """
    issues: list[str] = []
    entity_names = {e.id: e.name for e in plan.entities}
    entity_assets: dict[str, set[str]] = {}
    for asset in plan.assets:
        for entity_id in asset.entity_ids:
            entity_assets.setdefault(entity_id, set()).add(asset.id)
    bound_assets = {segment.id: {b.asset_id for b in segment.reference_bindings}
                    for segment in plan.generation_segments}
    for segment in plan.generation_segments:
        text = segment_prompts.get(segment.id, "")
        lowered = text.lower()
        subjects = subject_definitions(text)
        for shot_id in segment.visible_shot_ids:
            shot = next((s for s in plan.visible_shots if s.id == shot_id), None)
            if shot is None:
                issues.append(f"{segment.id}: 未知镜头 {shot_id}")
                continue
            for entity_id in shot.on_screen_entities:
                name = entity_names.get(entity_id, "")
                if not name:
                    continue
                head = name.split(",")[0].strip().lower()
                if not head:
                    continue
                if head in lowered or head.split()[0] in lowered:
                    continue
                if entity_assets.get(entity_id, set()) & bound_assets.get(segment.id, set()):
                    continue
                if any(head.split()[0] in body for tag, body in subjects.items() if tag in lowered):
                    continue
                issues.append(f"{segment.id}/{shot_id}: 身份「{name[:24]}」在编译文本中缺失")
            for constraint_id in shot.identity_constraints:
                constraint = next((c for c in plan.constraints if c.id == constraint_id), None)
                if constraint and isinstance(constraint.value, str) and constraint.value.strip():
                    token = constraint.value.strip().lower()
                    if token not in lowered and len(token) > 3:
                        issues.append(f"{segment.id}/{shot_id}: 身份事实「{token[:24]}」缺失")
        segment_shot_ids = set(segment.visible_shot_ids)
        segment_audio = {a for shot in plan.visible_shots
                         if shot.id in segment_shot_ids for a in shot.audio_ids}
        for span in plan.audio_spans:
            if span.kind not in ("dialogue", "voiceover") or not span.text_original:
                continue
            if span.id not in segment_audio:
                continue  # 台词只对**它所在段**的编译文本负责
            if span.text_original.strip().lower() not in lowered:
                issues.append(f"{segment.id}: 锁定台词 {span.id} 未原样进入编译文本")
    return issues


# --------------------------------------------------------------------------- compile
def compile_plan(plan: CanonicalPlan, profile: CapabilityProfile, *,
                 assets: Mapping[str, Any] | None = None,
                 prompt_composer: Callable[[Sequence[Any], CanonicalPlan], tuple[str, list[float]]] | None = None,
                 allow_experimental: bool = False,
                 semantic_confidence: float = 0.9,
                 prior_assessments: Sequence[Assessment] = ()) -> CompiledManifest:
    """编译一份计划，并给出**基于全部证据**的准入结论。

    ``prior_assessments`` 是计划层已有的检查（V01–V12、硬约束）。准入必须同时看
    计划层与编译层：只看编译层会漏掉"参考图没落地"这类计划期就能发现的问题。
    """
    assets = assets or {}
    shots_by_id = {shot.id: shot for shot in plan.visible_shots}
    assessments: list[Assessment] = list(prior_assessments)
    segments: list[CompiledSegment] = []
    prompt_by_segment: dict[str, str] = {}
    tps = plan.timebase.ticks_per_second

    for segment in plan.generation_segments:
        shots = [shots_by_id[i] for i in segment.visible_shot_ids if i in shots_by_id]
        if len(shots) != len(segment.visible_shot_ids):
            assessments.append(Assessment("C00_MISSING_SHOT", "compiled", "fail",
                                          f"{segment.id}: 引用缺失镜头", "重新规划"))
            continue
        composer = prompt_composer or compose_prompt
        prompt, cuts = composer(shots, plan)
        prompt_by_segment[segment.id] = prompt
        template = profile.template(segment.template_id)
        refs = [binding.asset_id for binding in segment.reference_bindings]
        compiled = CompiledSegment(
            segment_id=segment.id, template_id=segment.template_id,
            duration_s=round(segment.duration_ticks / tps, 3),
            duration_ticks=segment.duration_ticks, prompt=prompt, refs=refs,
            width=int(segment.resolution.get("width") or template.resolution.get("width") or 0),
            height=int(segment.resolution.get("height") or template.resolution.get("height") or 0),
            shot_ids=list(segment.visible_shot_ids), cuts_s=cuts,
            audio_strategy=segment.audio_strategy,
            reference_bindings=[b.to_dict() for b in segment.reference_bindings],
        )
        body = compiled.payload_body(plan.protected_hash)
        compiled.payload_hash = canonical_hash({k: v for k, v in body.items()})
        segments.append(compiled)

        needs_internal = len(shots) > 1
        needs_native = any(plan_audio_strategy(plan, shot, segment) == "native" for shot in shots)
        verdict, evidence = required_capability_verdict(
            profile, segment.template_id, needs_internal_cuts=needs_internal,
            needs_native_audio=needs_native, needs_references=bool(segment.reference_bindings))
        assessments.append(Assessment(f"C_{segment.id}_CAPABILITY", "execution", verdict,
                                      evidence, "补能力证据" if verdict != "pass" else None))

    # 骨架一致性：镜头顺序、时间码、图槽、模板
    drift: list[str] = []
    for segment, compiled in zip(plan.generation_segments, segments):
        if compiled.segment_id != segment.id:
            drift.append("段顺序漂移")
        expected = [s.id for s in plan.visible_shots if s.id in set(segment.visible_shot_ids)]
        if compiled.shot_ids != expected:
            drift.append(f"{segment.id}: 镜头顺序/成员漂移")
        if compiled.cuts_s and len(compiled.cuts_s) != max(0, len(expected) - 1):
            drift.append(f"{segment.id}: 切点数与镜头数不一致")
        for index, cut in enumerate(compiled.cuts_s):
            shot = next(s for s in plan.visible_shots if s.id == expected[index + 1])
            expected_cut = round((shot.start_ticks - segment.start_ticks) / tps, 3)
            if abs(cut - expected_cut) > 1e-3:
                drift.append(f"{segment.id}: 切点 {cut} ≠ {expected_cut}")
        if compiled.template_id != segment.template_id:
            drift.append(f"{segment.id}: 模板被改写")
        bound_assets = {b["asset_id"] for b in compiled.reference_bindings}
        if bound_assets != set(compiled.refs):
            drift.append(f"{segment.id}: 图槽与资产集合不一致")
        if compiled.duration_ticks != segment.duration_ticks:
            drift.append(f"{segment.id}: 编译时长漂移")
    assessments.append(Assessment("C10_SKELETON", "compiled", "fail" if drift else "pass",
                                  "；".join(drift[:6]) or "镜头、时间码、模板、图槽与计划一致",
                                  "重新编译或重规划" if drift else None))

    semantic = semantic_check(plan, prompt_by_segment)
    verdict = "pass" if not semantic else ("unverified" if semantic_confidence < 0.99 else "fail")
    if semantic:
        verdict = "fail" if any("未知镜头" in s for s in semantic) else "unverified"
    assessments.append(Assessment("C11_SEMANTIC", "compiled", verdict,
                                  "；".join(semantic[:4]) or "身份与台词在编译文本中可追溯",
                                  "人工复核" if semantic else None))

    if len(segments) != len(plan.generation_segments):
        assessments.append(Assessment("C12_SEGMENT_COUNT", "compiled", "fail",
                                      f"编译段数 {len(segments)} ≠ 计划 {len(plan.generation_segments)}",
                                      "重新编译"))

    # 成片帧对齐：film 层证据，不阻断渲染；但"能算准"时必须写 pass，算不准时写 fail。
    # C13：渲染器把每段帧数抬到 17k+5（T2V:163 / FL2V:166）。
    # 只有"每段请求帧数本来就在档位上，且 Σ帧 = round(T*24)"时，成片时长才等于计划。
    fps = plan.timebase.fps_numerator / plan.timebase.fps_denominator
    tps = plan.timebase.ticks_per_second

    def _frames(ticks: int) -> int:
        base = max(5, round(ticks / tps * fps))
        return base + (5 - base % 17) % 17

    off_ladder = []
    for segment in plan.generation_segments:
        requested = max(5, round(segment.duration_ticks / tps * fps))
        actual = _frames(segment.duration_ticks)
        if actual != requested:
            off_ladder.append((segment.id, requested, actual))
    total_actual = sum(_frames(s.duration_ticks) for s in plan.generation_segments)
    total_target = round(plan.duration_ticks / tps * fps)
    if not off_ladder and total_actual == total_target:
        verdict = "pass"
        detail = (f"每段时长都是可渲染值，Σ{total_actual / fps:.3f}s = 目标 "
                  f"{total_target / fps:.3f}s；成片时长可证与计划一致")
    else:
        verdict = "fail"
        detail = (f"{len(off_ladder)} 段用了不可渲染的秒数（会被向上取整），"
                  f"Σ实际 {total_actual / fps:.3f}s vs 目标 {total_target / fps:.3f}s；"
                  f"6.0s→6.583s 已实测，计划时长不是成片时长")

    assessments.append(Assessment(
        "C13_FRAME_ALIGNMENT", "film", verdict,
        detail,
        "渲染后用 ffprobe 回填实际时长并与计划对账；未对齐时按实测值重算节奏"))

    # 准入必须用同一份策略：必需项（硬条件/能力/语义/参考图）阻断，
    # 咨询项（标注完整度、帧精确）只披露。策略唯一来源是 validate.render_admission。
    from .validate import advisory_codes, render_admission

    admission, blockers = render_admission(assessments, allow_experimental=allow_experimental)
    advisories = advisory_codes(assessments)
    return CompiledManifest(plan_id=plan.plan_id, revision=plan.revision,
                            protected_hash=plan.protected_hash, segments=segments,
                            assessments=assessments, render_admission=admission,
                            blockers=blockers, advisories=advisories)


def plan_audio_strategy(plan: CanonicalPlan, shot: Any, segment: Any) -> str:
    for audio_id in shot.audio_ids:
        span = next((a for a in plan.audio_spans if a.id == audio_id), None)
        if span is None:
            continue
        if span.cross_generation_policy == "single_native_segment":
            return "native"
    return segment.audio_strategy


def execution_manifest(compiled: CompiledManifest, *, state: str = "compiled") -> dict[str, Any]:
    """注意：这是编译/执行产物的汇总状态，不是任务状态机（JobRecord 另存）。"""
    return {"state": state, "render_admission": compiled.render_admission,
            "blockers": list(compiled.blockers),
            "payloads": [{"segment_id": s.segment_id, "template_id": s.template_id,
                          "duration_s": s.duration_s, "payload_hash": s.payload_hash}
                         for s in compiled.segments]}


@dataclass
class PlanChangeProposal:
    """Pass2/编译器无法在不改结构的前提下表达时，交回规划层。"""
    reason: str
    affected: list[str]
    options: list[str] = field(default_factory=list)
    impact: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"reason": self.reason, "affected": list(self.affected),
                "options": list(self.options), "impact": self.impact}


def check_payload_drift(payload: Mapping[str, Any], plan: CanonicalPlan) -> list[str]:
    """渲染前的版本核对：payload 必须与计划同一 revision / 同一 protected_hash，
    并且骨架（段 id、镜头集合与顺序、切点、时长、模板、图槽）逐项一致。"""
    issues: list[str] = []
    if payload.get("protected_hash") != plan.protected_hash:
        issues.append("payload protected_hash 与计划不一致")
    if payload.get("compiler_version") != COMPILER_VERSION:
        issues.append("payload compiler_version 与当前编译器不一致")
    segment = next((s for s in plan.generation_segments
                    if s.id == payload.get("segment_id")), None)
    if segment is None:
        issues.append(f"payload 段 {payload.get('segment_id')!r} 不在计划中")
        return issues
    if payload.get("duration_ticks") != segment.duration_ticks:
        issues.append(f"{segment.id}: payload 时长与计划不一致")
    if payload.get("template") != segment.template_id:
        issues.append(f"{segment.id}: payload 模板与计划不一致")
    shot_ids = list(payload.get("shot_ids") or [])
    if shot_ids != list(segment.visible_shot_ids):
        issues.append(f"{segment.id}: payload 镜头集合/顺序与计划不一致 "
                      f"{shot_ids} ≠ {list(segment.visible_shot_ids)}")
    expected_cuts = [round((plan.shots([sid])[0].start_ticks - segment.start_ticks)
                           / plan.timebase.ticks_per_second, 3)
                     for sid in segment.visible_shot_ids[1:]]
    if [round(float(c), 3) for c in (payload.get("cuts_s") or [])] != expected_cuts:
        issues.append(f"{segment.id}: payload 切点与计划不一致")
    bound = {binding.asset_id for binding in segment.reference_bindings}
    if set(payload.get("refs") or []) != bound:
        issues.append(f"{segment.id}: payload 图槽与计划不一致")
    return issues


def recompute_protected(plan_dict: Mapping[str, Any]) -> str:
    return canonical_hash(protected_projection(plan_dict))


def dialogue_hash(text: str | None) -> str | None:
    return text_hash(text)
