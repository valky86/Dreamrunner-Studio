"""能力档案、时长网格与资源槽验证。

能力不是字段声明：每条 status 都绑定可核对的仓库证据或明确写 unverified。
本文件中的 DirectorPlus 档案来自 M0 源码盘点（见 docs/energy/integration_inventory.md）。
"""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Any, Iterable, Mapping, Sequence

from .types import (CapabilityFlag, CapabilityProfile, Slot, TemplateSpec, Timebase,
                    canonical_hash)

ADAPTER_VERSION = "director-plus-energy-adapter/1"


def _flag(name: str, status: str, evidence: str) -> tuple[str, CapabilityFlag]:
    return name, CapabilityFlag(status, evidence)


def director_plus_capability(*, resolution: tuple[int, int] = (1280, 704),
                             allow_unverified_internal_cuts: bool = False,
                             generation_cost: int = 1) -> CapabilityProfile:
    """ComfyUI + PIKA H3 的声明式能力档案（当前仓库证据）。

    已核实：
    - 单段时长 1.5–10.0s：`backend/director.py:466-496` 对 >10s 自动拆分、
      对越界值 clamp；`backend/director_plus/quota.py:21` LO/HI=1.5/10.0。
    - **时长不量化**：`director.py:494` 只做 `max(1.5, min(raw_dur, 10.0))`，
      `quota.py` 用 `round(x, 2)` 分配；没有任何一处把时长吸附到 0.1s 网格，
      所以 step_ticks=1（毫秒），而不是 100。把 step 写成 100 会把 2.22s 这类
      真实存在的段判成非法。
    - 分辨率 1280x704 / 1920x1088：`backend/director_plus/onepass.py:49-53`。
    - 硬切：`backend/assemble.py` 直接 concat，transition.type=cut 且 0 重叠。
    - 外部混音：`backend/assemble.py:40-70`（audio_tracks / audio_mode=mix|clips）。
    - 叠化/淡黑：`backend/assemble.py:17,299-304` xfade 重叠语义；但 energy 首版
      只建模硬切，故计划层标 unsupported（见 feature plan_transitions）。
    未核实：模型内生成声音、镜内真实切点、连续延展、口型同步、首尾帧语义。

    ``generation_cost`` 是**一次生成**的相对代价（自然单位，1 = 一次付费调用）。
    每段 = 一次 submit（`director.py` 的 `_task_shoot` 逐 shot 提交），所以给的
    不是"0 元"而是"1 单位"；换算出目标值时由 `Problem.segment_cost_multiplier`
    决定一个单位值多少成本，不在这里假装知道货币价格。
    """
    width, height = resolution
    internal_cut_status = "unverified"
    internal_evidence = (
        "计划/提示词层支持多切点（onepass rewrite_prompt 的 At mm:ss.mmm 语法），"
        "但生成服务是否真的按切点切换画面未经真实影片核验"
    )
    gen_video = TemplateSpec(
        id="gen_video", minimum_ticks=1500, maximum_ticks=10000, step_ticks=1,
        allowed_durations_ticks=[],
        internal_cuts=CapabilityFlag(internal_cut_status, internal_evidence),
        reference_layout="unordered_reference_set", reference_capacity=0,
        slots=[], resolution={"width": width, "height": height},
        segment_cost=int(generation_cost),
        audio_generation=CapabilityFlag("unverified", "H3 提示词含 overall_soundscape，未经实测"),
    )
    r2v = TemplateSpec(
        id="r2v", minimum_ticks=1500, maximum_ticks=10000, step_ticks=1,
        internal_cuts=CapabilityFlag(internal_cut_status, internal_evidence),
        reference_layout="unordered_reference_set", reference_capacity=2,
        slots=[Slot("picture_1", "identity_reference", ["image"], False),
               Slot("picture_2", "identity_reference", ["image"], False)],
        resolution={"width": width, "height": height}, segment_cost=int(generation_cost),
        audio_generation=CapabilityFlag("unverified", "同 gen_video"),
    )
    fl2v = TemplateSpec(
        id="fl2v", minimum_ticks=1500, maximum_ticks=10000, step_ticks=1,
        internal_cuts=CapabilityFlag("unverified", "FL2V 由首尾帧锁死运镜，内切未核验"),
        reference_layout="role_bound_slots", reference_capacity=2,
        slots=[Slot("start_frame", "frame_start", ["image"], True),
               Slot("end_frame", "frame_end", ["image"], True)],
        resolution={"width": width, "height": height}, segment_cost=int(generation_cost),
        audio_generation=CapabilityFlag("unverified", "FL2V 不生成声音"),
    )
    features = dict([
        _flag("hard_cut", "supported", "assemble.py concat 分支；transition.type=cut"),
        _flag("dissolve", "supported", "assemble.py:17 XFADE + 299-304 重叠语义（计划层未启用）"),
        _flag("plan_transitions", "unsupported", "energy 首版只建模硬切；叠化需先扩时间线契约"),
        _flag("external_audio_mux", "supported", "assemble.py audio_tracks/audio_mode；ffmpeg 混音"),
        _flag("native_audio", "unverified", "提示词要求声音，服务侧是否生成未核验"),
        _flag("continuous_extension", "unsupported", "director.py:466 超过 10s 拆分为普通镜头，无延续能力"),
        _flag("seamless_join", "unverified", "无实测"),
        _flag("lip_sync", "unverified", "production.py cut_lines 依赖 audio_guide，效果未核验"),
        _flag("j_cut", "unverified", "无音频前卷实现证据"),
        _flag("l_cut", "unverified", "无音频后拖实现证据"),
        _flag("frame_exact_plan", "supported",
              "渲染器只接受 12 个秒值，其它值向上取整（6.0→6.583、5.0→5.167、10.0→10.125）；"
              "当每段都用可接受秒值且 Σ秒 = 目标时，成片时长等于计划"
              "（30s/8 段、45s/12 段已离线验证；3.750s 段实测 90 帧 = 3.750000s）"),
        _flag("duration_is_a_request_not_a_result", "supported",
              "同一次实测：render_shot(duration_s=6.0) 的返回值不含时长，"
              "真实时长只能由 ffprobe 事后读；计划里的 duration_ticks 是请求值"),
        _flag("reference_role_slots", "supported", "onepass 图槽分配 + director.py 首帧/参考图分支"),
        _flag("slot_required_semantics", "unverified", "模板未声明必需槽位，空槽语义未实测"),
    ])
    if allow_unverified_internal_cuts:
        for template in (gen_video, r2v):
            template.internal_cuts = CapabilityFlag(
                "supported", internal_evidence + "；由实验开关视为可执行（非正式能力）")
    return CapabilityProfile(
        id="comfyui-pika-h3", scope="production_verified", production_allowed=True,
        provider="ComfyUI", model="PIKA H3", adapter_version=ADAPTER_VERSION,
        evidence="M0 源码盘点：director.py / onepass.py / assemble.py / production.py",
        templates=[gen_video, r2v, fl2v], features=features,
    )


