"""与求解实现独立的验证器。

刻意不 import exact_backend / cpsat_backend：只用冻结问题与输出解重新推导时间、
覆盖、能力、绑定、音轨与目标值。求解器“再跑一次自己”不算验证。
"""
from __future__ import annotations

from typing import Any, Mapping, Sequence

from .capabilities import BindingObligation, slot_assignment
from .problem import Problem
from .solver import Solution, solution_objective
from .types import (Assessment, canonical_hash, protected_projection)


def _verdict(issues: list[str], ok_count: int) -> tuple[str, str]:
    if issues:
        return "fail", "；".join(issues[:6])
    return "pass", f"{ok_count} 项独立核对通过"


def validate_solution(problem: Problem, solution: Solution) -> list[Assessment]:
    out: list[Assessment] = []
    shots = solution.shots
    T = problem.duration_ticks

    def add(check_id: str, issues: list[str], ok: str) -> None:
        verdict, evidence = _verdict(issues, 1)
        out.append(Assessment(check_id, "plan", verdict, evidence if issues else ok,
                              "修复计划或重规划" if issues else None))

    # V01 时间线
    issues = []
    if not shots:
        issues.append("没有可见镜头")
    else:
        if shots[0].start_ticks != 0:
            issues.append("首镜不从 0 开始")
        for left, right in zip(shots, shots[1:]):
            if left.end_ticks != right.start_ticks:
                issues.append(f"{left.id} 与 {right.id} 之间有缺口或重叠")
        if shots[-1].end_ticks != T:
            issues.append(f"末镜结束 {shots[-1].end_ticks} ≠ 总长 {T}")
        if any(s.duration_ticks <= 0 for s in shots):
            issues.append("存在非正时长镜头")
    add("V01_TIMELINE", issues, f"{len(shots)} 镜无缝覆盖 [0,{T})，时长由 end-start 派生")

    # V02 块与变体
    issues = []
    chosen = {c["unit_id"]: c for c in solution.chosen_variants}
    if len(chosen) != len(problem.units):
        issues.append(f"选中块数 {len(chosen)} ≠ {len(problem.units)}")
    by_unit: dict[str, list] = {}
    for shot in shots:
        by_unit.setdefault(shot.unit_id, []).append(shot)
    unit_order = [u.id for u in problem.units]
    if [s.unit_id for s in shots] != sorted([s.unit_id for s in shots], key=unit_order.index):
        issues.append("镜头顺序与规划块顺序不一致")
    for unit in problem.units:
        group = by_unit.get(unit.id, [])
        pick = chosen.get(unit.id)
        if pick is None:
            issues.append(f"{unit.id}: 没有选中变体")
            continue
        variant = next((v for v in unit.variants if v.id == pick["variant_id"]), None)
        if variant is None:
            issues.append(f"{unit.id}: 未知变体 {pick['variant_id']}")
            continue
        if len(group) != len(variant.shots):
            issues.append(f"{unit.id}: 镜头数 {len(group)} ≠ 变体 {len(variant.shots)}")
        for shot, spec in zip(group, variant.shots):
            if shot.shot.id != spec.id or shot.duration_ticks != spec.duration_ticks:
                issues.append(f"{unit.id}: 镜头 {shot.id} 与变体定义漂移")
                break
        if group:
            span = group[-1].end_ticks - group[0].start_ticks
            if span != variant.duration_ticks:
                issues.append(f"{unit.id}: 块时长 {span} ≠ 变体 {variant.duration_ticks}")
    add("V02_UNIT_SELECTION", issues, "每块恰好一个变体，镜头与变体定义一致")

    # V03 生成段
    issues = []
    cursor = 0
    sequence: list[str] = []
    shot_ids = {s.id for s in shots}
    if not solution.segments:
        issues.append("没有生成段")
    for segment in solution.segments:
        if segment.start_ticks != cursor:
            issues.append(f"{segment.id}: 起点 {segment.start_ticks} ≠ {cursor}")
        if segment.end_ticks <= segment.start_ticks:
            issues.append(f"{segment.id}: 非正长度")
        if not segment.shot_ids:
            issues.append(f"{segment.id}: 活动段为空")
        for shot_id in segment.shot_ids:
            if shot_id not in shot_ids:
                issues.append(f"{segment.id}: 未知镜头 {shot_id}")
        group = [s for s in shots if s.id in set(segment.shot_ids)]
        group.sort(key=lambda s: s.start_ticks)
        if group:
            if group[0].start_ticks != segment.start_ticks or group[-1].end_ticks != segment.end_ticks:
                issues.append(f"{segment.id}: 段界与首尾镜头不齐")
            for shot in group:
                if not (segment.start_ticks <= shot.start_ticks and shot.end_ticks <= segment.end_ticks):
                    issues.append(f"{segment.id}: 镜头 {shot.id} 跨段")
        sequence.extend(segment.shot_ids)
        cursor = segment.end_ticks
    if cursor != T:
        issues.append(f"生成段结束 {cursor} ≠ {T}")
    if sequence != [s.id for s in shots]:
        issues.append("生成段未按顺序完整覆盖全部镜头")
    if problem.max_segments and len(solution.segments) > problem.max_segments:
        issues.append(f"生成段数 {len(solution.segments)} 超过上限 {problem.max_segments}")
    add("V03_GENERATION_COVER", issues, f"{len(solution.segments)} 段连续、完整、单射地覆盖所有镜头")

    # V04 时长域与模板
    issues = []
    checked = 0
    for segment in solution.segments:
        template = problem.templates.get(segment.template_id)
        if template is None:
            issues.append(f"{segment.id}: 未知模板 {segment.template_id}")
            continue
        if not template.duration_allowed(segment.duration_ticks):
            issues.append(f"{segment.id}: {segment.duration_ticks} 不在 {template.id} 的合法域")
        if len(segment.shot_ids) > 1 and template.internal_cuts.status != "supported":
            issues.append(f"{segment.id}: 模板不支持内切却含 {len(segment.shot_ids)} 镜")
        checked += 1
    add("V04_TEMPLATE_DOMAIN", issues, f"{checked} 段全部落在模板时长域与能力内")

    # V05 镜头-模板兼容
    issues = []
    shot_index = {s.id: s for s in shots}
    for segment in solution.segments:
        for shot_id in segment.shot_ids:
            shot = shot_index.get(shot_id)
            if shot and not shot.shot.template_allowed(segment.template_id):
                issues.append(f"{segment.id}/{shot_id}: 镜头不允许模板 {segment.template_id}")
    add("V05_TEMPLATE_COMPAT", issues, "所有镜头的允许模板集合包含段模板")

    # V06 绑定
    issues = []
    for segment in solution.segments:
        template = problem.templates[segment.template_id]
        obligations: list[BindingObligation] = []
        for shot_id in segment.shot_ids:
            for binding_id in shot_index[shot_id].shot.binding_ids:
                requirement = problem.bindings.get(binding_id)
                if requirement is None:
                    issues.append(f"{segment.id}: 未知绑定 {binding_id}")
                    continue
                obligations.append(BindingObligation(binding_id, requirement.asset_id,
                                                     requirement.entity_id, requirement.role,
                                                     requirement.required, requirement.asset_type))
        required_ids = {o.id for o in obligations}
        if set(segment.bindings) != required_ids:
            issues.append(f"{segment.id}: 绑定覆盖不一致 {sorted(set(segment.bindings) ^ required_ids)}")
        slots = {slot.id: slot for slot in template.slots}
        if len(set(segment.bindings.values())) != len(segment.bindings):
            issues.append(f"{segment.id}: 同一物理槽被复用")
        for binding_id, slot_id in segment.bindings.items():
            slot = slots.get(slot_id)
            requirement = problem.bindings.get(binding_id)
            if slot is None or requirement is None or slot.role != requirement.role:
                issues.append(f"{segment.id}: {binding_id}→{slot_id} 角色不兼容")
        for slot in template.slots:
            if slot.required and slot.id not in set(segment.bindings.values()):
                issues.append(f"{segment.id}: 必需槽 {slot.id} 为空")
        assets = {problem.bindings[b].asset_id for b in segment.bindings if b in problem.bindings}
        if template.reference_capacity and len(assets) > template.reference_capacity:
            issues.append(f"{segment.id}: 资源并集 {len(assets)} 超过容量 {template.reference_capacity}")
    add("V06_REFERENCE_BINDINGS", issues, "绑定按角色落到具体物理槽，必需槽已填满")

    # V07 音轨
    issues = []
    for span in problem.audio:
        assignment = next((a for a in solution.audio if a.audio_id == span.id), None)
        if assignment is None:
            issues.append(f"{span.id}: 未出现在解中")
            continue
        if assignment.start_ticks != span.start_ticks or assignment.end_ticks != span.end_ticks:
            issues.append(f"{span.id}: 时间被改写（不允许截尾或移位）")
        if problem.no_dialogue and span.kind == "dialogue":
            issues.append(f"{span.id}: 用户禁止对白")
        if problem.no_speech and span.kind in ("dialogue", "voiceover"):
            issues.append(f"{span.id}: 用户禁止语言")
        if span.strategy == "external_mux" and not problem.external_audio_mux:
            issues.append(f"{span.id}: 外部混音能力未核验")
        if span.strategy == "native":
            container = next((g for g in solution.segments if g.id == assignment.segment_id), None)
            if container is None:
                issues.append(f"{span.id}: 原生声音没有归属段")
            elif not (container.start_ticks <= span.start_ticks and span.end_ticks <= container.end_ticks):
                issues.append(f"{span.id}: 原生声音跨段")
            elif problem.templates[container.template_id].audio_generation.status != "supported":
                issues.append(f"{span.id}: 所属模板未声明支持声音")
    for index, span in enumerate(problem.audio):
        if span.allow_same_speaker_overlap or not span.speaker_entity_id:
            continue
        for earlier in problem.audio[:index]:
            if earlier.speaker_entity_id != span.speaker_entity_id:
                continue
            if max(span.start_ticks, earlier.start_ticks) < min(span.end_ticks, earlier.end_ticks):
                issues.append(f"{span.id}: 同说话人重叠")
    add("V07_AUDIO", issues, f"{len(problem.audio)} 条音轨策略与归属正确")

    # V08 持久状态
    issues = []
    state = dict(problem.initial_state)
    for shot in shots:
        for key, value in shot.shot.requires.items():
            if state.get(key) != value:
                issues.append(f"{shot.id}: requires {key}={value}，实际 {state.get(key)}")
        state.update(shot.shot.effects)
    add("V08_PERSISTENT_STATE", issues, "空镜不重置世界状态；省略需显式 effects")

    # V09 事件覆盖
    issues = []
    covered = {e for shot in shots for e in shot.shot.covered_event_ids}
    frozen = problem.metadata.get("required_event_ids") if isinstance(problem.metadata, dict) else None
    if frozen is None:
        # 没有独立冻结的必需事件集时，不能拿候选自己的声明当标准：
        # 候选只要把事件从自己的 covered_event_ids 里删掉就能"通过"。
        out.append(Assessment("V09_EVENT_COVERAGE", "plan", "unverified",
                              "必需事件集未冻结（problem.metadata.required_event_ids 缺失），"
                              "无法判断覆盖是否完整", "先冻结剧情必需事件"))
    else:
        must = {str(e) for e in frozen}
        missing = sorted(must - covered)
        if missing:
            issues.append(f"必需事件未覆盖 {missing[:8]}")
        for shot in shots:
            for marker in shot.shot.event_markers:
                if marker.event_id not in shot.shot.covered_event_ids:
                    issues.append(f"{shot.id}: 事件 {marker.event_id} 未声明覆盖")
                if not (0 <= marker.offset_ticks < shot.duration_ticks):
                    issues.append(f"{shot.id}: 事件偏移越界")
                if not marker.content_evidence:
                    issues.append(f"{shot.id}: 事件缺少内容证据")
        add("V09_EVENT_COVERAGE", issues, f"{len(must)} 个必需事件均有镜头与证据")

    # V10 目标值独立重算
    recomputed = solution_objective(problem, solution)
    issues = [] if recomputed == solution.objective else [
        f"重算 {recomputed} ≠ 报告 {solution.objective}"]
    add("V10_OBJECTIVE_INTEGER", issues, f"整数重算一致：{recomputed}")

    # V11 story 区间
    issues = []
    for choice in solution.chosen_variants:
        unit = next(u for u in problem.units if u.id == choice["unit_id"])
        variant = unit.variant(choice["variant_id"])
        cursor = 0
        ids = []
        for interval in variant.story_intervals:
            if interval.start_offset_ticks != cursor:
                issues.append(f"{variant.id}: 区间缺口")
            cursor = interval.end_offset_ticks
            ids.append(interval.story_id)
        if variant.story_intervals and cursor != variant.duration_ticks:
            issues.append(f"{variant.id}: 区间总长 ≠ 变体总长")
        if variant.story_intervals and ids != list(unit.story_ids):
            issues.append(f"{variant.id}: story 顺序不一致")
    add("V11_STORY_INTERVALS", issues, "每个变体的 story 区间无缺口、顺序与单元一致")

    # V12 标注状态：候选不能单方面把被优化的维度声明成"不适用"来免责。
    # 它**不阻断**生成（标注完整度只限制最优性声明），因此列在 ADVISORY_CHECKS 里。
    gaps: list[str] = []
    declared_na: list[str] = []
    chosen_ids = {choice["variant_id"] for choice in solution.chosen_variants}
    for unit in problem.units:
        for variant in unit.variants:
            if variant.id not in chosen_ids:
                continue
            for shot in variant.shots:
                for dim, feature in shot.feature_profile.items():
                    if feature.state == "known":
                        continue
                    if feature.state == "not_applicable":
                        declared_na.append(f"{shot.id}.{dim}")
                    else:
                        gaps.append(f"{shot.id}.{dim}")
    if gaps or declared_na:
        evidence = []
        if declared_na:
            evidence.append(f"候选声明 not_applicable {len(declared_na)} 处，"
                            f"独立规则不接受、按 unknown 计（{declared_na[0]} …）")
        if gaps:
            evidence.append(f"unknown {len(gaps)} 处（{gaps[0]} …）")
        out.append(Assessment("V13_ANNOTATION_STATE", "plan", "unverified",
                              "；".join(evidence), "补标注后重算；在此之前不得宣称最优"))
    else:
        out.append(Assessment("V13_ANNOTATION_STATE", "plan", "pass",
                              "所有被优化维度的标注完整", None))
    return out


