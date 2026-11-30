"""Grammar-aware cost wrapper and modular congruence validator for smooth_pipeline.

Rules:
1. Snaps and verifies total runtime against the modular congruence condition:
   (round(T * 24) - 5 * segment_count) % 17 == 0
2. Proximity jump penalties in L_transition are waived (exempted) for:
   - chop_insert (contact inserts)
   - pillow_shot (atmospheric cutaways)
3. The L_gen generation segment penalty (lambda_gen = 1.0) is waived (0.0) for:
   - low-energy pillow_shots
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from .schemas import MacroTemplateType, ShotRole, ShotScale, TemplateSlot

#: Modular hardware quantum from ComfyUI nodes 163/166:
#: frames = max(5, round(duration_s * 24))
#: frames += (5 - frames % 17) % 17
FRAME_QUANTUM = 17
FRAME_RESIDUE = 5
RENDER_FPS = 24

LADDER_MS: tuple[int, ...] = (
    1625, 2333, 3042, 3750, 4458, 5167, 5875, 6583, 7292, 8000, 8708, 9417
)

PROXIMITY_MAP: dict[ShotScale, float] = {
    ShotScale.EWS: 0.0,
    ShotScale.WS: 0.1,
    ShotScale.LS: 0.2,
    ShotScale.MS: 0.45,
    ShotScale.MCU: 0.6,
    ShotScale.OTS: 0.65,
    ShotScale.CU: 0.8,
    ShotScale.ECU: 1.0,
}

MIN_SUBSHOT_MS: int = 1500
MIN_DURATION_FOR_2_SHOTS_MS: int = 3750
MIN_DURATION_FOR_3_SHOTS_MS: int = 5167


def filter_feasible_durations_for_sub_shots(sub_shot_count: int, ladder: Sequence[int] = LADDER_MS) -> list[int]:
    """Returns the legal ladder durations that can physically support `sub_shot_count`."""
    if sub_shot_count >= 3:
        return [d for d in ladder if d >= MIN_DURATION_FOR_3_SHOTS_MS]
    if sub_shot_count == 2:
        return [d for d in ladder if d >= MIN_DURATION_FOR_2_SHOTS_MS]
    return list(ladder)


def validate_ladder_capacity(duration_ms: int, sub_shot_count: int) -> bool:
    """Validates that duration_ms can physically accommodate sub_shot_count."""
    if sub_shot_count >= 3:
        return duration_ms >= MIN_DURATION_FOR_3_SHOTS_MS
    if sub_shot_count == 2:
        return duration_ms >= MIN_DURATION_FOR_2_SHOTS_MS
    return True


def snap_to_ladder(duration_ms: int, sub_shot_count: int = 1) -> int:
    """Snaps any integer millisecond duration to the nearest legal 17k+5 ladder value,
    respecting the minimum duration floor required for sub_shot_count.
    """
    valid_ladder = filter_feasible_durations_for_sub_shots(sub_shot_count)
    return min(valid_ladder, key=lambda legal: abs(legal - duration_ms))


def check_modular_congruence(total_target_ms: int, num_segments: int) -> bool:
    """Verifies (round(T * 24) - 5n) mod 17 == 0 using integer math."""
    target_frames = round((total_target_ms * 24) / 1000)
    return (target_frames - 5 * num_segments) % 17 == 0


def compute_smooth_transition_cost(
    prev_slot: TemplateSlot,
    next_slot: TemplateSlot,
    *,
    allowed_proximity_delta: float = 0.35,
    beta_proximity: float = 1.0,
) -> int:
    """Quantized (x1000) transition cost between adjacent slots.
    Exempts chop_insert and pillow_shot from proximity jump penalties.
    """
    if prev_slot.exempt_proximity_penalty or next_slot.exempt_proximity_penalty:
        return 0
    if prev_slot.is_macro_insert or next_slot.is_macro_insert or prev_slot.is_pillow or next_slot.is_pillow:
        return 0
    if prev_slot.role == ShotRole.contact_insert or next_slot.role == ShotRole.contact_insert:
        return 0
    if prev_slot.role == ShotRole.pillow_shot or next_slot.role == ShotRole.pillow_shot:
        return 0

    p_prev = PROXIMITY_MAP.get(prev_slot.scale, 0.5)
    p_next = PROXIMITY_MAP.get(next_slot.scale, 0.5)
    delta = abs(p_next - p_prev)
    excess = max(0.0, delta - allowed_proximity_delta)
    return round(beta_proximity * (excess ** 2) * 1000)


def compute_smooth_gen_cost(slots: Sequence[TemplateSlot], *, lambda_gen: float = 1.0) -> int:
    """Quantized (x1000) generation segment penalty.
    Waives L_gen for low-energy pillow shots so the optimizer never deletes breathing room.
    """
    penalized = sum(
        1 for s in slots
        if not (s.waive_gen_penalty or s.is_pillow or s.role == ShotRole.pillow_shot)
    )
    return round(lambda_gen * penalized * 1000)


def is_modular_congruent(total_duration_s: float, segment_count: int, fps: int = RENDER_FPS) -> bool:
    """Verifies if a given total duration and segment count satisfies (N - 5n) % 17 == 0."""
    total_frames = int(round(total_duration_s * fps))
    remainder = (total_frames - FRAME_RESIDUE * segment_count) % FRAME_QUANTUM
    return remainder == 0


def feasible_segment_counts(target_duration_s: float, fps: int = RENDER_FPS) -> list[int]:
    """Returns valid segment counts (1..32) that satisfy the modular congruence."""
    total_frames = int(round(target_duration_s * fps))
    valid = []
    for n in range(1, 33):
        if (total_frames - FRAME_RESIDUE * n) % FRAME_QUANTUM == 0:
            valid.append(n)
    return valid


@dataclass
class CostAdjustmentResult:
    is_congruent: bool
    total_duration_ticks: int
    segment_count: int
    proximity_penalty_exemptions: list[str] = field(default_factory=list)
    generation_penalty_exemptions: list[str] = field(default_factory=list)
    effective_transition_loss: float = 0.0
    effective_generation_loss: float = 0.0
    notes: list[str] = field(default_factory=list)


class GrammarCostAdapter:
    """Wraps cost evaluations for smooth_pipeline slots without altering core energy costs.py."""

    def __init__(self, lambda_transition: float = 0.5, lambda_gen: float = 1.0) -> None:
        self.lambda_transition = lambda_transition
        self.lambda_gen = lambda_gen

    def evaluate_cost_exemptions(self, slots: Sequence[TemplateSlot]) -> CostAdjustmentResult:
        """Evaluates and applies grammar exemptions for 3-Shot Chop and Pillow Blank slots."""
        total_ticks = sum(s.duration_ticks for s in slots)
        total_s = total_ticks / 1000.0
        n_segments = len(slots)
        congruent = is_modular_congruent(total_s, n_segments)

        proximity_exemptions: list[str] = []
        gen_exemptions: list[str] = []
        transition_loss = 0.0
        gen_loss = 0.0

        for i, curr_slot in enumerate(slots):
            # 1. Generation Segment Penalty Evaluation
            # Waive L_gen for low-energy pillow shots
            if curr_slot.is_pillow or curr_slot.role == ShotRole.pillow_shot:
                gen_exemptions.append(curr_slot.slot_id)
            else:
                gen_loss += self.lambda_gen

            # 2. Transition Proximity Jump Evaluation
            if i > 0:
                prev_slot = slots[i - 1]
                # If either side is a contact_insert or pillow_shot, exempt proximity jump penalty
                is_contact_insert = curr_slot.is_macro_insert or prev_slot.is_macro_insert or (
                    curr_slot.role == ShotRole.contact_insert or prev_slot.role == ShotRole.contact_insert
                )
                is_pillow = curr_slot.is_pillow or prev_slot.is_pillow or (
                    curr_slot.role == ShotRole.pillow_shot or prev_slot.role == ShotRole.pillow_shot
                )

                if is_contact_insert or is_pillow:
                    exemption_type = "contact_insert" if is_contact_insert else "pillow_shot"
                    proximity_exemptions.append(
                        f"transition_{prev_slot.slot_id}_to_{curr_slot.slot_id} ({exemption_type})"
                    )
                else:
                    # Standard transition proximity delta calculation
                    scale_order = [
                        ShotScale.EWS, ShotScale.WS, ShotScale.LS, ShotScale.MS,
                        ShotScale.MCU, ShotScale.CU, ShotScale.ECU
                    ]
                    try:
                        p1 = scale_order.index(prev_slot.scale)
                        p2 = scale_order.index(curr_slot.scale)
                        proximity_jump = abs(p1 - p2)
                        # Penalize jumps greater than 2 steps unless motivated
                        if proximity_jump > 2:
                            transition_loss += self.lambda_transition * (proximity_jump - 2) * 0.1
                    except ValueError:
                        pass

        notes = []
        if not congruent:
            feasible = feasible_segment_counts(total_s)
            notes.append(
                f"Modular congruence warning: {total_s:.3f}s with {n_segments} segments is not congruent. "
                f"Feasible segment counts: {feasible[:5]}"
            )

        return CostAdjustmentResult(
            is_congruent=congruent,
            total_duration_ticks=total_ticks,
            segment_count=n_segments,
            proximity_penalty_exemptions=proximity_exemptions,
            generation_penalty_exemptions=gen_exemptions,
            effective_transition_loss=round(transition_loss, 4),
            effective_generation_loss=round(gen_loss, 4),
            notes=notes,
        )