def synthetic_capability() -> CapabilityProfile:
    """离线测试用合成能力：4–10s，200 ticks 步长，明确标 synthetic_test_only。"""
    return CapabilityProfile(
        id="synthetic-4-10s", scope="synthetic_test_only", production_allowed=False,
        provider="fixture", model="synthetic", adapter_version=ADAPTER_VERSION,
        evidence="交接包 60 秒示例的模拟能力，只能用于离线数学与契约测试",
        templates=[TemplateSpec(
            id="basic", minimum_ticks=4000, maximum_ticks=10000, step_ticks=200,
            internal_cuts=CapabilityFlag("supported", "测试夹具声明"),
            reference_layout="unordered_reference_set", reference_capacity=0,
            segment_cost=1)],
        features={"hard_cut": CapabilityFlag("supported", "fixture"),
                  "external_audio_mux": CapabilityFlag("supported", "fixture")},
    )


def capability_index(profiles: Sequence[CapabilityProfile]) -> dict[str, CapabilityProfile]:
    index: dict[str, CapabilityProfile] = {}
    for profile in profiles:
        if profile.id in index:
            raise ValueError(f"重复能力档案 ID: {profile.id}")
        index[profile.id] = profile
    return index


def capability_hash(profiles: Sequence[CapabilityProfile]) -> str:
    return canonical_hash([p.to_dict() for p in profiles])


# --------------------------------------------------------------------------- grids
def frame_grid(ticks_per_second: int, fps_numerator: int, fps_denominator: int) -> Fraction:
    return Fraction(ticks_per_second * fps_denominator, fps_numerator)


def grid_aligned(ticks: int, frame: Fraction, step: int) -> bool:
    """同时满足帧网格与接口步长。帧长非整数时返回 False，由调用方标 unverified。"""
    if frame.denominator != 1:
        return False
    return ticks % int(frame) == 0 and (ticks - 0) % step == 0 if step else ticks % int(frame) == 0


def legal_durations(template: TemplateSpec, frame: Fraction, *, limit: int = 512) -> list[int]:
    """模板合法长度 ∩ 帧网格。帧长非整数时只按模板步长给出，帧一致性另行报告。"""
    found = [d for d in template.legal_durations() if template.duration_allowed(d)]
    if frame.denominator == 1:
        found = [d for d in found if d % int(frame) == 0]
    return found[:limit]


