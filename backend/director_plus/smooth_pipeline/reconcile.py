"""Sub-shot capacity reconciler and ladder coupler for smooth_pipeline.

Rules:
1. Couple sub-shot count strictly to the 17k + 5 render ladder:
   - duration_ms < 3750 (1625, 2333, 3042): max 1 sub-shot (single clean shot, no internal cuts).
   - 3750 <= duration_ms < 5167 (3750, 4458): max 2 sub-shots (CU -> ECU micro-chop, 55%/45% integer-ms split).
   - duration_ms >= 5167: max 3 sub-shots (full 3-Shot Chop, 35%/30%/35% integer-ms split).
2. Proportional integer millisecond splitting that sums strictly to total_ms.
3. Defense-in-depth: guarantees 0 <= start_ms < total_ms and sum(duration_ms) == total_ms.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Any

from .anchors import format_timestamp_ms
from .schemas import ClipSkeleton, LLMClipFill, SubCutSpec, TemplateSlot

MIN_SUBSHOT_MS: int = 1450
FEASIBILITY_1_SHOT_MAX_MS: int = 3042
FEASIBILITY_2_SHOT_MAX_MS: int = 4000
FEASIBILITY_3_SHOT_MIN_MS: int = 4001
MIN_DURATION_FOR_2_SHOTS_MS: int = 3750
MIN_DURATION_FOR_3_SHOTS_MS: int = 5167


def max_allowed_sub_shots(duration_ms: int) -> int:
    """Returns the maximum internal cuts supported by a clip duration.
    - clips <= 3042ms: max 1 shot (no internal cuts)
    - clips <= 4000ms (e.g. 3750ms): max 2 shots (micro-chop)
    - clips > 4000ms (4458ms+, preferably >= 5167ms): up to 3 shots
    """
    if duration_ms > FEASIBILITY_2_SHOT_MAX_MS:
        return 3
    if duration_ms > FEASIBILITY_1_SHOT_MAX_MS:
        return 2
    return 1


def split_duration_ms(total_ms: int, count: int) -> list[int]:
    """Integer-ms proportional split that sums strictly to total_ms."""
    if count <= 1:
        return [total_ms]
    if count == 2:
        first = round(total_ms * 0.55)
        return [first, total_ms - first]
    # count == 3
    if total_ms < 5167:
        # Fast kinetic split for 4458ms (~1.48s each, all >= 1450ms)
        s1 = total_ms // 3
        s2 = total_ms // 3
        s3 = total_ms - s1 - s2
        return [s1, s2, s3]
    # Full 3-Shot Chop: CU (35%) -> ECU insert (30%) -> CU exit (35%)
    d0 = round(total_ms * 0.35)
    d1 = round(total_ms * 0.30)
    d2 = total_ms - d0 - d1
    return [d0, d1, d2]


def reconcile_slot_sub_cuts(slot: TemplateSlot) -> TemplateSlot:
    """
    Couples slot sub-shot capacity to duration_ticks.
    Clamps cut count to max_allowed_sub_shots, recalculates non-overflowing
    start_ticks/duration_ticks/timestamp_str, and asserts strict integer sum equality.
    """
    if not slot.sub_cuts:
        return slot

    cap = max_allowed_sub_shots(slot.duration_ticks)
    kept_cuts = list(slot.sub_cuts[:cap])

    if len(kept_cuts) <= 1:
        # Degrade to a single clean shot
        single_cut = kept_cuts[0]
        single_cut.cut_index = 1
        single_cut.start_ticks = 0
        single_cut.duration_ticks = slot.duration_ticks
        single_cut.timestamp_str = "At 00:00.000"
        slot.sub_cuts = [single_cut]
        # Also ensure slot-level prose reflects the single shot if empty
        if not slot.raw_action_prose:
            slot.raw_action_prose = single_cut.action_prose
        if not slot.ending_state:
            slot.ending_state = single_cut.ending_state
        return slot

    # Multi-cut: 2 or 3 cuts
    durations = split_duration_ms(slot.duration_ticks, len(kept_cuts))
    cursor = 0
    rebuilt: list[SubCutSpec] = []
    for idx, (cut, dur) in enumerate(zip(kept_cuts, durations)):
        cut.cut_index = idx + 1
        cut.start_ticks = cursor
        cut.duration_ticks = dur
        cut.timestamp_str = f"At {format_timestamp_ms(cursor)}"
        assert 0 <= cursor < slot.duration_ticks, f"Timestamp overflow: {cursor} >= {slot.duration_ticks}"
        rebuilt.append(cut)
        cursor += dur

    assert cursor == slot.duration_ticks, f"Split sum {cursor} != total {slot.duration_ticks}"
    slot.sub_cuts = rebuilt
    return slot


def reconcile_clip_sub_shots(
    clip: ClipSkeleton,
    fill: LLMClipFill | None = None,
) -> tuple[ClipSkeleton, LLMClipFill | None]:
    """
    Clamps sub-shot count to what clip.duration_ms can physically support and
    recalculates integer-ms start_ms / duration_ms so timestamps never overflow.
    """
    cap = max_allowed_sub_shots(clip.duration_ms)
    kept_subs = list(clip.sub_shots[:cap])
    durations = split_duration_ms(clip.duration_ms, len(kept_subs))

    cursor = 0
    rebuilt_subs: list[Any] = []
    for idx, (sub, dur) in enumerate(zip(kept_subs, durations)):
        rebuilt_subs.append(
            replace(
                sub,
                sub_index=idx,
                start_ms=cursor,
                duration_ms=dur,
            )
        )
        cursor += dur

    reconciled_clip = replace(clip, sub_shots=tuple(rebuilt_subs))

    if fill is None:
        return reconciled_clip, None

    # Keep only matching LLM sub-shot fills and re-index sequentially
    fill_by_idx = {s.sub_index: s for s in fill.sub_shots}
    kept_fills = [
        replace(fill_by_idx[s.sub_index], sub_index=idx)
        for idx, s in enumerate(kept_subs)
        if s.sub_index in fill_by_idx
    ]
    reconciled_fill = replace(fill, sub_shots=kept_fills)
    return reconciled_clip, reconciled_fill