def validate_plan(plan: Mapping[str, Any], *, expected_protected_hash: str | None = None) -> list[Assessment]:
    """CanonicalPlan 级检查：外键、时间分割、哈希方向与字段权限。"""
    out: list[Assessment] = []

    def add(check_id: str, issues: list[str], ok: str) -> None:
        verdict, evidence = _verdict(issues, 1)
        out.append(Assessment(check_id, "plan", verdict, evidence if issues else ok,
                              "修复契约" if issues else None))

    issues: list[str] = []
    for key in ("entities", "assets", "capability_profiles", "story_beats",
                "planning_units", "visible_shots", "generation_segments",
                "transitions", "constraints", "targets"):
        ids = [item["id"] for item in plan.get(key, [])]
        if len(set(ids)) != len(ids):
            issues.append(f"{key}: 重复 ID")
    add("P01_UNIQUE_IDS", issues, "各命名空间 ID 唯一")

    entities = {e["id"] for e in plan["entities"]}
    stories = {s["id"] for s in plan["story_beats"]}
    constraints = {c["id"] for c in plan["constraints"]}
    units = {u["id"] for u in plan["planning_units"]}
    assets = {a["id"] for a in plan["assets"]}
    shots = {s["id"] for s in plan["visible_shots"]}
    issues = []
    for unit in plan["planning_units"]:
        for story in unit["story_ids"]:
            if story not in stories:
                issues.append(f"{unit['id']}: 未知 story {story}")
    for shot in plan["visible_shots"]:
        if shot["unit_id"] not in units:
            issues.append(f"{shot['id']}: 未知 unit")
        if not set(shot["on_screen_entities"]) <= entities:
            issues.append(f"{shot['id']}: 未知 entity")
        if not set(shot["story_ids"]) <= stories:
            issues.append(f"{shot['id']}: 未知 story")
        if not set(shot["identity_constraints"]) <= constraints:
            issues.append(f"{shot['id']}: 未知身份约束")
        for requirement in shot["reference_requirements"]:
            if requirement["asset_id"] not in assets:
                issues.append(f"{shot['id']}: 未知 asset {requirement['asset_id']}")
        if shot.get("generation_segment_id") not in {g["id"] for g in plan["generation_segments"]}:
            issues.append(f"{shot['id']}: generation_segment_id 无法解析")
    for segment in plan["generation_segments"]:
        for binding in segment["reference_bindings"]:
            if binding["asset_id"] not in assets:
                issues.append(f"{segment['id']}: 绑定未知 asset")
        if not set(segment["visible_shot_ids"]) <= shots:
            issues.append(f"{segment['id']}: 未知镜头")
    for span in plan["audio_spans"]:
        if span["source_asset_id"] and span["source_asset_id"] not in assets:
            issues.append(f"{span['id']}: 未知音频资产")
        if span["speaker_entity_id"] and span["speaker_entity_id"] not in entities:
            issues.append(f"{span['id']}: 未知说话人（说话人可以不出镜，但必须可解析）")
    add("P02_FOREIGN_KEYS", issues, "实体/资产/剧情/单元/镜头/音轨外键全部可解析")

    issues = []
    duration = plan["duration_ticks"]
    for key in ("planning_units", "visible_shots", "generation_segments"):
        cursor = 0
        for item in plan[key]:
            if item["start_ticks"] != cursor:
                issues.append(f"{key}: 时间线缺口/重叠")
                break
            if item["end_ticks"] <= item["start_ticks"]:
                issues.append(f"{key}: 非正区间")
                break
            cursor = item["end_ticks"]
        if cursor != duration:
            issues.append(f"{key}: 结束 {cursor} ≠ {duration}")
    add("P03_PARTITIONS", issues, "三条时间线都无缝覆盖全片")

    issues = []
    if len(plan["transitions"]) != len(plan["visible_shots"]) - 1:
        issues.append("硬切数量不等于可见镜数-1")
    for index, cut in enumerate(plan["transitions"]):
        left, right = plan["visible_shots"][index], plan["visible_shots"][index + 1]
        if (cut["from_shot_id"], cut["to_shot_id"], cut["at_ticks"]) != (
                left["id"], right["id"], right["start_ticks"]):
            issues.append(f"{cut['id']}: 切点与相邻镜头不一致")
    add("P04_CUT_COUNTS", issues,
        f"{len(plan['visible_shots'])} 可见镜 / {len(plan['transitions'])} 切点 / "
        f"{len(plan['generation_segments'])} 次生成（三类分别计数）")

    issues = []
    recomputed = canonical_hash(protected_projection(plan))
    stored = plan.get("protected_hash")
    if expected_protected_hash and stored != expected_protected_hash:
        issues.append("protected_hash 与预期不符")
    if stored and recomputed != stored:
        issues.append("protected_hash 无法重算")
    add("P05_PROTECTED_HASH", issues, f"保护投影可重算：{stored}")

    issues = []
    for shot in plan["visible_shots"]:
        for field in shot.get("editable_fields", []):
            if field == "*" or field.startswith("*"):
                issues.append(f"{shot['id']}: 通配符修改权限")
            elif field not in ("description.surface_wording", ""):
                issues.append(f"{shot['id']}: 未允许的修改路径 {field}")
    add("P06_EDITABLE_FIELDS", issues, "只允许表述细化，拒绝通配符")

    issues = []
    snapshots = plan.get("provenance", {}).get("input_hashes", {})
    if "targets" in snapshots and canonical_hash(plan["targets"]) != snapshots["targets"]:
        issues.append("targets 与其冻结摘要不一致")
    if "capabilities" in snapshots and canonical_hash(plan["capability_profiles"]) != snapshots["capabilities"]:
        issues.append("capability 快照与其摘要不一致")
    if "request" in snapshots:
        if canonical_hash(plan["provenance"]["request_snapshot"]) != snapshots["request"]:
            issues.append("request 快照与其摘要不一致")
    add("P07_FROZEN_SNAPSHOTS", issues, "可读快照与摘要一致，旧摘要不能冒充新内容")

    return out