def duration_domain_report(profile: CapabilityProfile, timebase: Timebase) -> dict[str, Any]:
    frame = timebase.frame_ticks
    out: dict[str, Any] = {"frame_ticks": str(frame), "frame_integral": frame.denominator == 1,
                           "templates": {}}
    for template in profile.templates:
        legal = legal_durations(template, frame)
        out["templates"][template.id] = {
            "minimum_ticks": template.minimum_ticks, "maximum_ticks": template.maximum_ticks,
            "step_ticks": template.step_ticks, "legal_sample": legal[:12],
            "legal_count": len(legal),
            "internal_cuts": template.internal_cuts.status,
            "audio_generation": template.audio_generation.status,
        }
    return out


# --------------------------------------------------------------------------- slots
@dataclass(frozen=True)
class BindingObligation:
    id: str
    asset_id: str
    entity_id: str | None
    role: str
    required: bool = True
    asset_type: str = "image"


def slot_assignment(obligations: Sequence[BindingObligation],
                    template: TemplateSpec) -> dict[str, str] | None:
    """为一个段内的绑定要求找一组单射槽位分配；必需槽必须被填满。

    同图双角色合法，但必须占两个物理槽（不得用 asset_id 抵消槽位）。
    """
    if not obligations and not any(slot.required for slot in template.slots):
        return {}
    if not obligations:
        return None
    order = sorted(obligations, key=lambda o: (
        sum(1 for slot in template.slots if slot.accepts(o.role, o.asset_type)),
        o.id))

    def visit(index: int, used: set[str], mapping: dict[str, str]) -> dict[str, str] | None:
        if index == len(order):
            if any(slot.required and slot.id not in used for slot in template.slots):
                return None
            return dict(mapping)
        obligation = order[index]
        for slot in template.slots:
            if slot.id in used:
                continue
            if not slot.accepts(obligation.role, obligation.asset_type):
                continue
            mapping[obligation.id] = slot.id
            found = visit(index + 1, used | {slot.id}, mapping)
            if found is not None:
                return found
            mapping.pop(obligation.id, None)
        return None

    return visit(0, set(), {})


def validate_capability(profile: CapabilityProfile) -> list[str]:
    """结构自检：时长域、槽位、证据。返回问题列表（空为通过）。"""
    issues: list[str] = []
    if not profile.templates:
        issues.append(f"{profile.id}: 没有任何模板")
    for template in profile.templates:
        if template.maximum_ticks < template.minimum_ticks:
            issues.append(f"{template.id}: max<min")
        if template.step_ticks <= 0:
            issues.append(f"{template.id}: step<=0")
        if template.allowed_durations_ticks:
            for duration in template.allowed_durations_ticks:
                if not template.duration_allowed(duration):
                    issues.append(f"{template.id}: 白名单长度 {duration} 不在 min/step 域内")
        if template.reference_layout == "role_bound_slots":
            if not template.slots:
                issues.append(f"{template.id}: role_bound_slots 却没有声明槽位")
            if template.reference_capacity != len(template.slots):
                issues.append(f"{template.id}: 槽数与 reference_capacity 不一致")
        if template.reference_capacity and not template.slots and template.reference_layout != "unordered_reference_set":
            issues.append(f"{template.id}: 有图容量却无槽位定义")
    for name, flag in profile.features.items():
        if flag.status == "supported" and not flag.evidence:
            issues.append(f"{profile.id}.{name}: supported 但无证据")
    return issues


def required_capability_verdict(profile: CapabilityProfile, template_id: str,
                                *, needs_internal_cuts: bool, needs_native_audio: bool,
                                needs_references: bool) -> tuple[str, str]:
    """返回 (verdict, evidence)。verdict ∈ pass / unverified / unsupported。"""
    template = next((t for t in profile.templates if t.id == template_id), None)
    if template is None:
        return "unsupported", f"模板 {template_id} 不在能力档案 {profile.id}"
    reasons: list[str] = []
    status = "pass"
    if needs_internal_cuts:
        if template.internal_cuts.status == "unsupported":
            return "unsupported", f"{template.id}: 内切不支持"
        if template.internal_cuts.status == "unverified":
            status = "unverified"
            reasons.append(f"{template.id}: 内切未核验")
    if needs_native_audio:
        if template.audio_generation.status == "unsupported":
            return "unsupported", f"{template.id}: 不生成原生声音"
        if template.audio_generation.status == "unverified":
            status = "unverified"
            reasons.append(f"{template.id}: 原生声音未核验")
    if needs_references and template.reference_capacity <= 0:
        return "unsupported", f"{template.id}: 不收参考图"
    if not profile.production_allowed:
        status = "unverified"
        reasons.append(f"{profile.id}: scope={profile.scope}，不允许生产")
    return status, ("；".join(reasons) if reasons else "能力档案与所选模板一致")
