"""Deterministic shot skeleton router and generator.

Implements the 3 Macro-Templates optimized for MiniMax H3:
- CHARACTER_OBJECT: 3-Shot Chop packed into ONE single 5.875s (5875ms) clip
  using timed internal cuts (At 00:00.000, At 00:02.333, At 00:03.958).
- DIALOGUE: CU 3042ms -> OTS 2333ms -> ECU 2333ms with explicit ending states.
- PILLOW_BLANK: LS 2333ms, positive-only framing (no negative words), ambient drift.

Enforces:
- Hardware Render Ladder (17k+5 at 24fps) discrete durations.
- "One Action + One Camera Move + One Ending State" per shot/cut.
- Fully populated diegetic overall_soundscape on all silent/pillow shots.
- Auto-Pillow structural gate (if >= 4 shots and 0 pillow shots).
- Commercial 80/20 compatibility (Shot N locked to 5167ms FL2V).
"""
from __future__ import annotations

from typing import Any, Mapping, Sequence

from .reconcile import max_allowed_sub_shots, reconcile_slot_sub_cuts
from .schemas import (
    BeatClassification,
    MacroTemplateType,
    ShotRole,
    ShotScale,
    SkeletonPlan,
    SubCutSpec,
    TemplateSlot,
    TransitionVector,
)

#: Hardware Render Ladder (17k + 5 frames at 24fps in milliseconds)
RENDER_LADDER_TICKS: tuple[int, ...] = (
    1625, 2333, 3042, 3750, 4458, 5167, 5875, 6583, 7292, 8000, 8708, 9417
)

#: Commercial hero packshot duration in ticks (nominal 5.0s -> exact 5.167s = 124 frames)
AD_HERO_PACKSHOT_TICKS: int = 5167

#: Standard pillow shot duration in ticks (56 frames = 2.333s)
PILLOW_SHOT_TICKS: int = 2333

#: Single packed 3-shot chop duration in ticks (141 frames = 5.875s)
CHOP_PACKED_CLIP_TICKS: int = 5875


def snap_to_ladder(duration_ticks: int) -> int:
    """Snaps any millisecond tick duration to the closest hardware render ladder value."""
    return min(RENDER_LADDER_TICKS, key=lambda target: abs(target - duration_ticks))


def classify_beat(beat: BeatClassification | Mapping[str, Any], default_id: str = "B1") -> BeatClassification:
    """Classifies a beat input into a validated BeatClassification instance."""
    if isinstance(beat, BeatClassification):
        return beat
    role_val = str(beat.get("role") or "")
    is_packshot = bool(beat.get("is_commercial_hero_packshot", False) or role_val == "product")
    return BeatClassification(
        beat_id=str(beat.get("beat_id") or beat.get("id") or default_id),
        tension=float(beat.get("tension", 0.5)),
        information=float(beat.get("information", 0.5)),
        has_dialogue=bool(beat.get("has_dialogue") or beat.get("dialogue") or beat.get("dialogue_text")),
        dialogue_text=str(beat.get("dialogue_text") or beat.get("dialogue") or "") or None,
        speaker_id=str(beat.get("speaker_id") or beat.get("speaker") or "") or None,
        listener_id=str(beat.get("listener_id") or beat.get("listener") or "") or None,
        action_summary=str(beat.get("action_summary") or beat.get("action") or beat.get("summary") or ""),
        entities=tuple(beat.get("entities") or ()),
        is_commercial_hero_packshot=is_packshot,
        role=role_val,
    )