#: 这些检查"没做到"不等于不能生成，只等于**不能宣称最优/不能宣称已验证**。
#: 准入只看必需项；这里的项进 advisories，必须在报告里显式列出，不能说成 pass。
ADVISORY_CHECKS = {
    "V13_ANNOTATION_STATE": "标注完整度只限制最优性声明，不是生成前必需检查",
    "C13_FRAME_ALIGNMENT": "帧精确只能成片后观测",
}


def render_admission(assessments: Sequence[Assessment], *,
                     allow_experimental: bool = False) -> tuple[str, list[str]]:
    """生成前准入：必需的硬条件与能力必须 pass；成片观察与咨询项不参与。"""
    blockers: list[str] = []
    for item in assessments:
        if item.layer not in ("plan", "execution", "compiled"):
            continue
        if item.check_id in ADVISORY_CHECKS:
            continue
        if item.verdict in ("fail",):
            blockers.append(f"{item.check_id}:{item.verdict}")
        elif item.verdict in ("unsupported",):
            blockers.append(f"{item.check_id}:{item.verdict}")
        elif item.verdict == "unverified" and not allow_experimental:
            blockers.append(f"{item.check_id}:unverified")
    return ("blocked" if blockers else "allowed"), blockers


def advisory_codes(assessments: Sequence[Assessment]) -> list[str]:
    """列出非阻断但"没做到"的检查，供报告如实披露。"""
    return [f"{item.check_id}:{item.verdict}" for item in assessments
            if item.check_id in ADVISORY_CHECKS and item.verdict != "pass"]
