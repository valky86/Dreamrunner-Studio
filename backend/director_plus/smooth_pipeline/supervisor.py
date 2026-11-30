"""Two-Tier Final Supervision Gate for smooth_pipeline (Stage 7).

Tier A: Deterministic Auditor (0 tokens, under 5ms execution):
- Shot-count vs. duration feasibility (>2 shots requires duration_ms > 4000, sub-shots >= 1450ms).
- Total duration match against target plan and 17k+5 render ladder validity.
- Speaking-rate guard (<= 3.0 words/sec EN, <= 5.0 chars/sec ZH, 400ms breath buffer).
- Zero dropped dialogue beats from Stage 1.
- Anchor & R2V integrity (optical header, invariant wardrobe, zero characters in PILLOW_BLANK).
- CFG-1 soft-negative scan and prompt word count ceiling (<= 180 words/clip).
- Directing technique verification (assigned skills reflected in clip specification).
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Sequence

logger = logging.getLogger(__name__)

from .anchors import AnchorRegistry
from .cost_adapter import check_modular_congruence
from .reconcile import (
    FEASIBILITY_2_SHOT_MAX_MS,
    MIN_SUBSHOT_MS,
    reconcile_slot_sub_cuts,
)
from .schemas import (
    BeatClassification,
    LADDER_MS,
    MacroTemplateType,
    ShotRole,
    SkeletonPlan,
    TemplateSlot,
)

#: Regex scanning for soft negatives that trigger diffusion attention collapse at CFG 1
SOFT_NEGATIVE_REGEX: re.Pattern = re.compile(
    r"\b(without\s+(?:any\s+)?(?:looking|moving|blinking|speaking|sound|motion|people|faces?)|"
    r"nobody\s+(?:in\s+sight|around|visible)|"
    r"camera\s+does\s+not\s+move|does\s+not\s+move|doesn't\s+move|"
    r"empty\s+of\s+(?:people|objects|crowd)|"
    r"absence\s+of\s+(?:people|sound|light)|"
    r"devoid\s+of\s+(?:people|faces)|"
    r"no\s+one\s+(?:around|visible))\b",
    re.IGNORECASE,
)

#: Common automatic repairs for soft negatives
SOFT_NEGATIVE_REPAIRS: dict[str, str] = {
    "camera does not move": "camera is fixed",
    "camera doesn't move": "camera is locked",
    "does not move": "remains static",
    "doesn't move": "remains static",
    "without looking": "gazing forward",
    "without moving": "standing still",
    "without sound": "in quiet stillness",
}


@dataclass
class SpeakingRateConfig:
    max_words_per_sec_en: float = 3.0
    max_chars_per_sec_zh: float = 5.0
    breath_buffer_ms: int = 400


@dataclass
class SupervisionFinding:
    severity: str  # "error" | "warning" | "repaired"
    category: str  # e.g., "speaking_rate", "feasibility", "dropped_dialogue", "anchor_integrity", "cfg1_negatives", "prompt_length"
    clip_id: str
    message: str
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "severity": self.severity,
            "category": self.category,
            "clip_id": self.clip_id,
            "message": self.message,
            "details": self.details,
        }


@dataclass
class SupervisionReport:
    passed: bool
    tier_a_passed: bool
    tier_b_passed: bool = True
    repaired_count: int = 0
    findings: list[SupervisionFinding] = field(default_factory=list)

    @property
    def error_count(self) -> int:
        return sum(1 for f in self.findings if f.severity == "error")

    @property
    def warning_count(self) -> int:
        return sum(1 for f in self.findings if f.severity == "warning")

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "tier_a_passed": self.tier_a_passed,
            "tier_b_passed": self.tier_b_passed,
            "error_count": self.error_count,
            "warning_count": self.warning_count,
            "repaired_count": self.repaired_count,
            "findings": [f.to_dict() for f in self.findings],
        }


def is_chinese_text(text: str) -> bool:
    """Detects if text contains Chinese ideographs."""
    return bool(re.search(r"[\u4e00-\u9fff]", text))


def check_speaking_rate(
    dialogue_line: str,
    duration_ms: int,
    config: SpeakingRateConfig | None = None,
    clip_id: str = "",
    auto_repair: bool = False,
) -> tuple[SupervisionFinding | None, int | None]:
    """Enforces speaking rate ceiling to prevent MiniMax H3 voice clipping or fast-forward distortion.

    Deducts a breath buffer of 400ms.
    - English: <= 3.0 words/sec
    - Chinese: <= 5.0 characters/sec
    Returns (SupervisionFinding | None, repaired_duration_ms | None).
    """
    cfg = config or SpeakingRateConfig()
    cleaned_line = dialogue_line.strip()
    if not cleaned_line:
        return None, None

    usable_ms = max(0, duration_ms - cfg.breath_buffer_ms)
    usable_sec = usable_ms / 1000.0

    if usable_sec <= 0.0:
        return (
            SupervisionFinding(
                severity="error",
                category="speaking_rate",
                clip_id=clip_id,
                message=(
                    f"Clip duration {duration_ms}ms is too short for speech "
                    f"(<= {cfg.breath_buffer_ms}ms breath buffer)."
                ),
                details={"duration_ms": duration_ms, "dialogue": cleaned_line},
            ),
            None,
        )

    is_zh = is_chinese_text(cleaned_line)
    if is_zh:
        char_count = len(re.findall(r"[\u4e00-\u9fff0-9a-zA-Z]", cleaned_line))
        chars_per_sec = char_count / usable_sec
        max_allowed = int(usable_sec * cfg.max_chars_per_sec_zh)
        is_breach = chars_per_sec > cfg.max_chars_per_sec_zh
        needed_sec = (char_count / cfg.max_chars_per_sec_zh) + (cfg.breath_buffer_ms / 1000.0)
    else:
        words = re.findall(r"\b[a-zA-Z0-9']+\b", cleaned_line)
        word_count = len(words)
        words_per_sec = word_count / usable_sec
        max_allowed = int(usable_sec * cfg.max_words_per_sec_en)
        is_breach = words_per_sec > cfg.max_words_per_sec_en
        needed_sec = (word_count / cfg.max_words_per_sec_en) + (cfg.breath_buffer_ms / 1000.0)

    if not is_breach:
        return None, None

    needed_ms = round(needed_sec * 1000)
    bumped_step = next((step for step in LADDER_MS if step >= needed_ms), None)

    if auto_repair and bumped_step is not None and bumped_step <= 5875:
        return (
            SupervisionFinding(
                severity="repaired",
                category="speaking_rate",
                clip_id=clip_id,
                message=(
                    f"Speaking-rate breach: auto-bumped clip duration from {duration_ms}ms to "
                    f"{bumped_step}ms to accommodate {char_count if is_zh else word_count} "
                    f"{'chars' if is_zh else 'words'} cleanly without speech clipping."
                ),
                details={
                    "old_duration_ms": duration_ms,
                    "repaired_duration_ms": bumped_step,
                    "needed_ms": needed_ms,
                },
            ),
            bumped_step,
        )

    unit_str = "chars/s" if is_zh else "words/s"
    rate_val = chars_per_sec if is_zh else words_per_sec
    ceil_val = cfg.max_chars_per_sec_zh if is_zh else cfg.max_words_per_sec_en
    count_val = char_count if is_zh else word_count
    unit_name = "chars" if is_zh else "words"

    return (
        SupervisionFinding(
            severity="error",
            category="speaking_rate",
            clip_id=clip_id,
            message=(
                f"{'Chinese' if is_zh else 'English'} dialogue speaking rate ({rate_val:.2f} {unit_str}) exceeds "
                f"ceiling of {ceil_val} {unit_str}. Contains {count_val} {unit_name} in {usable_sec:.2f}s usable time "
                f"(max allowed: {max_allowed} {unit_name})."
            ),
            details={
                "count": count_val,
                "usable_sec": usable_sec,
                "rate": rate_val,
                "max_allowed": max_allowed,
                "needed_ms": needed_ms,
            },
        ),
        None,
    )


def check_feasibility(slot: TemplateSlot) -> list[SupervisionFinding]:
    """Audits shot-count vs. duration feasibility and auto-repairs via reconcile_slot_sub_cuts."""
    findings: list[SupervisionFinding] = []
    if not slot.sub_cuts:
        return findings

    cut_count = len(slot.sub_cuts)
    dur = slot.duration_ticks

    # Feasibility rules
    has_feasibility_violation = False
    if cut_count > 2 and dur <= FEASIBILITY_2_SHOT_MAX_MS:
        has_feasibility_violation = True
    elif cut_count > 1 and dur <= 3042:
        has_feasibility_violation = True
    elif any(sc.duration_ticks < MIN_SUBSHOT_MS for sc in slot.sub_cuts):
        has_feasibility_violation = True

    if has_feasibility_violation:
        old_count = cut_count
        reconcile_slot_sub_cuts(slot)
        new_count = len(slot.sub_cuts)
        findings.append(
            SupervisionFinding(
                severity="repaired",
                category="feasibility",
                clip_id=slot.slot_id,
                message=(
                    f"Feasibility violation on {dur}ms clip: clamped from "
                    f"{old_count} cuts down to {new_count} cuts "
                    f"(min {MIN_SUBSHOT_MS}ms per cut)."
                ),
                details={
                    "duration_ticks": dur,
                    "old_cut_count": old_count,
                    "repaired_cut_count": new_count,
                    "sub_cut_durations": [sc.duration_ticks for sc in slot.sub_cuts],
                },
            )
        )
    return findings


def rebalance_total_duration_to_target(
    skeleton: SkeletonPlan,
    target_duration_s: float,
    tolerance_ms: int = 2333,
    registry: AnchorRegistry | None = None,
) -> list[SupervisionFinding]:
    """Deterministically trims or expands slots on the ladder if plan drifts from target duration."""
    findings: list[SupervisionFinding] = []
    target_ms = round(target_duration_s * 1000)

    # 1. Over-budget rebalancing: trim longest candidates down by one ladder step
    for _ in range(8):
        if skeleton.total_ticks <= target_ms + tolerance_ms:
            break

        candidates = [
            s for s in skeleton.slots
            if not s.is_pillow
            and s.role != ShotRole.hero_packshot
            and not s.allow_dialogue
            and s.duration_ticks >= 3750
        ]
        if not candidates:
            break

        # Pick the longest slot to trim down by one ladder step
        chosen = max(candidates, key=lambda s: s.duration_ticks)
        curr_idx = LADDER_MS.index(chosen.duration_ticks)
        if curr_idx <= 0:
            break

        prev_step = LADDER_MS[curr_idx - 1]
        old_dur = chosen.duration_ticks
        chosen.duration_ticks = prev_step

        # Step-down cascade: immediately reconcile sub-shot capacity
        # (e.g. 4458ms 3-shot dropped to 3750ms clamps to 2-shot micro-chop,
        # and 3750ms 2-shot dropped to 3042ms clamps to 1 clean take)
        reconcile_slot_sub_cuts(chosen)
        if registry:
            chosen.final_compiled_prompt = registry.compile_prompt(
                chosen,
                character_id=chosen.dialogue_speaker or None,
                action_prose=chosen.raw_action_prose or (chosen.sub_cuts[0].action_prose if chosen.sub_cuts else ""),
            )

        findings.append(
            SupervisionFinding(
                severity="repaired",
                category="target_duration",
                clip_id=chosen.slot_id,
                message=(
                    f"Target duration drift (over-budget): rebalanced slot {chosen.slot_id} duration from {old_dur}ms to {prev_step}ms "
                    f"to prevent target budget overshoot (target: {target_duration_s}s)."
                ),
                details={"old_duration_ticks": old_dur, "new_duration_ticks": prev_step, "sub_cuts": len(chosen.sub_cuts)},
            )
        )

    # 2. Under-budget rebalancing: expand shortest candidates up by one ladder step (up to 5875ms)
    for _ in range(8):
        if skeleton.total_ticks >= target_ms - tolerance_ms:
            break

        candidates = [
            s for s in skeleton.slots
            if not s.is_pillow
            and s.role != ShotRole.hero_packshot
            and not s.allow_dialogue
            and s.duration_ticks < 5875
        ]
        if not candidates:
            break

        # Pick the shortest candidate to bump up by one ladder step
        chosen = min(candidates, key=lambda s: s.duration_ticks)
        curr_idx = LADDER_MS.index(chosen.duration_ticks)
        if curr_idx >= len(LADDER_MS) - 1:
            break

        next_step = LADDER_MS[curr_idx + 1]
        old_dur = chosen.duration_ticks
        chosen.duration_ticks = next_step

        reconcile_slot_sub_cuts(chosen)
        if registry:
            chosen.final_compiled_prompt = registry.compile_prompt(
                chosen,
                character_id=chosen.dialogue_speaker or None,
                action_prose=chosen.raw_action_prose or (chosen.sub_cuts[0].action_prose if chosen.sub_cuts else ""),
            )

        findings.append(
            SupervisionFinding(
                severity="repaired",
                category="target_duration",
                clip_id=chosen.slot_id,
                message=(
                    f"Target duration drift (under-budget): rebalanced slot {chosen.slot_id} duration from {old_dur}ms to {next_step}ms "
                    f"to meet target budget (target: {target_duration_s}s)."
                ),
                details={"old_duration_ticks": old_dur, "new_duration_ticks": next_step, "sub_cuts": len(chosen.sub_cuts)},
            )
        )

    # Re-synchronize start_ticks across all slots so timeline is contiguous
    cursor = 0
    for slot in skeleton.slots:
        slot.start_ticks = cursor
        cursor += slot.duration_ticks

    return findings


def check_ladder_and_total_duration(
    skeleton: SkeletonPlan,
    target_duration_s: float | None = None,
    tolerance_ms: int = 2333,
    auto_repair: bool = False,
    registry: AnchorRegistry | None = None,
) -> list[SupervisionFinding]:
    """Verifies that all slots snap strictly to LADDER_MS and total matches target duration."""
    findings: list[SupervisionFinding] = []

    for slot in skeleton.slots:
        if slot.duration_ticks not in LADDER_MS:
            findings.append(
                SupervisionFinding(
                    severity="error",
                    category="ladder_validity",
                    clip_id=slot.slot_id,
                    message=f"Slot duration {slot.duration_ticks}ms is not a legal 17k+5 ladder value.",
                    details={"legal_ladder_ms": list(LADDER_MS)},
                )
            )

    # Modular congruence
    is_congruent = check_modular_congruence(skeleton.total_ticks, len(skeleton.slots))
    if not is_congruent:
        findings.append(
            SupervisionFinding(
                severity="warning",
                category="ladder_congruence",
                clip_id="plan",
                message="Plan total frames does not satisfy (total_frames - 5*segments) % 17 == 0.",
                details={"total_ticks": skeleton.total_ticks, "segments": len(skeleton.slots)},
            )
        )

    # Target duration comparison and drift check
    if target_duration_s is not None and target_duration_s > 0:
        target_ms = round(target_duration_s * 1000)
        diff_ms = abs(skeleton.total_ticks - target_ms)

        if auto_repair and diff_ms > tolerance_ms:
            rebalance_findings = rebalance_total_duration_to_target(
                skeleton,
                target_duration_s,
                tolerance_ms=tolerance_ms,
                registry=registry,
            )
            findings.extend(rebalance_findings)
            diff_ms = abs(skeleton.total_ticks - target_ms)

        if diff_ms > tolerance_ms:
            findings.append(
                SupervisionFinding(
                    severity="error" if diff_ms > 4500 else "warning",
                    category="target_duration",
                    clip_id="plan",
                    message=(
                        f"Plan runtime {skeleton.total_seconds:.2f}s differs from target "
                        f"{target_duration_s:.2f}s by {diff_ms / 1000.0:.2f}s (target budget drift)."
                    ),
                    details={"total_ticks": skeleton.total_ticks, "target_ms": target_ms, "diff_ms": diff_ms},
                )
            )

    return findings


def check_dropped_dialogue(
    spine_beats: Sequence[BeatClassification | Mapping[str, Any]],
    slots: Sequence[TemplateSlot],
) -> list[SupervisionFinding]:
    """Guarantees zero dropped dialogue beats from Stage 1."""
    findings: list[SupervisionFinding] = []
    slots_by_beat: dict[str, list[TemplateSlot]] = {}
    for slot in slots:
        slots_by_beat.setdefault(slot.beat_id, []).append(slot)

    for b in spine_beats:
        has_dial = (
            b.has_dialogue if isinstance(b, BeatClassification)
            else bool(b.get("has_dialogue") or b.get("dialogue") or b.get("dialogue_text"))
        )
        if not has_dial:
            continue

        beat_id = b.beat_id if isinstance(b, BeatClassification) else str(b.get("beat_id") or b.get("id"))
        beat_slots = slots_by_beat.get(beat_id, [])

        has_active_dialogue_slot = False
        for s in beat_slots:
            if s.allow_dialogue and (s.dialogue_line.strip() or "<d>" in s.final_compiled_prompt):
                has_active_dialogue_slot = True
                break

        if not has_active_dialogue_slot:
            dial_text = (
                b.dialogue_text if isinstance(b, BeatClassification)
                else str(b.get("dialogue_text") or b.get("dialogue") or "")
            )
            findings.append(
                SupervisionFinding(
                    severity="error",
                    category="dropped_dialogue",
                    clip_id=beat_slots[0].slot_id if beat_slots else f"beat_{beat_id}",
                    message=f"Beat {beat_id} has spoken dialogue but zero clips have allow_dialogue=True with text.",
                    details={"beat_id": beat_id, "dialogue_text": dial_text},
                )
            )

    return findings


def check_anchor_and_r2v_integrity(
    slot: TemplateSlot,
    registry: AnchorRegistry,
) -> list[SupervisionFinding]:
    """Audits prompt headers, character consistency, R2V bindings, and pillow shot purity."""
    findings: list[SupervisionFinding] = []
    prompt = slot.final_compiled_prompt

    # Optical header verification
    if "Live-action, photorealistic 35mm film" not in prompt:
        findings.append(
            SupervisionFinding(
                severity="error",
                category="anchor_integrity",
                clip_id=slot.slot_id,
                message="Clip prompt is missing standard 35mm optical header.",
            )
        )

    # PILLOW_BLANK must never carry character tokens or @imageN bindings
    if slot.is_pillow or slot.template_type == MacroTemplateType.PILLOW_BLANK:
        if "@image" in prompt:
            findings.append(
                SupervisionFinding(
                    severity="error",
                    category="anchor_integrity",
                    clip_id=slot.slot_id,
                    message="PILLOW_BLANK clip erroneously references R2V @image character tag.",
                    details={"prompt": prompt},
                )
            )
        for char in registry.characters.values():
            if char.name.lower() in prompt.lower():
                findings.append(
                    SupervisionFinding(
                        severity="error",
                        category="anchor_integrity",
                        clip_id=slot.slot_id,
                        message=f"PILLOW_BLANK clip erroneously references character name '{char.name}'.",
                        details={"character": char.name},
                    )
                )

    # R2V prompt binding reference check
    if slot.r2v_bindings:
        for tag in slot.r2v_bindings.keys():
            if tag not in prompt:
                findings.append(
                    SupervisionFinding(
                        severity="error",
                        category="anchor_integrity",
                        clip_id=slot.slot_id,
                        message=f"R2V clip binds tag '{tag}' but tag is not referenced in compiled prompt.",
                        details={"r2v_bindings": slot.r2v_bindings},
                    )
                )

    return findings


def check_cfg1_negatives_and_length(
    slot: TemplateSlot,
    auto_repair: bool = True,
) -> list[SupervisionFinding]:
    """Audits prompt length ceiling (<= 180 words) and strips CFG-1 soft negatives."""
    findings: list[SupervisionFinding] = []
    prompt = slot.final_compiled_prompt
    if not prompt:
        return findings

    # CFG-1 Soft-negative detection
    matches = SOFT_NEGATIVE_REGEX.findall(prompt)
    if matches:
        if auto_repair:
            repaired_prompt = prompt
            for match in matches:
                lower_match = match.lower()
                replacement = SOFT_NEGATIVE_REPAIRS.get(lower_match, "")
                repaired_prompt = re.sub(re.escape(match), replacement, repaired_prompt, flags=re.IGNORECASE)
            # Clean up double spaces
            repaired_prompt = re.sub(r"\s{2,}", " ", repaired_prompt).strip()
            slot.final_compiled_prompt = repaired_prompt
            findings.append(
                SupervisionFinding(
                    severity="repaired",
                    category="cfg1_negatives",
                    clip_id=slot.slot_id,
                    message=f"Detected and auto-repaired {len(matches)} soft negative(s) for CFG 1 compliance: {matches}",
                    details={"matches": matches},
                )
            )
        else:
            findings.append(
                SupervisionFinding(
                    severity="warning",
                    category="cfg1_negatives",
                    clip_id=slot.slot_id,
                    message=f"Detected soft negative phrases that may cause CFG 1 defects: {matches}",
                    details={"matches": matches},
                )
            )

    # Word count ceiling audit scaled by sub-cut count and dialogue presence
    # 1-cut non-dialogue <= 140 words; 1-cut with dialogue <= 190 words
    # 2-cut <= 200 words; 3-cut <= 250 words
    cut_count = len(slot.sub_cuts) if slot.sub_cuts else 1
    if cut_count >= 3:
        max_words = 250
    elif cut_count == 2:
        max_words = 200
    elif slot.allow_dialogue:
        max_words = 190
    else:
        max_words = 140

    words = re.findall(r"\b\w+\b", slot.final_compiled_prompt)
    if len(words) > max_words:
        findings.append(
            SupervisionFinding(
                severity="warning",
                category="prompt_length",
                clip_id=slot.slot_id,
                message=(
                    f"Clip prompt exceeds recommended {max_words}-word ceiling for "
                    f"{cut_count}-cut clip ({len(words)} words)."
                ),
                details={"word_count": len(words), "limit": max_words, "sub_cuts": cut_count},
            )
        )

    return findings


def check_directing_technique(slot: TemplateSlot) -> list[SupervisionFinding]:
    """Verifies that Stage 3 assigned skills are recorded in clip metadata."""
    findings: list[SupervisionFinding] = []
    # If slot has assigned skills, verify they are properly recorded
    if not slot.assigned_skills and not slot.is_pillow and slot.template_type != MacroTemplateType.PILLOW_BLANK:
        findings.append(
            SupervisionFinding(
                severity="warning",
                category="directing_technique",
                clip_id=slot.slot_id,
                message="Slot has no assigned directing cinematography skills.",
            )
        )
    return findings


def audit_tier_a(
    skeleton: SkeletonPlan,
    spine_beats: Sequence[BeatClassification | Mapping[str, Any]],
    registry: AnchorRegistry,
    *,
    target_duration_s: float | None = None,
    tolerance_ms: int = 2333,
    speaking_rate_cfg: SpeakingRateConfig | None = None,
    auto_repair: bool = True,
) -> SupervisionReport:
    """Executes Tier A Deterministic Auditor (0 tokens, under 5ms execution).

    Hard gates:
    1. Feasibility & sub-shot capacity (auto-repaired via reconcile_slot_sub_cuts)
    2. Ladder compliance & total duration match (auto-rebalanced against target)
    3. Speaking-rate vs. clip duration guard (auto-bumped to ladder step if feasible)
    4. Zero dropped dialogue beats
    5. Anchor & R2V integrity
    6. CFG-1 soft-negative scan and scaled prompt word count ceiling
    7. Directing technique recording
    """
    findings: list[SupervisionFinding] = []
    repaired_count = 0
    repaired_slot_ids: set[str] = set()

    # 1. Feasibility check (with auto-repair)
    for slot in skeleton.slots:
        feasibility_findings = check_feasibility(slot)
        for f in feasibility_findings:
            if f.severity == "repaired":
                repaired_count += 1
                repaired_slot_ids.add(slot.slot_id)
            findings.append(f)

    # 2. Speaking-rate check (with ladder auto-bump)
    # MUST run BEFORE rebalance_total_duration_to_target so that any duration bumps
    # are factored into the plan's total duration before rebalancing against the target budget.
    for slot in skeleton.slots:
        if slot.allow_dialogue and slot.dialogue_line.strip():
            dial_dur_ms = slot.sub_cuts[0].duration_ticks if slot.sub_cuts else slot.duration_ticks
            sr_finding, new_dur = check_speaking_rate(
                slot.dialogue_line,
                dial_dur_ms,
                config=speaking_rate_cfg,
                clip_id=slot.slot_id,
                auto_repair=auto_repair,
            )
            if sr_finding:
                findings.append(sr_finding)
                if sr_finding.severity == "repaired" and new_dur is not None:
                    slot.duration_ticks = new_dur
                    reconcile_slot_sub_cuts(slot)
                    repaired_slot_ids.add(slot.slot_id)
                    repaired_count += 1

    # Recalculate start_ticks across all slots if any ladder bumps occurred
    cursor = 0
    for slot in skeleton.slots:
        slot.start_ticks = cursor
        cursor += slot.duration_ticks

    # 3. Ladder & Total duration check (with rebalancing auto-repair for over- and under-budget)
    ladder_findings = check_ladder_and_total_duration(
        skeleton,
        target_duration_s=target_duration_s,
        tolerance_ms=tolerance_ms,
        auto_repair=auto_repair,
        registry=registry,
    )
    for f in ladder_findings:
        if f.severity == "repaired":
            repaired_count += 1
            if f.clip_id != "plan":
                repaired_slot_ids.add(f.clip_id)
        findings.append(f)

    # 4. Zero dropped dialogue check
    findings.extend(check_dropped_dialogue(spine_beats, skeleton.slots))

    # 5. Anchor & R2V integrity check
    for slot in skeleton.slots:
        findings.extend(check_anchor_and_r2v_integrity(slot, registry))

    # 6. CFG-1 Soft-negative & scaled prompt length check
    for slot in skeleton.slots:
        cfg_findings = check_cfg1_negatives_and_length(slot, auto_repair=auto_repair)
        for f in cfg_findings:
            if f.severity == "repaired":
                repaired_count += 1
                repaired_slot_ids.add(slot.slot_id)
            findings.append(f)

    # 7. Directing technique recording verification
    for slot in skeleton.slots:
        findings.extend(check_directing_technique(slot))

    # RE-COMPILE STAGE 5 PROMPTS FOR ANY SLOTS MUTATED BY TIER A REPAIRS
    slot_map = {s.slot_id: s for s in skeleton.slots}
    for s_id in repaired_slot_ids:
        s = slot_map[s_id]
        s.final_compiled_prompt = registry.compile_prompt(
            s,
            character_id=s.dialogue_speaker or None,
            action_prose=s.raw_action_prose or (s.sub_cuts[0].action_prose if s.sub_cuts else ""),
        )

    # Calculate overall tier_a pass verdict (must have 0 errors)
    has_errors = any(f.severity == "error" for f in findings)
    tier_a_passed = not has_errors

    return SupervisionReport(
        passed=tier_a_passed,
        tier_a_passed=tier_a_passed,
        repaired_count=repaired_count,
        findings=findings,
    )


#: Permitted fields that Tier B semantic critic can patch (durations, scales, cut counts are immutable)
ALLOWED_PATCH_FIELDS: set[str] = {
    "subject_action",
    "camera_move",
    "ending_state",
    "overall_soundscape",
    "dialogue_line",
}


def build_storyboard_summary(
    skeleton: SkeletonPlan,
    spine_beats: Sequence[BeatClassification | Mapping[str, Any]],
    registry: AnchorRegistry,
) -> dict[str, Any]:
    """Builds a compact summary table of the narrative spine and clip slots for the semantic critic."""
    beats_summary = []
    for b in spine_beats:
        if isinstance(b, BeatClassification):
            beats_summary.append({
                "beat_id": b.beat_id,
                "tension": b.tension,
                "action": b.action_summary,
                "has_dialogue": b.has_dialogue,
                "dialogue_text": b.dialogue_text,
                "role": "still_life_cutaway" if b.role == "pillow_shot" else b.role,
            })
        else:
            r_str = str(b.get("role") or "")
            beats_summary.append({
                "beat_id": str(b.get("beat_id") or b.get("id") or ""),
                "tension": float(b.get("tension", 0.5)),
                "action": str(b.get("action_summary") or b.get("action") or ""),
                "has_dialogue": bool(b.get("has_dialogue")),
                "dialogue_text": str(b.get("dialogue_text") or ""),
                "role": "still_life_cutaway" if r_str == "pillow_shot" else r_str,
            })

    clips_summary = []
    for slot in skeleton.slots:
        sub_list = []
        if slot.sub_cuts:
            for sc in slot.sub_cuts:
                r_val = sc.role.value if hasattr(sc.role, "value") else str(sc.role)
                if r_val == "pillow_shot":
                    r_val = "still_life_cutaway"
                sub_list.append({
                    "sub_index": sc.cut_index - 1,
                    "scale": sc.scale.value if hasattr(sc.scale, "value") else str(sc.scale),
                    "role": r_val,
                    "action": sc.action_prose,
                    "camera_move": sc.camera_movement,
                    "ending_state": sc.ending_state,
                })

        raw_template = slot.template_type.value if hasattr(slot.template_type, "value") else str(slot.template_type)
        display_template = "STILL_LIFE_CUTAWAY" if (slot.is_pillow or raw_template == MacroTemplateType.PILLOW_BLANK.value) else raw_template

        clips_summary.append({
            "clip_id": slot.slot_id,
            "beat_id": slot.beat_id,
            "template_type": display_template,
            "scale": slot.scale.value if hasattr(slot.scale, "value") else str(slot.scale),
            "entry_vector": slot.entry_vector,
            "exit_vector": slot.exit_vector,
            "subject_action": slot.raw_action_prose or (slot.sub_cuts[0].action_prose if slot.sub_cuts else ""),
            "camera_move": slot.camera_movement,
            "ending_state": slot.ending_state,
            "overall_soundscape": slot.overall_soundscape,
            "assigned_skills": list(slot.assigned_skills),
            "dialogue_line": slot.dialogue_line if slot.allow_dialogue else None,
            "sub_shots": sub_list,
        })

    return {
        "benchmark_film": registry.benchmark_film,
        "scene_context": registry.scene_context,
        "narrative_spine": beats_summary,
        "storyboard_clips": clips_summary,
    }


def apply_surgical_patches(
    skeleton: SkeletonPlan,
    registry: AnchorRegistry,
    issues: list[dict[str, Any]],
) -> list[str]:
    """Applies surgical field patches to affected slots without modifying timing/scales.

    Returns the list of patched slot IDs.
    """
    patched_slot_ids: set[str] = set()
    slot_map = {s.slot_id: s for s in skeleton.slots}

    for issue in issues:
        clip_id = str(issue.get("clip_id") or "")
        slot = slot_map.get(clip_id)
        if not slot:
            continue

        patch = issue.get("patch") or {}
        if not isinstance(patch, dict):
            continue

        # Filter strictly by allowed patch fields
        valid_patch = {k: v for k, v in patch.items() if k in ALLOWED_PATCH_FIELDS and isinstance(v, str)}
        if not valid_patch:
            continue

        # Pillow Shot Purity Guard: strictly sanitize character names and accidental "pillow" tokens
        if slot.is_pillow or slot.template_type == MacroTemplateType.PILLOW_BLANK:
            for char in registry.characters.values():
                if "subject_action" in valid_patch and char.name.lower() in valid_patch["subject_action"].lower():
                    valid_patch["subject_action"] = re.sub(
                        rf"\b{re.escape(char.name)}(?:'s)?\b",
                        "the quiet atelier workspace",
                        valid_patch["subject_action"],
                        flags=re.IGNORECASE,
                    )
                if "ending_state" in valid_patch and char.name.lower() in valid_patch["ending_state"].lower():
                    valid_patch["ending_state"] = re.sub(
                        rf"\b{re.escape(char.name)}(?:'s)?\b",
                        "the quiet space",
                        valid_patch["ending_state"],
                        flags=re.IGNORECASE,
                    )
            for k in ("subject_action", "camera_move", "ending_state", "overall_soundscape"):
                if k in valid_patch and "pillow" in valid_patch[k].lower():
                    valid_patch[k] = re.sub(r"\b(?:soft\s+)?(?:white\s+)?pillows?\b", "workbench surface", valid_patch[k], flags=re.IGNORECASE)

        if "camera_move" in valid_patch:
            # Strip accidental meta-recipe prefixes like "Three-shot micro-chop: ..."
            valid_patch["camera_move"] = re.sub(r"^(?:Three-shot\s*(?:micro[- ]?chop)?\s*:?\s*)", "", valid_patch["camera_move"], flags=re.IGNORECASE).strip()

        sub_index = issue.get("sub_index")
        if sub_index is not None and slot.sub_cuts:
            try:
                sub_idx = int(sub_index)
                if 0 <= sub_idx < len(slot.sub_cuts):
                    sc = slot.sub_cuts[sub_idx]
                    if "subject_action" in valid_patch:
                        sc.action_prose = valid_patch["subject_action"]
                    if "camera_move" in valid_patch:
                        sc.camera_movement = valid_patch["camera_move"]
                    if "ending_state" in valid_patch:
                        from .anchors import ensure_ending_state
                        sc.ending_state = ensure_ending_state(valid_patch["ending_state"])
                    slot.ending_state = slot.sub_cuts[-1].ending_state
            except (ValueError, IndexError):
                pass
        elif slot.sub_cuts:
            from .anchors import ensure_ending_state
            # Clip-level patch applied across sub-cuts
            if "subject_action" in valid_patch:
                slot.raw_action_prose = valid_patch["subject_action"]
                slot.sub_cuts[0].action_prose = valid_patch["subject_action"]
            if "camera_move" in valid_patch:
                slot.camera_movement = valid_patch["camera_move"]
                slot.sub_cuts[0].camera_movement = valid_patch["camera_move"]
            if "ending_state" in valid_patch:
                ensured_end = ensure_ending_state(valid_patch["ending_state"])
                slot.ending_state = ensured_end
                slot.sub_cuts[-1].ending_state = ensured_end
            if "overall_soundscape" in valid_patch:
                slot.overall_soundscape = valid_patch["overall_soundscape"]
        else:
            from .anchors import ensure_ending_state
            if "subject_action" in valid_patch:
                slot.raw_action_prose = valid_patch["subject_action"]
            if "camera_move" in valid_patch:
                slot.camera_movement = valid_patch["camera_move"]
            if "ending_state" in valid_patch:
                slot.ending_state = ensure_ending_state(valid_patch["ending_state"])
            if "overall_soundscape" in valid_patch:
                slot.overall_soundscape = valid_patch["overall_soundscape"]

        if "dialogue_line" in valid_patch and slot.allow_dialogue:
            new_line = valid_patch["dialogue_line"].strip()
            orig_line = slot.dialogue_line.strip()
            cat = str(issue.get("category") or "")
            dial_dur = slot.sub_cuts[0].duration_ticks if slot.sub_cuts else slot.duration_ticks
            # Guard dialogue_line: only allow condensing edits if there was an actual speaking-rate breach.
            # Strictly trust deterministic math (sr_finding is not None).
            sr_finding, _ = check_speaking_rate(orig_line, dial_dur, auto_repair=False)
            is_sr_issue = sr_finding is not None
            if is_sr_issue:
                slot.dialogue_line = new_line
                patched_slot_ids.add(slot.slot_id)
            else:
                logger.warning(
                    "Guarded dialogue_line on %s: ignored unmotivated rewrite '%s' "
                    "because original line '%s' does not breach speaking rate ceiling.",
                    slot.slot_id,
                    new_line,
                    orig_line,
                )
        elif "dialogue_line" not in valid_patch:
            patched_slot_ids.add(slot.slot_id)

    # Re-compile prompts for all patched slots deterministically (Stage 5)
    for slot_id in patched_slot_ids:
        slot = slot_map[slot_id]
        slot.final_compiled_prompt = registry.compile_prompt(
            slot,
            character_id=slot.dialogue_speaker or None,
            action_prose=slot.raw_action_prose or (slot.sub_cuts[0].action_prose if slot.sub_cuts else ""),
        )

    return sorted(patched_slot_ids)


def audit_tier_b_and_patch(
    skeleton: SkeletonPlan,
    spine_beats: Sequence[BeatClassification | Mapping[str, Any]],
    registry: AnchorRegistry,
    *,
    llm_critic_fn: Callable[[str, str], Any] | None = None,
    target_duration_s: float | None = None,
    tolerance_ms: int = 2333,
    speaking_rate_cfg: SpeakingRateConfig | None = None,
    max_retries: int = 1,
) -> SupervisionReport:
    """Executes Two-Tier Final Supervision:
    1. Runs Tier A Deterministic Auditor.
    2. If Tier A passes (or after auto-repairs), executes Tier B Single-Pass Semantic Critic.
    3. If Tier B suggests surgical patches, applies them and re-runs Tier A (max 1 retry).
    """
    # 1. Initial Tier A Audit
    report = audit_tier_a(
        skeleton,
        spine_beats,
        registry,
        target_duration_s=target_duration_s,
        tolerance_ms=tolerance_ms,
        speaking_rate_cfg=speaking_rate_cfg,
        auto_repair=True,
    )

    if llm_critic_fn is None:
        # If no semantic critic provided, return Tier A report directly
        return report

    # 2. Build compact storyboard summary
    summary = build_storyboard_summary(skeleton, spine_beats, registry)
    summary_json = json.dumps(summary, indent=2, ensure_ascii=False)

    system_prompt = (
        "You are a Senior Cinematic Continuity Supervisor for an AI Film Production Engine.\n"
        "Your task is to audit the provided Storyboard Spine against continuity and directing rules:\n"
        "1. Storyline fidelity against Stage 1 Narrative Spine beats.\n"
        "2. Cross-clip scene, prop, character attire, and lighting continuity.\n"
        "3. Movement direction continuity between Clip i -> Clip i+1 (e.g. exit motion matching entry motion).\n"
        "4. Directing technique execution: Verify that each clip's subject_action or camera_move visibly reflects its assigned directing skill in assigned_skills (e.g., tatami low-angle, macro focus pull, 90-degree profile, slow creeping push-in). If generic, patch subject_action or camera_move to manifest the cinematography technique.\n"
        "5. Spoken-word speaking rate: If dialogue_line exceeds natural speaking speed (over 3.0 words/sec or 5.0 chars/sec), provide a tightened, condensed dialogue_line that preserves dramatic intent in fewer words without clipping speech.\n\n"
        "CRITICAL INSTRUCTIONS:\n"
        "- NEVER alter durations, frame counts, shot scales, or cut counts.\n"
        "- DIALOGUE PRESERVATION GUARD: NEVER modify, paraphrase, or rewrite 'dialogue_line' unless there is an explicit speaking-rate breach (where dialogue physically cannot fit in the clip's duration at <= 3.0 words/sec for English or <= 5.0 chars/sec for Chinese). If a dialogue line already fits comfortably within the speaking rate ceiling, you are STRICTLY FORBIDDEN from altering 'dialogue_line'. Keep user-provided verbatim dialogue intact.\n"
        "- STILL-LIFE PURITY: Any clip with template_type 'STILL_LIFE_CUTAWAY' or is_pillow=True MUST be a pure atmospheric still-life cutaway (tatami view, rain on window, steam from tea, clock on shelf, empty desk under lamp). NEVER mention any human, actor name, or character name. NEVER mention bedroom pillows or bedding in still-life cutaways. Keep it strictly face-free and human-free.\n"
        "- SUB-CUT INDEPENDENCE: For multi-cut clips (2 or 3 cuts), each sub-shot's 'subject_action' and 'camera_move' must describe ONLY that single cut. NEVER write meta-sequence summaries like 'Three-shot micro-chop: ...' or summarize all 3 cuts inside Sub-cut 0.\n"
        "- If issues are found, return passed=false and provide SURGICAL JSON patches.\n"
        "- Patch fields are STRICTLY limited to: 'subject_action', 'camera_move', 'ending_state', 'overall_soundscape', 'dialogue_line'.\n"
        "- Return strictly valid JSON conforming to this schema:\n"
        "{\n"
        '  "passed": true,\n'
        '  "issues": [\n'
        "    {\n"
        '      "clip_id": "S1",\n'
        '      "sub_index": 0,\n'
        '      "category": "movement_continuity",\n'
        '      "reason": "explanation of continuity friction",\n'
        '      "patch": {\n'
        '        "subject_action": "refined action",\n'
        '        "ending_state": "End with ...",\n'
        '        "dialogue_line": "condensed line"\n'
        "      }\n"
        "    }\n"
        "  ]\n"
        "}"
    )

    try:
        critic_res = llm_critic_fn(summary_json, system_prompt)
        # Parse result if string
        if isinstance(critic_res, str):
            cleaned = critic_res.strip()
            if cleaned.startswith("```"):
                cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
                cleaned = re.sub(r"\s*```$", "", cleaned)
            critic_data = json.loads(cleaned)
        elif isinstance(critic_res, dict):
            critic_data = critic_res
        else:
            critic_data = {"passed": True, "issues": []}
    except Exception as critic_err:
        report.findings.append(
            SupervisionFinding(
                severity="warning",
                category="critic_failure",
                clip_id="plan",
                message=f"Tier B Semantic Critic encountered non-blocking error: {critic_err}",
            )
        )
        return report

    tier_b_passed = bool(critic_data.get("passed", True))
    issues = critic_data.get("issues", [])

    if not tier_b_passed and issues:
        # Record findings
        for issue in issues:
            c_id = str(issue.get("clip_id") or "plan")
            cat = str(issue.get("category") or "semantic_continuity")
            reason = str(issue.get("reason") or "Semantic continuity issue")
            report.findings.append(
                SupervisionFinding(
                    severity="warning",
                    category=cat,
                    clip_id=c_id,
                    message=reason,
                    details=issue,
                )
            )

        # Apply surgical patches
        patched_slots = apply_surgical_patches(skeleton, registry, issues)
        if patched_slots:
            report.repaired_count += len(patched_slots)
            for s_id in patched_slots:
                report.findings.append(
                    SupervisionFinding(
                        severity="repaired",
                        category="semantic_patch",
                        clip_id=s_id,
                        message=f"Applied Tier B surgical patch and re-compiled prompt for {s_id}.",
                    )
                )

            # Re-run Tier A audit to guarantee mathematical & ladder invariants remain pristine
            re_audit = audit_tier_a(
                skeleton,
                spine_beats,
                registry,
                target_duration_s=target_duration_s,
                tolerance_ms=tolerance_ms,
                speaking_rate_cfg=speaking_rate_cfg,
                auto_repair=True,
            )
            report.tier_a_passed = re_audit.tier_a_passed
            report.findings.extend(re_audit.findings)

    report.tier_b_passed = tier_b_passed
    report.passed = report.tier_a_passed and (tier_b_passed or len(issues) > 0)
    return report