def generate_skeleton(
    brief: Mapping[str, Any],
    beats: Sequence[BeatClassification | Mapping[str, Any]],
    plan_id: str = "smooth_skeleton",
) -> SkeletonPlan:
    """Deterministically generates a shot skeleton conforming to macro-templates,

    hardware ladder ticks, and continuity invariants.
    """
    kind = str(brief.get("kind") or "short_film").strip().lower()
    is_commercial = (kind == "ad")
    classified_beats = [classify_beat(b, f"B{i+1}") for i, b in enumerate(beats)]

    if not classified_beats:
        classified_beats = [BeatClassification(beat_id="B1", tension=0.5, information=0.5)]

    slots: list[TemplateSlot] = []
    slot_counter = 1

    total_beats = len(classified_beats)
    for b_idx, beat in enumerate(classified_beats):
        is_last_beat = (b_idx == total_beats - 1)

        # -------------------------------------------------------------
        # 1. Commercial 80/20 Hero Packshot Slot
        # Checked first: role == "product" or is_commercial_hero_packshot
        # -------------------------------------------------------------
        is_product = (
            beat.is_commercial_hero_packshot
            or getattr(beat, "role", "") == "product"
            or (is_commercial and is_last_beat)
        )
        if is_commercial and is_product:
            prev_exit = slots[-1].exit_vector if slots else "ambient_drift"
            slot = TemplateSlot(
                slot_id=f"S{slot_counter}",
                beat_id=beat.beat_id,
                template_type=MacroTemplateType.CHARACTER_OBJECT,
                role=ShotRole.hero_packshot,
                scale=ShotScale.CU,
                duration_ticks=AD_HERO_PACKSHOT_TICKS,
                entry_vector=prev_exit,
                exit_vector=TransitionVector.push_in.value,
                allow_dialogue=False,
                is_macro_insert=False,
                is_pillow=False,
                lens_mm=85,
                camera_movement="slow_push",
                requires_face=False,
                ending_state="camera holding on crisp centered product showcase",
                overall_soundscape="Pristine studio room tone, subtle glass reflection ambiance",
                is_fl2v=True,
                notes="Hero packshot: pristine product showcase anchored via FL2V PIKA H3",
            )
            slots.append(slot)
            slot_counter += 1
            continue

        # -------------------------------------------------------------
        # 2. Dialogue Beat -> DIALOGUE Macro-Template (3 Slots)
        # Checked BEFORE tension so high-tension argument beats never drop spoken lines
        # -------------------------------------------------------------
        if beat.has_dialogue:
            prev_exit = slots[-1].exit_vector if slots else "eyeline_match"
            slot1 = TemplateSlot(
                slot_id=f"S{slot_counter}",
                beat_id=beat.beat_id,
                template_type=MacroTemplateType.DIALOGUE,
                role=ShotRole.dialogue_speaker,
                scale=ShotScale.CU,
                duration_ticks=3042,
                entry_vector=prev_exit,
                exit_vector=TransitionVector.eyeline_match.value,
                allow_dialogue=True,
                is_macro_insert=False,
                is_pillow=False,
                lens_mm=85,
                camera_movement="subtle_drift",
                requires_face=True,
                raw_action_prose="Subject turns toward listener and speaks with quiet conviction",
                ending_state="subject pausing as the final word settles",
                overall_soundscape="Interior room tone with subtle vocal acoustic resonance",
                dialogue_line=beat.dialogue_text or "",
                dialogue_speaker=beat.speaker_id or "",
                notes="Dialogue shot A: speaker close-up with explicit voice reference",
            )
            slot_counter += 1

            slot2 = TemplateSlot(
                slot_id=f"S{slot_counter}",
                beat_id=beat.beat_id,
                template_type=MacroTemplateType.DIALOGUE,
                role=ShotRole.dialogue_listener,
                scale=ShotScale.OTS,
                duration_ticks=2333,
                entry_vector=TransitionVector.eyeline_match.value,
                exit_vector=TransitionVector.dialogue_hook.value,
                allow_dialogue=True,
                is_macro_insert=False,
                is_pillow=False,
                lens_mm=50,
                camera_movement="over_the_shoulder",
                requires_face=True,
                raw_action_prose="Listener absorbing the spoken words in attentive stillness",
                ending_state="listener subtly nodding with steady eyeline trajectory",
                overall_soundscape="Subtle fabric shift and quiet room tone",
                notes="Dialogue shot B: over-the-shoulder listener framing",
            )
            slot_counter += 1

            slot3 = TemplateSlot(
                slot_id=f"S{slot_counter}",
                beat_id=beat.beat_id,
                template_type=MacroTemplateType.DIALOGUE,
                role=ShotRole.reaction,
                scale=ShotScale.ECU,
                duration_ticks=2333,
                entry_vector=TransitionVector.dialogue_hook.value,
                exit_vector=TransitionVector.eyeline_settle.value,
                allow_dialogue=False,
                is_macro_insert=False,
                is_pillow=False,
                lens_mm=100,
                camera_movement="locked",
                requires_face=True,
                raw_action_prose=(
                    "Composed face with steady gaze and relaxed shoulders; after a brief pause, "
                    "eyes soften, lower eyelids lift gently with small magnitude, and one corner of the mouth "
                    "turns up slowly before settling with a soft exhale back into composure"
                ),
                ending_state="eyeline softening into deep reflection",
                overall_soundscape="Gentle intake of breath and quiet ambient room tone",
                notes="Dialogue shot C: macro micro-expression reaction",
            )
            slot_counter += 1

            slots.extend([slot1, slot2, slot3])
            continue

        # -------------------------------------------------------------
        # 3. Low Energy -> PILLOW_BLANK (Positive-Only Framing)
        # Checked after dialogue: tension <= 0.30
        # -------------------------------------------------------------
        if beat.tension <= 0.30 and not beat.has_dialogue:
            prev_exit = slots[-1].exit_vector if slots else "ambient_drift"
            slot = TemplateSlot(
                slot_id=f"S{slot_counter}",
                beat_id=beat.beat_id,
                template_type=MacroTemplateType.PILLOW_BLANK,
                role=ShotRole.pillow_shot,
                scale=ShotScale.LS,
                duration_ticks=PILLOW_SHOT_TICKS,  # 2333ms
                entry_vector=prev_exit,
                exit_vector=TransitionVector.ambient_drift.value,
                allow_dialogue=False,
                is_macro_insert=False,
                is_pillow=True,
                lens_mm=35,
                camera_movement="ambient_drift",
                requires_face=False,
                raw_action_prose="Unoccupied wooden table, curling tea steam against a blurred window, shallow depth of field",
                ending_state="light fading gently across the surface",
                overall_soundscape="Soft rain tapping on glass, gentle wind rustle, faint room tone",
                notes="Pillow shot: atmospheric cutaway with positive-only framing",
            )
            slots.append(slot)
            slot_counter += 1
            continue

        # -------------------------------------------------------------
        # 4. Action / Default -> CHARACTER_OBJECT
        # Deterministic fallback for tension > 0.30 non-dialogue (including mid-tension 0.31-0.59)
        # Packed into ONE single 5.875s (5875ms) MiniMax H3 clip
        # with 3 timed internal cuts (At 00:00.000, At 00:02.333, At 00:03.958)
        # -------------------------------------------------------------
        prev_exit = slots[-1].exit_vector if slots else "motion_left_to_right"

        cut1 = SubCutSpec(
            cut_index=1,
            timestamp_str="At 00:00.000",
            start_ticks=0,
            duration_ticks=2333,
            scale=ShotScale.CU,
            role=ShotRole.action,
            lens_mm=85,
            camera_movement="lateral tracking",
            action_prose="Subject reaches deliberately toward the object on the surface",
            ending_state="hand entering the foreground frame",
            requires_face=True,
            is_macro_insert=False,
        )
        cut2 = SubCutSpec(
            cut_index=2,
            timestamp_str="At 00:02.333",
            start_ticks=2333,
            duration_ticks=1625,
            scale=ShotScale.ECU,
            role=ShotRole.contact_insert,
            lens_mm=100,
            camera_movement="locked macro",
            action_prose="Fingers make tactile contact with the prop, compressing the edge slightly",
            ending_state="tactile grip firmly established",
            requires_face=False,
            is_macro_insert=True,
        )
        cut3 = SubCutSpec(
            cut_index=3,
            timestamp_str="At 00:03.958",
            start_ticks=3958,
            duration_ticks=1917,
            scale=ShotScale.CU,
            role=ShotRole.reaction,
            lens_mm=85,
            camera_movement="slow push-in",
            action_prose="Subject secures the object and turns with resolved gaze",
            ending_state="subject gazing toward the motivated light source",
            requires_face=True,
            is_macro_insert=False,
        )

        packed_chop_slot = TemplateSlot(
            slot_id=f"S{slot_counter}",
            beat_id=beat.beat_id,
            template_type=MacroTemplateType.CHARACTER_OBJECT,
            role=ShotRole.action,
            scale=ShotScale.CU,
            duration_ticks=CHOP_PACKED_CLIP_TICKS,  # 5875ms = 141 frames
            entry_vector=prev_exit,
            exit_vector=TransitionVector.momentum_settle.value,
            allow_dialogue=False,
            is_macro_insert=False,
            is_pillow=False,
            lens_mm=85,
            camera_movement="dynamic multi-cut",
            requires_face=True,
            raw_action_prose="Subject reaches, grasps the object, and completes the motion in continuous flow",
            ending_state="subject gazing toward the motivated light source",
            overall_soundscape="Tactile physical contact foley, subtle fabric rustle, quiet room tone",
            notes="3-Shot Chop packed inside a single 5.875s MiniMax H3 clip (CU -> ECU -> CU)",
            sub_cuts=[cut1, cut2, cut3],
        )
        reconcile_slot_sub_cuts(packed_chop_slot)
        slot_counter += 1
        slots.append(packed_chop_slot)

    # -----------------------------------------------------------------
    # Auto-Pillow Structural Gate:
    # If plan has >= 4 shots and 0 pillow shots, insert one 2333ms PILLOW_BLANK
    # at the lowest-energy beat boundary.
    # -----------------------------------------------------------------
    auto_pillow_inserted = False
    pillow_count = sum(1 for s in slots if s.is_pillow)
    if len(slots) >= 4 and pillow_count == 0:
        candidate_indices = []
        for i, s in enumerate(slots):
            if i == 0 or s.role == ShotRole.hero_packshot:
                continue
            matching_beat = next((b for b in classified_beats if b.beat_id == s.beat_id), None)
            energy_score = (matching_beat.tension + matching_beat.information) if matching_beat else 1.0
            candidate_indices.append((i, energy_score))

        if candidate_indices:
            insert_idx, _ = min(candidate_indices, key=lambda pair: pair[1])
            prev_exit = slots[insert_idx - 1].exit_vector

            pillow_slot = TemplateSlot(
                slot_id="S_PILLOW",
                beat_id="BEAT_AUTO_PILLOW",
                template_type=MacroTemplateType.PILLOW_BLANK,
                role=ShotRole.pillow_shot,
                scale=ShotScale.LS,
                duration_ticks=PILLOW_SHOT_TICKS,  # 2333ms
                entry_vector=prev_exit,
                exit_vector=TransitionVector.ambient_drift.value,
                allow_dialogue=False,
                is_macro_insert=False,
                is_pillow=True,
                lens_mm=35,
                camera_movement="ambient_drift",
                requires_face=False,
                raw_action_prose="Unoccupied wooden table, curling tea steam against a blurred window, shallow depth of field",
                ending_state="light fading gently across the surface",
                overall_soundscape="Soft rain tapping on glass, gentle wind rustle, faint room tone",
                notes="Auto-Pillow: inserted via structural gate to settle temporal diffusion jitter",
            )
            slots.insert(insert_idx, pillow_slot)
            for idx, s in enumerate(slots):
                s.slot_id = f"S{idx + 1}"
                if idx > 0:
                    s.entry_vector = slots[idx - 1].exit_vector
            auto_pillow_inserted = True

    # Final pass: reconcile sub-shots capacity & verify all durations match RENDER_LADDER_TICKS exactly
    for s in slots:
        reconcile_slot_sub_cuts(s)
        assert s.duration_ticks in RENDER_LADDER_TICKS, (
            f"Slot {s.slot_id} duration {s.duration_ticks}ms is not in RENDER_LADDER_TICKS"
        )

    return SkeletonPlan(
        plan_id=plan_id,
        kind=kind,
        slots=slots,
        auto_pillow_inserted=auto_pillow_inserted,
        metadata={"commercial_80_20": is_commercial},
    )


# Convenience aliases matching both smooth_pipeline dialects
build_skeleton = generate_skeleton
BeatInput = BeatClassification
